"""Optional scoped typed-source fast path; no model confidence, no learning writes.
The host must independently authenticate provenance and establish the bindings.
No free-text or model-provided binding is eligible. A digest only binds bytes.
"""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from .decision import DecisionProblem
from .decision_coverage import CoverageEvidence
from .decision_records import RecordBinding, RecordPredicate, _bound_record


@dataclass(frozen=True)
class BoundDecision:
    option_id: str | None
    reason: str
    facts: tuple[CoverageEvidence, ...]
    missing: tuple[str, ...]
    conflicts: tuple[str, ...]
    unresolved: tuple[str, ...]
    checks: int
    required_checks: int
    model_tokens: int = 0


def decide_bound_records(problem: DecisionProblem, bindings: Mapping[str, RecordBinding],
                         predicates: Mapping[str, RecordPredicate], *, max_checks: int = 256) -> BoundDecision:
    """Scope each field evaluation to its trusted option. Fail closed, including
    missing fields even on an otherwise eliminated option. No learning side effects.
    Callers wishing to use the legacy model/mother route must opt in separately.
    """
    if type(max_checks) is not int or max_checks < 0:
        raise ValueError('invalid check limit')
    sources, options, criteria = dict(problem.sources), dict(problem.options), dict(problem.criteria)
    if set(bindings) != set(sources) or set(predicates) != set(criteria):
        raise ValueError('exact host bindings and predicates required')
    if any(type(b) is not RecordBinding or b.option_id not in options for b in bindings.values()):
        raise ValueError('invalid binding')
    if any(type(p) is not RecordPredicate for p in predicates.values()):
        raise ValueError('invalid predicate')
    keys = [f'{o}:{c}' for o in options for c in criteria]
    values = {key: set() for key in keys}
    unresolved: set[str] = set()
    required = len(sources) * len(criteria)
    if required > max_checks:
        return BoundDecision(None, 'budget', (), (), (), tuple(keys), 0, required)
    facts = []
    checks = 0
    for ref, text in sources.items():
        option = bindings[ref].option_id
        record = _bound_record(text, bindings[ref].sha256)
        for criterion, predicate in predicates.items():
            checks += 1
            key = f'{option}:{criterion}'
            value = predicate.evaluate(record) if record is not None else None
            if type(value) is bool:
                stance = 'support' if value else 'refute'
                values[key].add(stance)
                facts.append(CoverageEvidence(option, criterion, stance, ref))
            elif value != 'missing':
                unresolved.add(key)
    missing = tuple(k for k in keys if not values[k] and k not in unresolved)
    conflicts = tuple(k for k in keys if values[k] == {'support', 'refute'})
    unresolved_keys = tuple(k for k in keys if k in unresolved)
    candidates = [o for o in options if all(values[f'{o}:{c}'] == {'support'} for c in criteria)]
    reason = ('unresolved' if unresolved_keys else 'conflict' if conflicts else 'missing' if missing
              else 'unique' if len(candidates) == 1 else 'nonunique')
    return BoundDecision(candidates[0] if reason == 'unique' else None, reason, tuple(facts),
                         missing, conflicts, unresolved_keys, checks, required)
