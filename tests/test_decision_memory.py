from __future__ import annotations

import dataclasses
import json
import sqlite3
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from agh.decision_memory import (
    DecisionMemory,
    EvidenceInput,
    ReplayCase,
    ReplayVerdict,
    ReviewVerdict,
    StrategyCandidate,
    content_digest,
)

H = content_digest


def candidate(**changes) -> EvidenceInput:
    fields = {
        "claim_key": "private-claim-limit",
        "value": "private-claim-value",
        "source_id": "private-source-reference",
        "source_version": "private-version",
        "source_digest": H("actual source bytes"),
        "evidence_digest": H("actual evidence bytes"),
        "producer_id": "private-producer",
    }
    return EvidenceInput(**(fields | changes))


def accept(item: EvidenceInput) -> ReviewVerdict:
    # In production this is a host callback that checks exact bytes and
    # semantics. This deterministic fixture exercises store contracts only.
    return ReviewVerdict("accept", "private-review-reason", item.evidence_id)


def put(memory: DecisionMemory, item: EvidenceInput):
    return memory.review(item, reviewer_id="private-independent-verifier", verifier=accept)


@pytest.fixture
def memory(tmp_path: Path) -> DecisionMemory:
    return DecisionMemory(tmp_path / "memory.db")


def test_review_restart_hash_only_and_exact_binding(memory):
    item = candidate()
    receipt = put(memory, item)
    assert receipt.status == "accepted"
    assert receipt.matches(item)
    assert not receipt.matches(dataclasses.replace(item, source_version="other"))
    assert not receipt.matches(dataclasses.replace(item, evidence_digest=H("new")))
    assert receipt.reviewer_digest != receipt.producer_digest
    stamp = memory.checkpoint()
    reopened = DecisionMemory(memory.path)
    assert reopened.lookup(item.claim_key) == (receipt,)
    assert reopened.get(item.evidence_id) == receipt
    assert reopened.checkpoint(stamp) == stamp
    assert put(reopened, item) == receipt
    assert reopened.checkpoint() == stamp  # idempotent acceptance
    raw = memory.path.read_bytes()
    for text in (item.claim_key, item.value, item.source_id, item.source_version, item.producer_id,
                 "private-review-reason", "private-independent-verifier"):
        assert text.encode() not in raw


@pytest.mark.parametrize("field,value", [
    ("claim_key", ""), ("value", " "), ("source_id", None), ("source_version", ""),
    ("source_digest", "x"), ("evidence_digest", "A" * 64), ("producer_id", " "),
])
def test_candidate_validation(field, value):
    with pytest.raises(ValueError):
        candidate(**{field: value})


def test_digest_boundary_and_type_validation():
    assert H("中文") == H("中文".encode())
    assert H("different") != H(" different")
    with pytest.raises(TypeError):
        H(42)
    assert candidate(claim_key="ab", value="c").evidence_id != candidate(claim_key="a", value="bc").evidence_id
    with pytest.raises(ValueError):
        ReviewVerdict("unknown", "reason", H("one"))
    with pytest.raises(ValueError):
        ReviewVerdict("accept", "", H("one"))


def test_self_review_binding_and_callback_failures_do_not_persist(memory):
    item = candidate()
    with pytest.raises(ValueError, match="own evidence"):
        memory.review(item, reviewer_id=item.producer_id + " ", verifier=accept)
    with pytest.raises(ValueError, match="exact candidate"):
        memory.review(item, reviewer_id="reviewer", verifier=lambda _: ReviewVerdict("accept", "bad", H("other")))
    with pytest.raises(ValueError, match="exact candidate"):
        memory.review(item, reviewer_id="reviewer", verifier=lambda _: True)

    def fail(_):
        raise RuntimeError("verifier unavailable")

    with pytest.raises(RuntimeError):
        memory.review(item, reviewer_id="reviewer", verifier=fail)
    assert memory.get(item.evidence_id) is None
    assert memory.lookup(item.claim_key) == ()
    assert memory.checkpoint() == (0, "0" * 64)


def test_unresolved_re_review_and_terminal_rejection(memory):
    item = candidate()
    receipt = memory.review(
        item, reviewer_id="verifier", verifier=lambda c: ReviewVerdict("unresolved", "source missing", c.evidence_id)
    )
    assert receipt.status == "unresolved"
    assert memory.lookup(item.claim_key) == ()
    assert put(memory, item).status == "accepted"
    rejected = memory.review(
        item, reviewer_id="verifier", verifier=lambda c: ReviewVerdict("reject", "source retracted", c.evidence_id)
    )
    assert rejected.status == "rejected"
    assert memory.lookup(item.claim_key) == ()
    assert put(memory, item).status == "rejected"


def test_conflict_quarantine_and_explicit_recovery(memory):
    first = candidate()
    second = candidate(value="different", source_version="new")
    third = candidate(source_id="distinct")
    assert put(memory, first).status == "accepted"
    assert put(memory, third).status == "accepted"  # corroborates first value
    assert put(memory, second).status == "quarantined"
    for record in (first, second, third):
        assert memory.get(record.evidence_id).status == "quarantined"
    assert memory.lookup(first.claim_key) == ()
    assert put(memory, second).status == "quarantined"
    assert memory.revoke(second.evidence_id, reason="source withdrawn")
    assert not memory.revoke(second.evidence_id, reason="duplicate request")
    assert memory.lookup(first.claim_key) == ()  # no silent release
    assert put(memory, first).status == "accepted"
    assert put(memory, third).status == "accepted"
    assert tuple(r.evidence_id for r in memory.lookup(first.claim_key)) == tuple(
        sorted([first.evidence_id, third.evidence_id])
    )
    assert put(memory, second).status == "revoked"
    with pytest.raises(KeyError):
        memory.revoke(H("missing"), reason="not known")


def test_source_same_version_different_bytes_quarantine_even_across_claims(memory):
    first = candidate()
    second = candidate(claim_key="unrelated", source_digest=H("tampered source bytes"))
    put(memory, first)
    assert put(memory, second).status == "quarantined"
    assert memory.get(first.evidence_id).status == "quarantined"
    assert memory.lookup("unrelated") == memory.lookup(first.claim_key) == ()
    # Refusing a later review of an old conflicted receipt is not equivalent
    # to explicitly revoking the conflicting source.
    old = memory.review(
        second, reviewer_id="other", verifier=lambda c: ReviewVerdict("unresolved", "no longer seen", c.evidence_id)
    )
    assert old.status == "quarantined"
    assert put(memory, first).status == "quarantined"


def test_atomic_conflict_and_audit_on_transaction_failure(memory, monkeypatch):
    first = candidate()
    second = candidate(value="new value")
    put(memory, first)
    checkpoint = memory.checkpoint()

    def fail(*_):
        raise RuntimeError("simulated crash inside transaction")

    with monkeypatch.context() as patch:
        patch.setattr(DecisionMemory, "_event", staticmethod(fail))
        with pytest.raises(RuntimeError):
            put(memory, second)
    restored = DecisionMemory(memory.path)
    assert restored.checkpoint(checkpoint) == checkpoint
    assert restored.get(first.evidence_id).status == "accepted"
    assert restored.get(second.evidence_id) is None
    assert put(restored, second).status == "quarantined"


def test_independent_connections_competing_claims(memory):
    first, second = candidate(), candidate(value="different")
    barrier = threading.Barrier(2)

    def call(item):
        connection = DecisionMemory(memory.path)

        def check(c):
            barrier.wait(timeout=5)
            return accept(c)

        return connection.review(item, reviewer_id="independent", verifier=check)

    with ThreadPoolExecutor(max_workers=2) as executor:
        reports = list(executor.map(call, (first, second)))
    assert {r.status for r in reports} == {"accepted", "quarantined"}
    assert memory.get(first.evidence_id).status == memory.get(second.evidence_id).status == "quarantined"
    assert memory.lookup(first.claim_key) == ()
    assert memory.checkpoint()[0] == 3


def test_independent_process_restart(memory):
    item = candidate()
    put(memory, item)
    code = (
        "import json,sys;from agh.decision_memory import DecisionMemory;"
        "s=DecisionMemory(sys.argv[1]);r=s.get(sys.argv[2]);"
        "print(json.dumps({'status':r.status,'count':len(s.lookup(sys.argv[3]))}))"
    )
    output = subprocess.check_output(
        [sys.executable, "-c", code, str(memory.path), item.evidence_id, item.claim_key],
        cwd=Path(__file__).resolve().parents[1], text=True, encoding="utf-8",
    )
    assert json.loads(output) == {"status": "accepted", "count": 1}


def test_audit_requires_external_head_for_truncation(memory):
    item = candidate()
    put(memory, item)
    checkpoint = memory.checkpoint()
    with sqlite3.connect(memory.path) as db:
        db.execute("UPDATE dm_events SET kind='modified'")
    with pytest.raises(ValueError, match="tampered"):
        memory.checkpoint()
    with sqlite3.connect(memory.path) as db:
        db.execute("DELETE FROM dm_events")
    assert memory.checkpoint()[0] == 0
    with pytest.raises(ValueError, match="mismatch"):
        memory.checkpoint(checkpoint)


def test_materialized_identity_validation(memory):
    item = candidate()
    put(memory, item)
    with sqlite3.connect(memory.path) as db:
        db.execute("UPDATE dm_receipts SET value_digest=?", (H("tampered"),))
    with pytest.raises(ValueError, match="identity mismatch"):
        memory.lookup(item.claim_key)


def strategy(name: str = "one", **changes) -> StrategyCandidate:
    fields = {
        "scope": "workspace-secret",
        "artifact_digest": H(name),
        "producer_id": "strategy-producer",
        "training_cases": (H("train"),),
        "training_groups": (H("train-group"),),
    }
    return StrategyCandidate(**(fields | changes))


def evaluator(prefix: str, *, score=0.8, cost=10, cases=4, groups=2):
    def evaluate(proposal, baseline):
        return ReplayVerdict(
            proposal.candidate_id, baseline, H(prefix + "-replay"),
            tuple(
                ReplayCase(H(f"{prefix}-{i}"), H(f"{prefix}-group-{i % groups}"), 0.7, score, 15, cost)
                for i in range(cases)
            ),
        )
    return evaluate


def start(memory, proposal):
    memory.initialize_strategy(proposal.scope, H("baseline"), authority_id="trusted-host")
    return H("baseline")


def promote(memory, proposal, evaluate):
    return memory.promote(proposal, reviewer_id="independent-evaluator", evaluate=evaluate)


def test_strategy_persisted_promotion_rollback_and_no_raw_secrets(memory):
    proposal = strategy()
    baseline = start(memory, proposal)
    assert memory.active_strategy(proposal.scope) == baseline
    start(memory, proposal)  # baseline is idempotent
    receipt = promote(memory, proposal, evaluator("holdout-a"))
    assert receipt.status == "promoted" and receipt.artifact_digest == proposal.artifact_digest
    new = DecisionMemory(memory.path)
    assert new.active_strategy(proposal.scope) == proposal.artifact_digest
    with pytest.raises(ValueError, match="already has an initialized strategy"):
        new.initialize_strategy(proposal.scope, baseline, authority_id="trusted-host")
    second = strategy("second")
    assert promote(new, second, evaluator("holdout-b", score=0.7)).status == "promoted"  # equal quality, fewer tokens
    assert new.rollback(proposal.scope, reason="private rollback reason") == proposal.artifact_digest
    assert new.rollback(proposal.scope, reason="control override") == baseline
    with pytest.raises(ValueError, match="no prior"):
        new.rollback(proposal.scope, reason="already baseline")
    assert DecisionMemory(memory.path).active_strategy(proposal.scope) == baseline
    raw = memory.path.read_bytes()
    for text in (proposal.scope, proposal.producer_id, "independent-evaluator", "private rollback reason",
                 "trusted-host", "holdout-a", "train-group"):
        assert text.encode() not in raw
    assert memory.checkpoint()[0] == 5


@pytest.mark.parametrize("score,cost", [(0.6, 1), (0.7, 15), (0.7, 20)])
def test_failed_quality_or_cost_gate_consumes_valid_holdout(memory, score, cost):
    proposal = strategy()
    baseline = start(memory, proposal)
    assert promote(memory, proposal, evaluator("exposed", score=score, cost=cost)).status == "rejected"
    assert memory.active_strategy(proposal.scope) == baseline
    with pytest.raises(ValueError, match="already recorded"):
        promote(memory, proposal, evaluator("different"))
    with pytest.raises(ValueError, match="already consumed"):
        promote(memory, strategy("new"), evaluator("exposed"))
    assert memory.active_strategy(proposal.scope) == baseline


def test_replay_requires_exact_baseline_candidate_and_no_self_judging(memory):
    proposal = strategy()
    baseline = start(memory, proposal)
    test = evaluator("heldout")
    with pytest.raises(ValueError, match="own replay"):
        memory.promote(proposal, reviewer_id=proposal.producer_id, evaluate=test)
    with pytest.raises(ValueError, match="exact candidate"):
        promote(memory, proposal, lambda p, b: dataclasses.replace(test(p, b), candidate_id=H("wrong")))
    with pytest.raises(ValueError, match="exact candidate"):
        promote(memory, proposal, lambda p, b: dataclasses.replace(test(p, b), baseline_digest=H("wrong")))
    assert memory.active_strategy(proposal.scope) == baseline
    assert memory.checkpoint()[0] == 1
    assert promote(memory, proposal, test).status == "promoted"


def test_training_overlap_by_case_and_source_group(memory):
    proposal = strategy()
    baseline = start(memory, proposal)

    def leaked(p, b, field, digest):
        good = evaluator("leak")(p, b)
        return dataclasses.replace(good, cases=(dataclasses.replace(good.cases[0], **{field: digest}), *good.cases[1:]))

    for field, digest in (("case_digest", proposal.training_cases[0]), ("group_digest", proposal.training_groups[0])):
        with pytest.raises(ValueError, match="overlaps training"):
            promote(memory, proposal, lambda p, b, f=field, d=digest: leaked(p, b, f, d))
    assert memory.active_strategy(proposal.scope) == baseline


def test_replay_reuse_new_cases_same_group_and_shared_replay_digest(memory):
    first = strategy()
    start(memory, first)
    assert promote(memory, first, evaluator("old")).status == "promoted"
    second = strategy("two")
    for field, digest in (("group_digest", H("old-group-1")), ("case_digest", H("old-1"))):
        def reuse(p, b, f=field, d=digest):
            replay = evaluator("fresh")(p, b)
            return dataclasses.replace(
                replay, cases=(dataclasses.replace(replay.cases[0], **{f: d}), *replay.cases[1:])
            )
        with pytest.raises(ValueError, match="already consumed"):
            promote(memory, second, reuse)
    with pytest.raises(ValueError, match="already consumed"):
        promote(
            memory, second, lambda p, b: dataclasses.replace(evaluator("fresh")(p, b), replay_digest=H("old-replay"))
        )
    assert memory.active_strategy(first.scope) == first.artifact_digest
    # All inserts for failed validation were rolled back.
    assert promote(memory, second, evaluator("fresh")).status == "promoted"


@pytest.mark.parametrize("cases,groups", [(3, 2), (5, 1)])
def test_holdout_minimum_examples_and_groups(memory, cases, groups):
    proposal = strategy()
    start(memory, proposal)
    with pytest.raises(ValueError, match="insufficient"):
        promote(memory, proposal, evaluator("small", cases=cases, groups=groups))


def test_stale_evaluator_cannot_promote_after_pointer_aba(memory):
    proposal = strategy()
    baseline = start(memory, proposal)

    def stale(p, b):
        other = strategy("parallel")
        assert promote(DecisionMemory(memory.path), other, evaluator("independent")).status == "promoted"
        assert memory.rollback(proposal.scope, reason="human override") == baseline
        return evaluator("stale")(p, b)

    receipt = promote(memory, proposal, stale)
    assert receipt.status == "stale"
    assert memory.active_strategy(proposal.scope) == baseline
    with pytest.raises(ValueError, match="already consumed"):
        promote(memory, strategy("fresh artifact"), evaluator("stale"))


def test_promotion_transaction_failure_preserves_pointer_and_holdout(memory, monkeypatch):
    proposal = strategy()
    baseline = start(memory, proposal)
    checkpoint = memory.checkpoint()

    def fail(*_):
        raise RuntimeError("transaction aborted")

    with monkeypatch.context() as patch:
        patch.setattr(DecisionMemory, "_event", staticmethod(fail))
        with pytest.raises(RuntimeError):
            promote(memory, proposal, evaluator("failed"))
    assert DecisionMemory(memory.path).active_strategy(proposal.scope) == baseline
    assert memory.checkpoint(checkpoint) == checkpoint
    assert promote(memory, proposal, evaluator("failed")).status == "promoted"


@pytest.mark.parametrize("field,value", [
    ("baseline_score", float("nan")), ("candidate_score", float("inf")), ("candidate_score", -1),
    ("candidate_score", 2), ("baseline_score", True), ("candidate_tokens", -1), ("baseline_tokens", True),
    ("candidate_tokens", 0.5), ("case_digest", "bad"),
])
def test_invalid_replay_case(field, value):
    kwargs = {
        "case_digest": H("test"), "group_digest": H("group"), "baseline_score": 0.5,
        "candidate_score": 0.7, "baseline_tokens": 10, "candidate_tokens": 12,
    }
    with pytest.raises(ValueError):
        ReplayCase(**(kwargs | {field: value}))


def test_duplicate_case_and_incomplete_training_contract():
    proposal = strategy()
    report = evaluator("set")(proposal, H("baseline"))
    with pytest.raises(ValueError, match="duplicate"):
        dataclasses.replace(report, cases=(report.cases[0], report.cases[0]))
    with pytest.raises(ValueError, match="both training"):
        strategy(training_groups=())
    with pytest.raises(ValueError, match="duplicate"):
        strategy(training_cases=(H("same"), H("same")))


def test_missing_baseline_and_memory_mode(memory):
    proposal = strategy()
    assert memory.active_strategy(proposal.scope) is None
    with pytest.raises(ValueError, match="trusted baseline"):
        promote(memory, proposal, evaluator("fresh"))
    with pytest.raises(ValueError, match="not initialized"):
        memory.rollback(proposal.scope, reason="none active")
    with pytest.raises(ValueError, match="file-backed"):
        DecisionMemory(":memory:")


def test_invalid_inputs_and_unsupported_version(memory, tmp_path):
    item = candidate()
    put(memory, item)
    with pytest.raises(TypeError, match="EvidenceInput"):
        memory.review({}, reviewer_id="reviewer", verifier=accept)
    with pytest.raises(TypeError, match="StrategyCandidate"):
        memory.promote({}, reviewer_id="reviewer", evaluate=evaluator("invalid"))
    with pytest.raises(ValueError, match="bounded tuple"):
        strategy(training_cases=[H("case")])
    proposal = strategy()
    report = evaluator("valid")(proposal, H("baseline"))
    with pytest.raises(ValueError, match="bounded tuple"):
        dataclasses.replace(report, cases=list(report.cases))
    with pytest.raises(ValueError, match="invalid replay case"):
        dataclasses.replace(report, cases=(None,))
    with sqlite3.connect(memory.path) as db:
        db.execute("UPDATE dm_receipts SET status='incorrect'")
    with pytest.raises(ValueError, match="invalid decision receipt status"):
        memory.get(item.evidence_id)

    future = tmp_path / "version.db"
    with sqlite3.connect(future) as db:
        db.execute("CREATE TABLE dm_meta (version INTEGER PRIMARY KEY)")
        db.execute("INSERT INTO dm_meta VALUES (2)")
    with pytest.raises(ValueError, match="unsupported"):
        DecisionMemory(future)
    with sqlite3.connect(future) as db:
        assert db.execute("SELECT version FROM dm_meta").fetchall() == [(2,)]


def test_minority_regression_is_not_hidden_by_average_gain(memory):
    proposal = strategy()
    baseline = start(memory, proposal)

    def regress(p, b):
        report = evaluator("minority", score=1)(p, b)
        bad = dataclasses.replace(report.cases[0], candidate_score=0.5)
        return dataclasses.replace(report, cases=(bad, *report.cases[1:]))

    assert promote(memory, proposal, regress).status == "rejected"
    assert memory.active_strategy(proposal.scope) == baseline


def test_replay_report_hash_commits_case_order_independently_and_exact_scores():
    proposal = strategy()
    report = evaluator("order")(proposal, H("baseline"))
    assert report.receipt_digest == dataclasses.replace(report, cases=report.cases[::-1]).receipt_digest
    changed = dataclasses.replace(report.cases[0], candidate_score=0.8000000000001)
    assert report.receipt_digest != dataclasses.replace(report, cases=(changed, *report.cases[1:])).receipt_digest


def test_verified_batch_conflict_is_atomic_and_reports_final_statuses(memory):
    first = candidate()
    conflicting = candidate(value="opposed",source_version="new")
    unrelated = candidate(claim_key="other",source_id="other")
    stamp = memory.checkpoint()
    with sqlite3.connect(memory.path) as db:
        db.execute("""
            CREATE TRIGGER fail_last BEFORE INSERT ON dm_receipts
            WHEN (SELECT count(*) FROM dm_receipts)>=2
            BEGIN SELECT RAISE(ABORT,'injected batch failure'); END
        """)
    with pytest.raises(sqlite3.IntegrityError,match="batch failure"):
        memory.review_verified_batch((first,conflicting,unrelated),reviewer_id="checker",verifier=accept)
    assert memory.checkpoint(stamp)==stamp
    assert all(memory.get(c.evidence_id) is None for c in (first,conflicting,unrelated))
    with sqlite3.connect(memory.path) as db:
        db.execute("DROP TRIGGER fail_last")
    results=memory.review_verified_batch((first,conflicting,unrelated),reviewer_id="checker",verifier=accept)
    assert tuple(r.status for r in results)==("quarantined","quarantined","accepted")
    assert memory.lookup(first.claim_key)==()


def test_verified_batch_no_callback_or_write_on_duplicate(memory):
    item = candidate()
    with pytest.raises(ValueError,match="duplicate evidence"):
        memory.review_verified_batch((item,item),reviewer_id="checker",
                                     verifier=lambda _:pytest.fail("duplicate touched verifier"))
    assert memory.checkpoint()==(0,"0"*64)


def test_verified_batch_callbacks_outside_lock_and_terminal_revocation(memory):
    first = candidate()
    second = candidate(claim_key="other",source_id="other")
    put(memory, first)
    calls = []

    def check(item):
        calls.append(item.evidence_id)
        if item == second:
            # A distinct SQLite connection writes while the callback runs,
            # then the batched write must respect terminal revocation.
            reopened = DecisionMemory(memory.path)
            assert reopened.revoke(first.evidence_id,reason="external host withdrawal")
        return accept(item)

    result=memory.review_verified_batch((first,second),reviewer_id="checker",verifier=check)
    assert calls==[first.evidence_id,second.evidence_id]
    assert tuple(r.status for r in result)==("revoked","accepted")
    assert memory.lookup(first.claim_key)==()


def test_native_gate_disagreement_does_not_consume_holdout(memory, monkeypatch):
    native = pytest.importorskip("agh_evidence")
    from agh.rust_preview import rust_runtime

    proposal = strategy()
    baseline = start(memory, proposal)
    with rust_runtime() as runtime:
        with monkeypatch.context() as patch:
            patch.setattr(native, "improvement", lambda _: True)
            with pytest.raises(ValueError, match="disagrees"):
                promote(memory, proposal, evaluator("held", score=0.6, cost=1))
        assert promote(memory, proposal, evaluator("held", score=0.6, cost=1)).status == "rejected"
        assert not runtime.fallbacks and memory.active_strategy(proposal.scope) == baseline
