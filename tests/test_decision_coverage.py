import pytest

from agh.decision import DecisionProblem
from agh.decision_coverage import audit_source_coverage

PROBLEM = DecisionProblem(
    "Select a backup strategy",
    (("a", "A"), ("b", "B")),
    (("restore", "restore passed"),),
    (("r1", '{"option":"a","criterion":"restore","result":"pass"}'),
     ("r2", '{"option":"b","criterion":"restore","result":"fail"}')),
)


def verifier(o, c, v, s, q):
    # Independent executable verifier for structured record sources. No gold
    # answer or model proposals; derive the relation from actual source bytes.
    import json
    record = json.loads(q)
    return (o, c, v) == (record["option"], record["criterion"],
                         "support" if record["result"] == "pass" else "refute")


def test_complete_exact_coverage_and_confirm():
    report = audit_source_coverage(PROBLEM, verifier)
    assert report.complete and report.decision == "a" and report.confirms("a")
    assert not report.confirms("b") and report.attempted_probes == report.required_probes == 8
    assert not report.missing and not report.conflicts


def test_conflict_not_hidden_by_model_selection():
    problem = DecisionProblem(PROBLEM.question, PROBLEM.options, PROBLEM.criteria,
                              (*PROBLEM.sources, ("r3", '{"option":"a","criterion":"restore","result":"fail"}')))
    report = audit_source_coverage(problem, verifier)
    assert report.complete and report.decision is None and report.conflicts == ("a:restore",)
    assert not report.confirms("a")


def test_missing_distinguished_from_incomplete_scan():
    problem = DecisionProblem(PROBLEM.question, PROBLEM.options, PROBLEM.criteria, PROBLEM.sources[:1])
    report = audit_source_coverage(problem, verifier)
    assert report.complete and report.missing == ("b:restore",) and report.decision is None
    limited = audit_source_coverage(problem, verifier, max_probes=1)
    assert not limited.complete and not limited.missing and limited.decision is None
    assert limited.unresolved == ("a:restore", "b:restore")


def test_verifier_outage_and_bad_budget():
    report = audit_source_coverage(PROBLEM, lambda *args: None)
    assert not report.complete and not report.missing and report.unresolved == ("a:restore", "b:restore")
    with pytest.raises(ValueError):
        audit_source_coverage(PROBLEM, verifier, max_probes=True)


def test_memory_rechecks_and_quarantines_conflicts(tmp_path):
    from agh.decision_coverage import remember_coverage
    from agh.decision_memory import DecisionMemory

    db = tmp_path / "coverage.sqlite"
    memory = DecisionMemory(db)
    result = audit_source_coverage(PROBLEM, verifier)
    receipts = remember_coverage(PROBLEM, result, memory, verifier, scope="backup-drill",
                                 source_versions={"r1": "1", "r2": "1"}, producer_id="agent", reviewer_id="checker")
    assert {r.status for r in receipts} == {"accepted"}
    reopened = DecisionMemory(db)
    assert len(reopened.lookup("backup-drill:a:restore")) == 1
    updated = DecisionProblem(PROBLEM.question, PROBLEM.options, PROBLEM.criteria,
                              (*PROBLEM.sources, ("r3", '{"option":"a","criterion":"restore","result":"fail"}')))
    receipts = remember_coverage(updated, audit_source_coverage(updated, verifier), reopened, verifier,
                                 scope="backup-drill", source_versions={"r1": "1", "r2": "1", "r3": "1"},
                                 producer_id="agent", reviewer_id="checker")
    assert {r.status for r in receipts} == {"accepted", "quarantined"}
    assert reopened.lookup("backup-drill:a:restore") == ()
    # Verify a new review cannot resurrect revoked evidence automatically.
    r2 = reopened.lookup("backup-drill:b:restore")[0]
    reopened.revoke(r2.evidence_id, reason="new test invalidated old result")
    assert reopened.lookup("backup-drill:b:restore") == ()


def test_learning_rejects_stale_review_that_omits_new_conflict(tmp_path):
    from agh.decision_coverage import remember_coverage
    from agh.decision_memory import DecisionMemory

    memory = DecisionMemory(tmp_path / "stale.sqlite")
    old = audit_source_coverage(PROBLEM, verifier)
    changed = DecisionProblem(PROBLEM.question, PROBLEM.options, PROBLEM.criteria,
                              (*PROBLEM.sources, ("r3", '{"option":"a","criterion":"restore","result":"fail"}')))
    with pytest.raises(ValueError, match="coverage changed"):
        remember_coverage(changed, old, memory, verifier, scope="drill", producer_id="agent",
                          reviewer_id="reviewer", source_versions={"r1": "1", "r2": "1", "r3": "1"})
    assert memory.lookup("drill:a:restore") == memory.lookup("drill:b:restore") == ()


def test_learning_rejects_forged_complete_review_and_partial_recheck(tmp_path):
    from dataclasses import replace

    from agh.decision_coverage import remember_coverage
    from agh.decision_memory import DecisionMemory

    memory = DecisionMemory(tmp_path / "forged.sqlite")
    original = audit_source_coverage(PROBLEM, verifier)
    kwargs = {"scope": "drill", "producer_id": "agent", "reviewer_id": "reviewer",
              "source_versions": {"r1": "1", "r2": "1"}}
    for forged in (replace(original, evidence=original.evidence[:1]), replace(original, decision="b")):
        with pytest.raises(ValueError, match="coverage changed"):
            remember_coverage(PROBLEM, forged, memory, verifier, **kwargs)
    with pytest.raises(ValueError, match="coverage changed"):
        remember_coverage(PROBLEM, original, memory, verifier, max_probes=7, **kwargs)
    assert memory.lookup("drill:a:restore") == memory.lookup("drill:b:restore") == ()


def test_learning_revalidates_negative_relations_before_any_write(tmp_path):
    from agh.decision_coverage import remember_coverage
    from agh.decision_memory import DecisionMemory

    memory = DecisionMemory(tmp_path / "negative.sqlite")
    original = audit_source_coverage(PROBLEM, verifier)
    calls = []

    def no_longer_complete(o, c, stance, ref, quote):
        calls.append((o, c, stance, ref))
        # Every previously accepted assertion still passes its recheck.
        # A previously negative relation, however, has become unknown.
        if (o, c, stance, ref) == ("a", "restore", "refute", "r1"):
            return None
        return verifier(o, c, stance, ref, quote)

    with pytest.raises(ValueError, match="coverage changed"):
        remember_coverage(PROBLEM, original, memory, no_longer_complete, scope="drill",
                          producer_id="agent", reviewer_id="reviewer", source_versions={"r1": "1", "r2": "1"})
    assert len(calls) == original.required_probes
    assert memory.lookup("drill:a:restore") == memory.lookup("drill:b:restore") == ()


@pytest.mark.parametrize("failed_verdict",[False,None])
def test_late_positive_recheck_cannot_partially_learn(tmp_path,failed_verdict):
    from agh.decision_coverage import remember_coverage
    from agh.decision_memory import DecisionMemory

    original = audit_source_coverage(PROBLEM, verifier)
    memory = DecisionMemory(tmp_path / "late-recheck.sqlite")
    checkpoint = memory.checkpoint()
    calls = 0

    def drift(*args):
        nonlocal calls
        calls += 1
        # The complete independent rescan and first positive recheck pass;
        # the final positive relation becomes unknown or no longer true.
        return failed_verdict if calls == original.required_probes+2 else verifier(*args)

    with pytest.raises(ValueError, match="batch relation recheck"):
        remember_coverage(PROBLEM, original, memory, drift, scope="drill",
                          producer_id="agent", reviewer_id="checker",
                          source_versions={"r1":"1","r2":"1"})
    assert calls == original.required_probes+2
    assert memory.checkpoint(checkpoint) == checkpoint
    assert memory.lookup("drill:a:restore") == memory.lookup("drill:b:restore") == ()


def test_native_sqlite_second_insert_failure_rolls_back_coverage(tmp_path):
    import sqlite3

    from agh.decision_coverage import remember_coverage
    from agh.decision_memory import DecisionMemory

    memory = DecisionMemory(tmp_path / "atomic-coverage.sqlite")
    original = audit_source_coverage(PROBLEM, verifier)
    checkpoint = memory.checkpoint()
    with sqlite3.connect(memory.path) as db:
        db.execute("""
            CREATE TRIGGER fail_second BEFORE INSERT ON dm_receipts
            WHEN (SELECT count(*) FROM dm_receipts)>=1
            BEGIN SELECT RAISE(ABORT,'injected second-insert failure'); END
        """)
    with pytest.raises(sqlite3.IntegrityError, match="second-insert"):
        remember_coverage(PROBLEM, original, memory, verifier, scope="drill",
                          producer_id="agent", reviewer_id="checker",
                          source_versions={"r1":"1","r2":"1"})
    reopened = DecisionMemory(memory.path)
    assert reopened.checkpoint(checkpoint) == checkpoint
    assert reopened.lookup("drill:a:restore") == reopened.lookup("drill:b:restore") == ()
    with sqlite3.connect(memory.path) as db:
        db.execute("DROP TRIGGER fail_second")
    receipts = remember_coverage(PROBLEM, original, reopened, verifier, scope="drill",
                                 producer_id="agent", reviewer_id="checker",
                                 source_versions={"r1":"1","r2":"1"})
    assert len(receipts)==2 and {r.status for r in receipts}=={"accepted"}
    assert reopened.checkpoint()[0]==2


@pytest.mark.parametrize("budget", range(10))
def test_all_probe_boundaries_preserve_conflict_and_unknown(budget):
    # The first two probes contradict each other. The last source is unreadable.
    calls = []

    def probe(option, criterion, stance, ref, source):
        calls.append((option, criterion, ref, stance))
        if len(calls) == 8:
            raise TimeoutError
        return len(calls) <= 2

    report = audit_source_coverage(PROBLEM, probe, max_probes=budget)
    assert calls == [
        (o, c, r, s) for o, _ in PROBLEM.options for c, _ in PROBLEM.criteria
        for r, _ in PROBLEM.sources for s in ("support", "refute")
    ][:budget]
    assert report.attempted_probes == min(budget, 8)
    assert report.conflicts == (("a:restore",) if budget >= 2 else ())
    assert report.unresolved == (("a:restore", "b:restore") if budget < 4 else ("b:restore",))
    assert not report.missing and not report.complete and report.decision is None


@pytest.mark.parametrize("value", [0, 1, None, "false"])
def test_non_boolean_coverage_verdict_never_confirms(value):
    def probe(o, c, v, s, q):
        return value if (o, v, s) == ("a", "refute", "r2") else verifier(o, c, v, s, q)

    review = audit_source_coverage(PROBLEM, probe, max_probes=10**30)
    assert review.attempted_probes == 8
    assert review.unresolved == ("a:restore",)
    assert not review.complete and review.decision is None
