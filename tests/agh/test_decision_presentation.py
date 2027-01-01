"""Independent host authority/proposal tests, no paid or simulated model claim."""
from __future__ import annotations

import hashlib
import json
import random
from dataclasses import replace

import pytest

from agh.decision import DecisionProblem
from agh.decision_bound import decide_bound_records
from agh.decision_presentation import review_bound_proposal
from agh.decision_records import RecordBinding, RecordPredicate


def build(records, options=("A", "B"), criteria=("x", "y")):
    sources = tuple(
        (f"s{i}", d if isinstance(d, str) else json.dumps(d, sort_keys=True)) for i, (_, d) in enumerate(records)
    )
    problem = DecisionProblem(
        "Fictional catalog records only", tuple((o, o) for o in options), tuple((c, c) for c in criteria), sources,
    )
    bindings = {
        ref: RecordBinding(o, hashlib.sha256(text.encode()).hexdigest())
        for (ref, text), (o, _) in zip(sources, records, strict=True)
    }
    rules = {c: RecordPredicate((c,), "eq", 1) for c in criteria}
    return problem, bindings, rules


def winner():
    return build([("A", {"x": 1}), ("A", {"y": 1}), ("B", {"x": 1, "y": 0})])


@pytest.mark.parametrize(
    "proposal,status",
    [
        ('{"choice":"A","refs":["s1","s0"]}', "match"),
        ('{"choice":"A","refs":["s0"]}', "mismatch"),
        ('{"choice":"A","refs":["s0","s1","s2"]}', "mismatch"),
        ('{"choice":"B","refs":["s2"]}', "mismatch"),
        ('{"choice":"unknown","refs":[]}', "mismatch"),
        ('{"choice":"A","refs":["s0","s0"]}', "invalid"),
        ('{"choice":"A","choice":"B","refs":["s0","s1"]}', "invalid"),
        ('{"choice":"A","refs":["s0","s1"],"explanation":"invented"}', "invalid"),
        ('{"choice":"A","refs":["s0","s1"],"refs":[]}', "invalid"),
        ('{"choice":true,"refs":["s0"]}', "invalid"),
        ('{"choice":"A","refs":"s0"}', "invalid"),
        ('{"choice":"A","refs":[NaN]}', "invalid"),
        ('{"choice":"A","refs":["\\ud800"]}', "invalid"),
        ('{"choice":"A","refs":["s0",{}]}', "invalid"),
        ('not JSON', "invalid"),
        ('{"choice":"A","refs":["s0","s1"]}' + ' ' * 8192, "invalid"),
        (None, "not_supplied"),
    ],
)
def test_exact_model_proposal_only_changes_advisory_status(proposal, status):
    args = winner()
    expected = review_bound_proposal(*args)
    verified = review_bound_proposal(*args, proposal=proposal)
    assert (verified.option_id, verified.refs, verified.reason) == ("A", ("s0", "s1"), "unique")
    assert verified.proposal_status == status
    assert verified == replace(expected, proposal_status=status)
    assert not verified.eligible_learning


@pytest.mark.parametrize(
    "records,reason,slot_state",
    [
        ([("A", {"x": 1, "y": 1}), ("B", {"x": 1, "y": 1})], "nonunique", "support"),
        ([("A", {"x": 1, "y": 0}), ("B", {"x": 0, "y": 1})], "nonunique", "refute"),
        ([("A", {"x": 1, "y": 1}), ("A", {"x": 0, "y": 1}), ("B", {"x": 0, "y": 1})], "conflict", "conflict"),
        ([("A", {"x": 1, "y": 1}), ("B", {"x": 0})], "missing", "missing"),
        ([("A", '{"x":1,"x":0,"y":1}'), ("B", {"x": 0, "y": 1})], "unresolved", "unresolved"),
    ],
)
def test_abstention_cannot_be_overridden(records, reason, slot_state):
    args = build(records)
    wrong = review_bound_proposal(*args, proposal='{"choice":"A","refs":["s0"]}')
    assert wrong.option_id is None and wrong.reason == reason and wrong.refs == ()
    assert wrong.proposal_status == "mismatch" and not wrong.eligible_learning
    assert slot_state in {s.status for s in wrong.slots}
    right = review_bound_proposal(*args, proposal='{"choice":"unknown","refs":[]}')
    assert right == replace(wrong, proposal_status="match")


def test_budget_unknown_not_learning_or_verified_support():
    args = winner()
    view = review_bound_proposal(*args, max_checks=1, proposal='{"choice":"unknown","refs":[]}')
    assert view.reason == "budget" and view.option_id is None
    assert view.checks == 0 and view.required_checks == 6
    assert view.proposal_status == "match" and not view.eligible_learning
    assert all(s.status == "unresolved" and s.support_refs == s.refute_refs == () for s in view.slots)


def test_grouped_view_no_model_prose_or_authority_leak():
    view = review_bound_proposal(*winner(), proposal='{"choice":"B","refs":["injected model text"]}')
    grouped = view.grouped_evidence()
    assert set(grouped) == {"slots"}
    assert grouped["slots"]["A"]["x"] == {"state": "support", "support": ["s0"], "refute": []}
    assert grouped["slots"]["B"]["y"] == {"state": "refute", "support": [], "refute": ["s2"]}
    serialized = json.dumps(view.as_dict())
    assert "injected model text" not in serialized
    assert view.option_id == "A" and not view.eligible_learning
    grouped["slots"]["A"]["x"]["support"].append("forged")
    assert view.grouped_evidence()["slots"]["A"]["x"]["support"] == ["s0"]


def test_capture_changed_requires_fresh_computation():
    p, b, r = winner()
    assert review_bound_proposal(p, b, r).option_id == "A"
    changed = replace(p, sources=((p.sources[0][0], '{"x":0}'), *p.sources[1:]))
    result = review_bound_proposal(changed, b, r, proposal='{"choice":"A","refs":["s0","s1"]}')
    assert result.option_id is None and result.reason == "unresolved" and result.proposal_status == "mismatch"


def test_fresh_concurrent_like_independent_tasks_no_state():
    rng = random.Random(919)
    for _ in range(180):
        options = ("A", "B", "C")
        records = [(o, {"x": rng.randint(0, 1), "y": rng.randint(0, 1)}) for o in options]
        records.append((rng.choice(options), {"x": rng.randint(0, 1)}))
        rng.shuffle(records)
        args = build(records, options)
        prior = decide_bound_records(*args)
        view = review_bound_proposal(*args)
        assert (view.option_id, view.reason, view.checks) == (prior.option_id, prior.reason, prior.checks)
        expected = {f.source_ref for f in prior.facts if f.option == prior.option_id and f.stance == "support"}
        assert set(view.refs) == expected
        assert not view.eligible_learning
