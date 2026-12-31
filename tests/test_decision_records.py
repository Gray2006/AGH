"""Fresh executed observations for reusable typed record verification."""

import csv
import hashlib
import io
import json
import lzma
from datetime import UTC, datetime, timedelta, timezone
from decimal import Decimal
from zipfile import ZIP_DEFLATED, ZIP_STORED, ZipFile

import pytest

from agh.decision import DecisionProblem
from agh.decision_records import RecordBinding, RecordPredicate, TypedRecordVerifier
from agh.decision_tools import run_verified_tool_decision


def task(observations, predicate):
    # The bindings come from the trusted fixture collector, not model text.
    sources, bindings = [], {}
    for i, (option, measurement) in enumerate(observations):
        ref = f"obs{i}"
        text = json.dumps({"measurements": measurement}, sort_keys=True, ensure_ascii=False)
        sources.append((ref, text))
        bindings[ref] = RecordBinding(option, hashlib.sha256(text.encode()).hexdigest())
    problem = DecisionProblem("Select measured option", (("a", "option A"), ("b", "option B")),
                              (("verified", "meets measured requirement"),), tuple(sources))
    return problem, bindings, {"verified": predicate}


def zip_measure(method):
    stream = io.BytesIO()
    with ZipFile(stream, "w", compression=method) as archive:
        archive.writestr("payload.txt", b"alpha" * 100)
    with ZipFile(stream) as archive:
        info = archive.getinfo("payload.txt")
        return {"value": info.compress_size, "crc_ok": archive.testzip() is None}


def csv_measure(delimiter):
    rows = list(csv.reader(io.StringIO("a;1\nb;2\n"), delimiter=delimiter))
    return {"value": len(rows[0]), "rows": len(rows)}


def timezone_measure(offset):
    instant = datetime(2026, 1, 1, 1, tzinfo=timezone(timedelta(hours=offset)))
    return {"value": instant.astimezone(UTC).day}


def lzma_measure(compressed):
    raw = b"example repeated text" * 200
    packed = lzma.compress(raw, preset=1) if compressed else raw
    restored = lzma.decompress(packed) if compressed else packed
    return {"value": restored == raw, "size": len(packed)}


@pytest.mark.parametrize("route", ["single", "mother"])
@pytest.mark.parametrize("scenario", ["complete", "missing", "conflict"])
@pytest.mark.parametrize("measure,parameters,predicate", [
    (zip_measure, (ZIP_DEFLATED, ZIP_STORED), RecordPredicate(("measurements", "value"), "lt", 100)),
    (csv_measure, (";", ","), RecordPredicate(("measurements", "value"), "eq", 2)),
    (timezone_measure, (0, 3), RecordPredicate(("measurements", "value"), "eq", 1)),
    (lzma_measure, (True, False), RecordPredicate(("measurements", "size"), "lt", 200)),
])
def test_actual_observations(route, scenario, measure, parameters, predicate):
    a, b = measure(parameters[0]), measure(parameters[1])
    assert predicate.evaluate({"measurements": a}) is True
    assert predicate.evaluate({"measurements": b}) is False
    observations = [("a", a), ("b", b)]
    if scenario == "missing":
        observations[1] = ("b", {"other_measurement": True})
    elif scenario == "conflict":
        observations.append(("a", b))
    p, bindings, rules = task(observations, predicate)
    verifier = TypedRecordVerifier(p, bindings, rules)
    result = run_verified_tool_decision(p, verifier, route=route)
    assert result.coverage_complete and result.option_id == ("a" if scenario == "complete" else None)
    assert result.missing_keys == (("b:verified",) if scenario == "missing" else ())
    assert result.conflict_keys == (("a:verified",) if scenario == "conflict" else ())
    assert result.probe_calls == result.expected_probes
    assert (result.decision.known_tokens if route == "single" else result.decision.spent_tokens) == 0


@pytest.mark.parametrize("data", [
    '{"measurements":{"value":true,"value":false}}',
    '{"measurements":{"value":NaN}}',
    '{"measurements":{"value":"1"}}',
    '{"measurements":{"value":true}}',
    '{"measurements":[]}',
    '[]',
])
def test_malformed_or_wrong_typed_record_is_unknown(data):
    p = DecisionProblem("check", (("a", "A"), ("b", "B")), (("c", "one"),), (("s", data),))
    check = TypedRecordVerifier(p, {"s": RecordBinding("a", hashlib.sha256(data.encode()).hexdigest())},
                                {"c": RecordPredicate(("measurements", "value"), "eq", 1)})
    assert check("a", "c", "support", "s", data) is None
    assert check("a", "c", "refute", "s", data) is None


def test_binding_checks_exact_bytes_scope_and_quote():
    p, bindings, rules = task([("a", {"value": 1}), ("b", {"value": 0})],
                              RecordPredicate(("measurements", "value"), "eq", 1))
    first = p.sources[0][1]
    check = TypedRecordVerifier(p, bindings, rules)
    assert check("a", "verified", "support", "obs0", first) is True
    assert check("b", "verified", "support", "obs0", first) is False
    assert check("a", "verified", "support", "obs0", '"value": 1') is None
    bad = {**bindings, "obs0": RecordBinding("a", "0" * 64)}
    assert TypedRecordVerifier(p, bad, rules)("a", "verified", "support", "obs0", first) is None
    with pytest.raises(ValueError, match="exact"):
        TypedRecordVerifier(p, {}, rules)
    with pytest.raises(ValueError, match="invalid"):
        TypedRecordVerifier(p, {**bindings, "obs0": RecordBinding("wrong", "0" * 64)}, rules)


@pytest.mark.parametrize("op,threshold,expected", [
    ("eq", Decimal("0.3"), True), ("ne", Decimal("0.3"), False),
    ("lt", 1, True), ("le", Decimal("0.3"), True),
    ("gt", 0, True), ("ge", Decimal("0.3"), True),
])
def test_exact_decimal_numeric_predicates(op, threshold, expected):
    raw = '{"measurements":{"value":0.30}}'
    p = DecisionProblem("decimal", (("a", "A"), ("b", "B")), (("c", "value"),), (("s", raw),))
    check = TypedRecordVerifier(p, {"s": RecordBinding("a", hashlib.sha256(raw.encode()).hexdigest())},
                                {"c": RecordPredicate(("measurements", "value"), op, threshold)})
    assert check("a", "c", "support", "s", raw) is expected
    assert check("a", "c", "refute", "s", raw) is not expected


@pytest.mark.parametrize("path,op,value", [
    ((), "eq", 1), (("x",), "bad", 1), (("x",), "lt", True),
    (("x",), "eq", float("inf")), (("x",), "eq", [1]),
])
def test_bad_predicates_rejected(path, op, value):
    with pytest.raises(ValueError):
        RecordPredicate(path, op, value)


def test_unencodable_unicode_is_unresolved():
    raw = '{"x":"\ud800"}'
    p = DecisionProblem("text", (("a", "A"), ("b", "B")), (("c", "value"),), (("s", raw),))
    check = TypedRecordVerifier(p, {"s": RecordBinding("a", "0" * 64)},
                                {"c": RecordPredicate(("x",), "eq", "x")})
    assert check("a", "c", "support", "s", raw) is None


def test_escaped_non_scalar_unicode_and_null_distinction():
    raw = r'{"measurements":{"value":true},"metadata":"\ud800"}'
    p = DecisionProblem("text", (("a", "A"), ("b", "B")), (("c", "value"),), (("s", raw),))
    check = TypedRecordVerifier(p, {"s": RecordBinding("a", hashlib.sha256(raw.encode()).hexdigest())},
                                {"c": RecordPredicate(("measurements", "value"), "eq", True)})
    assert check("a", "c", "support", "s", raw) is None
    p, bindings, rules = task([("a", {"value": None}), ("b", {})],
                              RecordPredicate(("measurements", "value"), "eq", None))
    check = TypedRecordVerifier(p, bindings, rules)
    a, b = [v for _, v in p.sources]
    assert check("a", "verified", "support", "obs0", a) is True
    assert check("b", "verified", "support", "obs1", b) is False
    assert check("b", "verified", "refute", "obs1", b) is False
