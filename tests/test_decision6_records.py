"""Executable observation verifier and independently reproduced fixture tests."""

from __future__ import annotations

import copy
import hashlib
import json
import shutil
from collections import Counter

import pytest
from scripts.evaluate_decision6_records import (
    DATA,
    FROZEN_SHA256,
    _capture,
    _predicate,
    _runtime,
    canonical,
    claim_keys,
    derive_gold,
    digest,
    evaluate_records,
    load_record_cases,
    observed_relations,
    public_case,
    scoring_projection,
    strict_json,
    task_specs,
    verify_claims,
    verify_relation,
    verify_relation_strict,
)


@pytest.fixture(scope="module")
def collection():
    return load_record_cases()


def all_claims(case):
    return [rel for source in case["sources"] for rel in observed_relations(case, source)]


def claim_args(claim):
    return tuple(claim[k] for k in ("option_id", "criterion_id", "stance", "source_ref", "quote"))


def test_frozen_capture_counts_and_integrity(collection):
    assert hashlib.sha256(DATA.read_bytes()).hexdigest() == FROZEN_SHA256
    assert len(collection) == 32
    assert Counter(c["domain"] for c in collection) == {
        "python": 8, "sqlite": 8, "git": 8, "http": 8
    }
    assert Counter(c["gold"]["option_id"] for c in collection) == {"a": 8, "b": 8, None: 16}
    assert sum(bool(c["gold"]["missing"]) for c in collection) == 8
    assert sum(bool(c["gold"]["conflicts"]) for c in collection) == 8
    assert sum(len(c["sources"]) for c in collection) == 72
    for case in collection:
        assert derive_gold(case) == case["gold"]
        for source in case["sources"]:
            record = source["record"]
            assert record["returncode"] == 0
            assert digest(record) == source["record_sha256"]
            assert digest(record["command"]) == record["command_sha256"]
            assert isinstance(strict_json(record["stdout"])["measures"], dict)
            assert "relations" not in source


def test_public_projection_and_no_gold_oracle(collection):
    case = copy.deepcopy(collection[0])
    prompt = public_case(case)
    assert set(prompt) == {
        "case_id", "question", "criteria", "options", "sources", "required_claim_keys"
    }
    assert all("predicate" not in c for c in prompt["criteria"])
    assert all(set(s) == {"source_ref", "text"} for s in prompt["sources"])
    claim = all_claims(case)[0]
    accepted = verify_relation(case, *claim_args(claim))
    case["gold"] = {"status": "fabricated", "option_id": "z"}
    assert accepted and verify_relation(case, *claim_args(claim))
    del case["gold"]
    assert verify_relation(case, *claim_args(claim))
    assert "gold" not in canonical(prompt) or "gold" in case["question"]


@pytest.mark.parametrize("field,wrong", [
    ("option_id", "fake"), ("criterion_id", "missing"), ("stance", "unknown"),
    ("source_ref", "missing"), ("quote", "forged"),
])
def test_verifier_rejects_misattribution(collection, field, wrong):
    case = collection[0]
    proposal = all_claims(case)[0]
    assert verify_relation(case, *claim_args(proposal))
    changed = {**proposal, field: wrong}
    assert not verify_relation(case, *claim_args(changed))
    flipped = {**proposal, "stance": "support" if proposal["stance"] == "refute" else "refute"}
    assert not verify_relation(case, *claim_args(flipped))


def test_record_tamper_fails_closed(collection, tmp_path):
    original = collection[0]
    case = copy.deepcopy(original)
    claim = all_claims(case)[0]
    source = next(s for s in case["sources"] if s["source_ref"] == claim["source_ref"])
    source["record"]["stdout"] = '{"measures":{"plain":false,"suffix":false},"trace":[]}'
    assert not verify_relation(case, *claim_args(claim))
    # Even recomputing record hash cannot change source projection unnoticed.
    source["record_sha256"] = digest(source["record"])
    assert not verify_relation(case, *claim_args(claim))
    # The externally pinned full-collection hash rejects fabricated replacements.
    altered = tmp_path / "records.jsonl"
    altered.write_text(canonical(case) + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match="SHA"):
        load_record_cases(altered)
    # Separate attack: change criterion threshold but keep record bound to original case.
    case = copy.deepcopy(original)
    case["criteria"][0]["predicate"]["value"] = False
    assert not verify_relation(case, *claim_args(claim))


def test_hash_binding_across_cases(collection):
    case = copy.deepcopy(collection[0])
    source = copy.deepcopy(collection[1]["sources"][0])
    case["sources"][0] = source
    assert not observed_relations(case, source)


def test_unknown_conflict_and_typed_predicates(collection):
    assert _predicate({}, {"field": "x", "op": "eq", "value": True}) is None
    assert _predicate({"x": 1}, {"field": "x", "op": "eq", "value": True}) is None
    assert _predicate({"x": True}, {"field": "x", "op": "ge", "value": 1}) is None
    assert _predicate({"x": 2.0}, {"field": "x", "op": "ge", "value": 1}) is True
    assert _predicate({"x": 3}, {"field": "x", "op": "le", "value": 2}) is False
    assert _predicate({"x": ["a", "b"]}, {"field": "x", "op": "eq", "value": ["a", "c"]}) is False
    with pytest.raises(ValueError, match="unknown"):
        _predicate({"x": 1}, {"field": "x", "op": "run_shell", "value": "forbidden"})
    missing = next(c for c in collection if c["gold"]["missing"])
    matrix, accepted, rejected = verify_claims(missing, all_claims(missing))
    assert accepted and not rejected
    assert all(not matrix[key] for key in missing["gold"]["missing"])
    conflict = next(c for c in collection if c["gold"]["conflicts"])
    matrix, _, _ = verify_claims(conflict, [*all_claims(conflict), {}])
    assert all(matrix[key] == {"support", "refute"} for key in conflict["gold"]["conflicts"])


def test_scoring_projection_derives_relations_not_source_annotations(collection):
    case = collection[0]
    projected = scoring_projection(case)
    assert all("relations" in s and "record" not in s for s in projected["sources"])
    assert projected["gold"] == case["gold"]
    assert all("predicate" not in c for c in projected["criteria"])
    assert all("relations" not in s for s in case["sources"])


def _record(case, arm, cost):
    """Synthetic scoring-harness check only; no model-inference claim."""
    return {
        "case_id": case["case_id"], "arm": arm, "model_id": "scoring-harness",
        **case["gold"], "claims": all_claims(case),
        "input_tokens": cost - 10, "output_tokens": 10, "attempts": 1, "failures": 0,
        "budget_tokens": 1000, "max_calls": 4,
    }


def test_metric_engine_compatibility(collection):
    arms = ("greedy", "verified_one", "fixed", "route_a", "route_b")
    rows = [_record(c, arm, 100 if arm.startswith("route") else 200) for c in collection for arm in arms]
    summary = evaluate_records(collection, rows, resamples=100)
    assert summary["full_frozen_collection"] and not summary["major_release_gate_complete"]
    model = summary["models"]["scoring-harness"]
    assert model["full_arms"]
    assert model["arms"]["route_a"]["accuracy"] == 1
    assert model["arms"]["route_b"]["missing_detection_exact"] == 1
    assert model["arms"]["route_b"]["conflict_detection_exact"] == 1
    assert model["pairwise"]["route_a"]["fixed"]["accuracy_difference"] == 0
    assert model["pairwise"]["route_a"]["fixed"]["token_savings_fraction"] == 0.5
    with pytest.raises(ValueError, match="duplicate"):
        evaluate_records(collection, [*rows, rows[0]], resamples=100)
    subset = evaluate_records(collection[:1], rows[:5], resamples=100)
    assert not subset["full_frozen_collection"]


@pytest.mark.parametrize("index", [0, 8, 16, 24])
def test_rerun_trusted_local_probe(collection, index):
    """Actual local execution independent of stored stdout and the score engine."""
    case = collection[index]
    if case["domain"] == "git" and not shutil.which("git"):
        pytest.skip("Git not available for disposable local probe")
    specification = task_specs()[index]
    option, program = specification["probes"][0]
    fresh = _capture(case, option, "s1", program, _runtime())
    orig_measures = strict_json(case["sources"][0]["record"]["stdout"])["measures"]
    fresh_measures = strict_json(fresh["record"]["stdout"])["measures"]
    assert fresh_measures == orig_measures
    # Across platforms/runtime releases raw command metadata and diagnostics can
    # differ; measured semantics, not cross-platform byte identity, is verified.
    assert fresh["text"] == case["sources"][0]["text"]
    assert observed_relations(case, fresh) == observed_relations(case, case["sources"][0])


def test_strict_json_duplicate_or_nonfinite():
    with pytest.raises(ValueError, match="duplicate"):
        strict_json('{"x":1,"x":2}')
    with pytest.raises(ValueError, match="nonfinite"):
        strict_json('{"x":NaN}')
    assert strict_json(json.dumps({"x": [0, False, None]})) == {"x": [0, False, None]}
    assert claim_keys({"options": [{"option_id": "a"}], "criteria": [{"criterion_id": "x"}]}) == {"a:x"}



def test_strict_verifier_distinguishes_valid_negative_and_unavailable(collection):
    case = collection[0]
    valid = all_claims(case)[0]
    opposite = {**valid, "stance": "support" if valid["stance"] == "refute" else "refute"}
    assert verify_relation_strict(case, *claim_args(valid)) is True
    assert verify_relation_strict(case, *claim_args(opposite)) is False
    absent = {**valid, "source_ref": "missing"}
    assert verify_relation_strict(case, *claim_args(absent)) is None
    stale_quote = {**valid, "quote": "stale"}
    assert verify_relation_strict(case, *claim_args(stale_quote)) is None
    missing = next(c for c in collection if c["gold"]["missing"])
    key = missing["gold"]["missing"][0]
    option, criterion = key.split(":")
    source = next(s for s in missing["sources"] if s["record"]["option_id"] == option)
    for stance in ("support", "refute"):
        assert verify_relation_strict(
            missing, option, criterion, stance, source["source_ref"], source["text"]
        ) is False


def test_strict_verifier_rejects_rehashed_same_reference_changed_capture(collection):
    case = copy.deepcopy(collection[0])
    claim = all_claims(case)[0]
    source = next(s for s in case["sources"] if s["source_ref"] == claim["source_ref"])
    # Forged stdout with a newly valid record digest and projection is still
    # not the exact source capture originally pinned by the frozen corpus.
    source["record"]["stdout"] = '{"measures":{"plain":false,"suffix":false},"trace":[]}'
    source["record_sha256"] = digest(source["record"])
    source["text"] = f'Observed option {source["record"]["option_id"]}: {{"plain":false,"suffix":false}}'
    claim["quote"] = source["text"]
    assert verify_relation_strict(case, *claim_args(claim)) is None
