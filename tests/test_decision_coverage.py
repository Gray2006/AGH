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
