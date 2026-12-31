"""Four-candidate, three-criterion calibration with actual SQLite operations.

This is a new bounded engineering regression, not a held-out model benchmark.
No external databases, model calls, user data or network are used.
"""

import hashlib
import json
import sqlite3
from contextlib import closing

import pytest

from agh.decision import DecisionProblem
from agh.decision_records import RecordBinding, RecordPredicate, TypedRecordVerifier
from agh.decision_tools import run_verified_tool_decision


def observe(foreign_keys: bool, explicit_transaction: bool) -> dict:
    """Measure rather than infer the selected runtime configuration's effects."""
    with closing(sqlite3.connect(":memory:", isolation_level=None)) as conn:
        conn.execute(f"PRAGMA foreign_keys={'ON' if foreign_keys else 'OFF'}")
        conn.executescript("CREATE TABLE parent(id INTEGER PRIMARY KEY);"
                           "CREATE TABLE child(id INTEGER REFERENCES parent(id));"
                           "INSERT INTO parent VALUES (1);")
        try:
            conn.execute("INSERT INTO child VALUES (99)")
        except sqlite3.IntegrityError:
            rejected = True
        else:
            rejected = False
        conn.execute("INSERT INTO child VALUES (1)")
        valid = conn.execute("SELECT count(*) FROM child WHERE id=1").fetchone()[0] == 1
        if explicit_transaction:
            conn.execute("BEGIN")
        conn.execute("INSERT INTO parent VALUES (2)")
        conn.rollback()
        restored = conn.execute("SELECT count(*) FROM parent WHERE id=2").fetchone()[0] == 0
        return {"rejects_orphans": rejected, "accepts_valid": valid, "rollback_restores": restored}


@pytest.mark.parametrize("route", ["single", "mother"])
@pytest.mark.parametrize("scenario", ["complete", "missing", "conflict", "budget"])
def test_four_actual_transaction_profiles(route, scenario):
    profiles = (("strict_tx", True, True), ("strict_auto", True, False),
                ("loose_tx", False, True), ("loose_auto", False, False))
    criteria = (("fk", "reject orphan references"), ("valid", "accept valid references"),
                ("rollback", "restore transaction changes on rollback"))
    rules = {c: RecordPredicate((field,), "eq", True) for (c, _), field in zip(
        criteria, ("rejects_orphans", "accepts_valid", "rollback_restores"), strict=True)}
    measurements = [(name, observe(fk, tx)) for name, fk, tx in profiles]
    # Independent expected behavior, declared without using the decision output.
    assert measurements == [
        ("strict_tx", {"rejects_orphans": True, "accepts_valid": True, "rollback_restores": True}),
        ("strict_auto", {"rejects_orphans": True, "accepts_valid": True, "rollback_restores": False}),
        ("loose_tx", {"rejects_orphans": False, "accepts_valid": True, "rollback_restores": True}),
        ("loose_auto", {"rejects_orphans": False, "accepts_valid": True, "rollback_restores": False}),
    ]
    if scenario == "missing":
        # Controlled removal of a measured field, not a failed SQL operation.
        measurements[0][1].pop("rollback_restores")
    elif scenario == "conflict":
        # Inject a different actual runtime measurement into the same declared
        # option as a second observation; do not pretend identical runs disagree.
        measurements.append(("strict_tx", observe(True, False)))
    sources, bindings = [], {}
    for i, (name, observation) in enumerate(measurements):
        ref = f"measurement-{i}"
        text = json.dumps(observation, sort_keys=True)
        sources.append((ref, text))
        bindings[ref] = RecordBinding(name, hashlib.sha256(text.encode()).hexdigest())
    task = DecisionProblem("Choose a safe transaction profile", tuple((n, n) for n, _, _ in profiles),
                           criteria, tuple(sources))
    verifier = TypedRecordVerifier(task, bindings, rules)
    expected = 2 * len(profiles) * len(criteria) * len(sources)
    result = run_verified_tool_decision(task, verifier, route=route,
                                        max_probes=expected - 1 if scenario == "budget" else expected)
    assert result.coverage_complete is (scenario != "budget")
    assert result.option_id == ("strict_tx" if scenario == "complete" else None)
    assert result.expected_probes == expected
    assert result.probe_calls <= expected
    assert result.missing_keys == (("strict_tx:rollback",) if scenario == "missing" else ())
    assert result.conflict_keys == (("strict_tx:rollback",) if scenario == "conflict" else ())
    assert (result.decision.known_tokens if route == "single" else result.decision.spent_tokens) == 0
