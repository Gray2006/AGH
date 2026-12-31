"""Reusable, zero-model-token verifier for explicitly typed JSON observations.

Only the host can select trusted observation bindings and hard predicates.
A digest binds bytes to the supplied capture, not to real-world truth.
An upstream collector must independently establish provenance and option
identity; neither a model's JSON nor a self-issued digest is proof.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Mapping
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Literal

from .decision import DecisionProblem

Operator = Literal["eq", "ne", "lt", "le", "gt", "ge"]
Scalar = str | int | float | Decimal | bool | None
_NUMERIC = (int, float, Decimal)
_MISSING = "missing"


def _valid_string(value: str) -> bool:
    try:
        value.encode("utf-8")
    except UnicodeError:
        return False
    return True


def _decimal(value: Any) -> Decimal | None:
    if type(value) not in _NUMERIC:
        return None
    try:
        number = Decimal(str(value))
    except (ValueError, ArithmeticError):
        return None
    return number if number.is_finite() else None


def _scalar(value: Any) -> bool:
    return (type(value) in (bool, type(None))
            or (type(value) is str and _valid_string(value))
            or _decimal(value) is not None)


@dataclass(frozen=True)
class RecordPredicate:
    path: tuple[str, ...]
    op: Operator
    expected: Scalar

    def __post_init__(self) -> None:
        if (not isinstance(self.path, tuple) or not 1 <= len(self.path) <= 8
                or any(not isinstance(key, str) or not key or len(key) > 100 or not _valid_string(key)
                       for key in self.path)):
            raise ValueError("invalid bounded record field path")
        if self.op not in ("eq", "ne", "lt", "le", "gt", "ge") or not _scalar(self.expected):
            raise ValueError("unsupported record predicate")
        if self.op not in ("eq", "ne") and _decimal(self.expected) is None:
            raise ValueError("ordered comparisons require a finite number")

    def evaluate(self, observation: Mapping[str, Any]) -> bool | Literal["missing"] | None:
        item: Any = observation
        for key in self.path:
            if not isinstance(item, dict):
                return None  # structurally invalid, not proved absent
            if key not in item:
                return _MISSING  # valid record contains no measurement of this field
            item = item[key]
        if not _scalar(item):
            return None
        actual_num, expected_num = _decimal(item), _decimal(self.expected)
        if actual_num is not None and expected_num is not None:
            actual, expected = actual_num, expected_num
        elif type(item) is type(self.expected) and self.op in ("eq", "ne"):
            actual, expected = item, self.expected
        else:
            return None  # no loose coercion: True != 1, "1" != 1
        if self.op == "eq":
            return actual == expected
        if self.op == "ne":
            return actual != expected
        if self.op == "lt":
            return actual < expected
        if self.op == "le":
            return actual <= expected
        if self.op == "gt":
            return actual > expected
        return actual >= expected


@dataclass(frozen=True)
class RecordBinding:
    """Trusted collector's option ID and SHA-256 of exact UTF-8 capture bytes."""

    option_id: str
    sha256: str

    def __post_init__(self) -> None:
        if not isinstance(self.option_id, str) or not self.option_id:
            raise ValueError("missing trusted option ID")
        if (not isinstance(self.sha256, str) or len(self.sha256) != 64
                or any(c not in "0123456789abcdef" for c in self.sha256)):
            raise ValueError("invalid SHA-256 digest")


def _strict_object(text: str) -> dict[str, Any] | None:
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError("duplicate key")
            result[key] = value
        return result

    def invalid(constant):
        raise ValueError(f"nonfinite constant: {constant}")

    try:
        value = json.loads(text, object_pairs_hook=pairs, parse_float=Decimal, parse_constant=invalid)
    except (ValueError, ArithmeticError, RecursionError):
        return None
    if not isinstance(value, dict):
        return None
    # Reject invalid Unicode scalar values/keys even if JSON escaped them
    # and Python's permissive decoder accepted them. Source size is already
    # bounded by DecisionProblem, so this traversal is bounded too.
    pending = [value]
    while pending:
        item = pending.pop()
        if isinstance(item, dict):
            if any(not _valid_string(key) for key in item):
                return None
            pending.extend(item.values())
        elif isinstance(item, list):
            pending.extend(item)
        elif not _scalar(item):
            return None
    return value


def _bound_record(text: str, expected_digest: str) -> dict[str, Any] | None:
    try:
        actual = hashlib.sha256(text.encode("utf-8")).hexdigest()
    except UnicodeError:
        return None
    return _strict_object(text) if actual == expected_digest else None


class TypedRecordVerifier:
    """RelationVerifier adapter for deterministic host-authorized observations.

    Valid record with a missing measurement: False for both stances (no
    evidence). Invalid/changed source, incompatible field type, unknown ref
    or partial quote: None (unresolved). Valid measurement: True only for
    the one stance accurately describing its predicate. Two separately
    bound observations may conflict; the decision route must not vote away
    the conflict. Source text is never evaluated as code or instructions.
    """

    def __init__(
        self, problem: DecisionProblem, bindings: Mapping[str, RecordBinding],
        predicates: Mapping[str, RecordPredicate],
    ) -> None:
        options = set(dict(problem.options))
        sources = dict(problem.sources)
        if set(bindings) != set(sources) or set(predicates) != set(dict(problem.criteria)):
            raise ValueError("require exact source bindings and criterion predicates")
        if any(not isinstance(binding, RecordBinding) or binding.option_id not in options
               for binding in bindings.values()):
            raise ValueError("invalid trusted record binding")
        if any(not isinstance(predicate, RecordPredicate) for predicate in predicates.values()):
            raise ValueError("invalid trusted record predicate")
        self._options = frozenset(options)
        self._bindings = dict(bindings)
        self._predicates = dict(predicates)
        self._sources = sources
        self._records = {
            ref: _bound_record(text, bindings[ref].sha256)
            for ref, text in sources.items()
        }

    def __call__(self, option: str, criterion: str, stance: str, source_ref: str, quote: str) -> bool | None:
        if (option not in self._options or criterion not in self._predicates
                or stance not in ("support", "refute") or source_ref not in self._records
                or quote != self._sources[source_ref]):
            return None
        record = self._records[source_ref]
        if record is None:
            return None
        if self._bindings[source_ref].option_id != option:
            return False
        value = self._predicates[criterion].evaluate(record)
        if value is _MISSING:
            return False
        if type(value) is not bool:
            return None
        return value if stance == "support" else not value
