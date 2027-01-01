"""Independent synthetic fixtures for guarded structural replay + anchored feedback."""

from __future__ import annotations

import json
import sqlite3
from dataclasses import replace

import pytest

from agh.decision import DecisionProblem
from agh.decision_feedback import remember_guarded_feedback, verify_anchored_guarded_trace
from agh.decision_guarded import recheck_guarded_choice, run_guarded_mother_decision, run_guarded_single_decision
from agh.decision_memory import DecisionMemory, content_digest
from agh.decision_model import DecisionModel
from agh.decision_single import DecisionControl, Perspective, SingleDecisionConfig
from agh.eventlog import EventLog
from agh.hive_evidence import EvidenceVerdict
from agh.hive_matched import ModelReply


def problem(note=False):
    a = '{"o":"a","v":"support","revision":2}' if note else '{"o":"a","v":"support"}'
    return DecisionProblem(
        "Choose fixture with independently verified criterion",
        (("a", "fixture A"), ("b", "fixture B")),
        (("c", "criterion"),),
        (("sa", a), ("sb", '{"o":"b","v":"refute"}')),
    )


def verify(o, c, v, ref, quote):
    value = json.loads(quote)
    return c == "c" and (o, v) == (value["o"], value["v"])


class Backend:
    def count_prompt(self, prompt):
        return 30

    def complete_decision(self, prompt, *, schema, max_output_tokens, seed):
        values = {"a:c": {"support": "sa", "refute": "none"}, "b:c": {"support": "none", "refute": "sb"}}
        return ModelReply(json.dumps({k: values[k] for k in schema["properties"]}), 30, 10)


def model():
    return DecisionModel(Backend(), mode="slots")


def execute(p, log=None, route="single", **kwargs):
    if route == "single":
        return run_guarded_single_decision(
            p,
            model(),
            verify,
            coverage_verifier=verify,
            log=log,
            **kwargs,
        )
    return run_guarded_mother_decision(
        p,
        {"worker-a": model(), "worker-b": model()},
        verify,
        coverage_verifier=verify,
        log=log,
        **kwargs,
    )


def spy(cases, verdict=verify):
    def callback(*args):
        cases.append(args)
        return verdict(*args)

    return callback


def feedback(p, r, log, memory, verifier=verify, **kwargs):
    params = {
        "expected_head": log.head(),
        "expected_size": log.size(),
        "max_total_probes": 10,
        "scope": "fixture-scope",
        "source_versions": {ref: "v1" for ref, _ in p.sources},
        "producer_id": "independent-producer",
        "reviewer_id": "host-reviewer",
    }
    return remember_guarded_feedback(p, r, log, memory, verifier, **(params | kwargs))


def anchor(p, r, log, **kwargs):
    return verify_anchored_guarded_trace(
        p, r, log, **({"expected_head": log.head(), "expected_size": log.size()} | kwargs)
    )


@pytest.mark.parametrize(
    "kind",
    [
        "empty_raw",
        "undercounted",
        "orphan",
        "rejected_evidence",
        "duplicate_evidence",
        "duplicate_view",
        "derived_fields",
        "wrong_quote",
        "unknown_usage",
        "malformed_raw",
    ],
)
def test_structural_forgery_refused_before_coverage(kind):
    p = problem()
    r = execute(p)
    assert r.status == "decided" and len(r.raw.attempts) == 2 and r.raw.known_tokens == 80
    raw = r.raw
    changes = {}
    if kind == "empty_raw":
        changes = {"attempts": (), "verified_evidence": (), "known_tokens": 0}
    elif kind == "undercounted":
        changes = {"known_tokens": 0}
    elif kind == "orphan":
        changes = {"attempts": tuple(replace(a, verified_digests=()) for a in raw.attempts)}
    elif kind == "rejected_evidence":
        a = replace(raw.verified_evidence[0], verdict=EvidenceVerdict("reject", "fixture forged"))
        changes = {"verified_evidence": (a, *raw.verified_evidence[1:])}
    elif kind == "duplicate_evidence":
        changes = {"verified_evidence": (*raw.verified_evidence, raw.verified_evidence[0])}
    elif kind == "duplicate_view":
        changes = {"attempts": (raw.attempts[0], replace(raw.attempts[1], perspective=raw.attempts[0].perspective))}
    elif kind == "derived_fields":
        changes = {"supported_options": ()}
    elif kind == "wrong_quote":
        a = replace(
            raw.verified_evidence[0], candidate=replace(raw.verified_evidence[0].candidate, evidence_text="unbound")
        )
        changes = {"verified_evidence": (a, *raw.verified_evidence[1:])}
    elif kind == "unknown_usage":
        changes = {"unknown_usage": 1}
    cases = []
    bad = replace(r, raw=None if kind == "malformed_raw" else replace(raw, **changes))
    assert not recheck_guarded_choice(p, bad, spy(cases))
    assert not cases
    assert recheck_guarded_choice(p, r, spy(cases)) and len(cases) == 8


@pytest.mark.parametrize("route", ["single", "mother"])
def test_guarded_feedback_restart_duplicate_no_strategy_activation(tmp_path, route):
    p = problem()
    log = EventLog(tmp_path / "run.jsonl")
    r = execute(p, log, route)
    assert r.status == "decided" and anchor(p, r, log)
    held = (log.head(), log.size())
    memory = DecisionMemory(tmp_path / "memory.db")
    baseline = content_digest("opaque initial strategy")
    memory.initialize_strategy("fixture-scope", baseline, authority_id="host baseline")
    calls = []
    f = feedback(p, r, log, memory, spy(calls))
    assert len(calls) == f.verification_probes == 10
    assert (f.anchor_head, f.anchor_size) == held
    assert tuple(x.status for x in f.receipts) == ("accepted", "accepted")
    assert memory.active_strategy("fixture-scope") == baseline
    stamp = memory.checkpoint()
    assert stamp[0] == 3
    reopened_log, reopened_memory = EventLog(log.path), DecisionMemory(memory.path)
    calls.clear()
    duplicate = feedback(
        p,
        r,
        reopened_log,
        reopened_memory,
        spy(calls),
        expected_head=held[0],
        expected_size=held[1],
    )
    assert duplicate == f and len(calls) == 10
    assert reopened_memory.checkpoint(stamp) == stamp
    assert reopened_memory.active_strategy("fixture-scope") == baseline
    assert b"fixture A" not in log.path.read_bytes() and b"fixture A" not in memory.path.read_bytes()
    assert b"independent-producer" not in memory.path.read_bytes()


@pytest.mark.parametrize("route", ["single", "mother"])
def test_anchor_and_total_probe_gate_no_callbacks(tmp_path, route):
    p = problem()
    log = EventLog(tmp_path / "run.jsonl")
    r = execute(p, log, route)
    memory = DecisionMemory(tmp_path / "memory.db")
    calls = []
    for bad in (
        {"max_total_probes": 9},
        {"expected_head": "0" * 64},
        {"expected_size": log.size() + 1},
        {"reviewer_id": "independent-producer"},
        {"max_total_probes": True},
    ):
        with pytest.raises(ValueError):
            feedback(p, r, log, memory, spy(calls), **bad)
        assert not calls and memory.checkpoint() == (0, "0" * 64)
    # An intact final-only chain with a fresh supplied head is not a raw route trace.
    forged = EventLog(tmp_path / "final-only.jsonl")
    forged.append(log.entries[-1].type, log.entries[-1].payload)
    assert not anchor(p, r, forged)
    with pytest.raises(ValueError):
        feedback(p, r, forged, memory, spy(calls))
    assert not calls and memory.checkpoint() == (0, "0" * 64)
    # Old externally retained checkpoint cannot certify a longer log.
    oldhead, oldsize = log.head(), log.size()
    log.append("extra", {"synthetic": True})
    assert not anchor(p, r, log, expected_head=oldhead, expected_size=oldsize)
    with pytest.raises(ValueError):
        feedback(p, r, log, memory, spy(calls), expected_head=oldhead, expected_size=oldsize)
    assert not calls


@pytest.mark.parametrize("changed", ["max_tokens", "min_views", "attempt_hash", "perspectives_hash"])
def test_valid_hash_chain_with_wrong_raw_trace_semantics_is_not_feedback(tmp_path, changed):
    p = problem()
    log = EventLog(tmp_path / "good.jsonl")
    r = execute(p, log)
    other = EventLog(tmp_path / "altered.jsonl")
    for e in log.entries:
        payload = e.payload
        if e.type == "decision.single.opened":
            if changed in {"max_tokens", "min_views"}:
                config = dict(payload["config"])
                config[changed] = 1 if changed == "max_tokens" else 3
                payload = payload | {"config": config}
            elif changed == "perspectives_hash":
                payload = payload | {"perspectives_sha256": "0" * 64}
        if e.type == "decision.single.read" and changed == "attempt_hash":
            payload = payload | {"record_sha256": "0" * 64}
        other.append(e.type, payload)
    other.verify_against(other.head(), other.size())
    assert not anchor(p, r, other)
    memory = DecisionMemory(tmp_path / "mem.db")
    calls = []
    with pytest.raises(ValueError):
        feedback(p, r, other, memory, spy(calls))
    assert not calls and memory.checkpoint() == (0, "0" * 64)


def test_custom_frozen_perspectives_and_config_are_bound(tmp_path):
    p = problem()
    log = EventLog(tmp_path / "custom.jsonl")
    views = tuple(Perspective(f"fixture-{i}", f"independent perspective variant {i}") for i in range(3))
    r = execute(p, log, perspectives=views, config=SingleDecisionConfig(min_views=3, max_views=3, max_tokens=2000))
    assert r.status == "decided" and r.raw.known_tokens == 120 and len(r.raw.attempts) == 3
    assert not anchor(p, r, log)
    assert anchor(p, r, log, perspectives=views)
    changed = (replace(views[0], instruction="other instruction"), *views[1:])
    assert not anchor(p, r, log, perspectives=changed)
    memory = DecisionMemory(tmp_path / "memory.db")
    f = feedback(p, r, log, memory, perspectives=views)
    assert f.verification_probes == 10


@pytest.mark.parametrize("fault", ["unknown", "late_positive", "anchor_drift", "sql_abort"])
def test_feedback_drift_and_failure_atomic_no_new_receipts(tmp_path, fault):
    p = problem()
    log = EventLog(tmp_path / "run.jsonl")
    r = execute(p, log)
    memory = DecisionMemory(tmp_path / "mem.db")
    calls = []
    before = memory.checkpoint()
    if fault == "sql_abort":
        with sqlite3.connect(memory.path) as db:
            db.execute(
                "CREATE TRIGGER abort_second BEFORE INSERT ON dm_receipts "
                "WHEN (SELECT count(*) FROM dm_receipts)>0 "
                "BEGIN SELECT RAISE(ABORT,'fixture second insert failure'); END"
            )

    def callback(*args):
        calls.append(args)
        if fault == "unknown" and len(calls) == 2:
            return None
        if fault == "late_positive" and len(calls) == 10:
            return False
        if fault == "anchor_drift" and len(calls) == 10:
            EventLog(log.path).append("external.change", {"fixture": True})
        return verify(*args)

    expected = sqlite3.IntegrityError if fault == "sql_abort" else ValueError
    with pytest.raises(expected):
        feedback(p, r, log, memory, callback)
    assert len(calls) == (8 if fault == "unknown" else 10)
    assert memory.checkpoint(before) == before
    with sqlite3.connect(memory.path) as db:
        assert db.execute("SELECT count(*) FROM dm_receipts").fetchone()[0] == 0


@pytest.mark.parametrize("route", ["single", "mother"])
def test_manual_decision_never_learns_as_autonomous_feedback(tmp_path, route):
    p = problem()
    log = EventLog(tmp_path / "manual.jsonl")
    control = DecisionControl()
    control.override("a", "authorized fixture override")
    r = execute(p, log, route, **({"control": control} if route == "single" else {"final_control": control}))
    assert r.status == "intervened"
    mem = DecisionMemory(tmp_path / "mem.db")
    calls = []
    with pytest.raises(ValueError):
        feedback(p, r, log, mem, spy(calls))
    assert not calls and mem.checkpoint() == (0, "0" * 64)


def test_same_source_version_changed_bytes_quarantine_receipts(tmp_path):
    mem = DecisionMemory(tmp_path / "mem.db")
    old = problem()
    log = EventLog(tmp_path / "old.jsonl")
    ro = execute(old, log)
    f0 = feedback(old, ro, log, mem)
    assert all(x.status == "accepted" for x in f0.receipts)
    new = problem(note=True)
    log = EventLog(tmp_path / "new.jsonl")
    rn = execute(new, log)
    f1 = feedback(new, rn, log, mem)
    assert tuple(x.status for x in f1.receipts) == ("quarantined", "accepted")
    assert mem.get(f0.receipts[0].evidence_id).status == "quarantined"
    assert mem.lookup("fixture-scope:a:c") == ()
