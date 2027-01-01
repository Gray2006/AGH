"""Evaluator contract and independent local probes of documented benchmark facts."""

from __future__ import annotations

import copy
import json
import shutil
import sqlite3
import subprocess
import sys
import tempfile
from collections import Counter, defaultdict, deque
from pathlib import Path

import pytest
from scripts.evaluate_decision6 import (
    BASELINES,
    CANDIDATES,
    claim_keys,
    closure,
    evaluate_records,
    frozen_cases,
    load_cases,
    pairwise,
    public_case,
    read_jsonl,
    relation_matrix,
    score_record,
    summarize,
    validate_case,
    verify_claims,
    verify_relation,
)


@pytest.fixture(scope="module")
def holdout():
    return frozen_cases("holdout")


@pytest.fixture(scope="module")
def calibration():
    return frozen_cases("calibration")


def _by_id(holdout, n):
    return holdout[n - 1]


def _assert_gold_label(case, label):
    expected = next(o["option_id"] for o in case["options"] if o["label"] == label)
    assert case["gold"]["option_id"] == expected


def _all_claims(case):
    return [
        {**relation, "source_ref": source["source_ref"]}
        for source in case["sources"]
        for relation in source["relations"]
    ]


def _fixture_record(case, *, arm="greedy", tokens=200, gold=True):
    """Deliberately synthetic harness record; not model evidence or result."""
    answer = case["gold"] if gold else {
        "status": "abstain", "option_id": None, "missing": sorted(claim_keys(case)), "conflicts": []
    }
    claims = _all_claims(case) if gold else []
    return {
        **answer, "case_id": case["case_id"], "model_id": "test-harness", "arm": arm, "claims": claims,
        "input_tokens": tokens - 20, "output_tokens": 20, "attempts": 1, "failures": 0,
        "budget_tokens": 1000, "max_calls": 4,
    }


def test_frozen_source_topic_split(holdout, calibration):
    assert len(holdout) == 100 and len(calibration) == 16
    assert Counter(c["domain"] for c in holdout) == {
        "python": 25, "sqlite": 25, "git": 25, "http": 25
    }
    def family(c):
        return (c["domain"], c["family"])
    assert len({family(c) for c in holdout}) == 20
    assert {family(c) for c in holdout}.isdisjoint({family(c) for c in calibration})
    def source_clause(c):
        return {(p["url"], p["anchor"]) for p in c["provenance"]}
    assert set.union(*(source_clause(c) for c in holdout)).isdisjoint(
        set.union(*(source_clause(c) for c in calibration))
    )
    assert {c["question"] for c in holdout}.isdisjoint({c["question"] for c in calibration})
    assert {s["text"] for c in holdout for s in c["sources"]}.isdisjoint(
        {s["text"] for c in calibration for s in c["sources"]}
    )
    assert Counter(c["gold"]["status"] for c in holdout) == {"decided": 60, "abstain": 40}
    assert sum(bool(c["gold"]["missing"]) for c in holdout) == 20
    assert sum(bool(c["gold"]["conflicts"]) for c in holdout) == 20
    assert Counter(c["gold"]["option_id"] for c in holdout) == {"a": 29, "b": 31, None: 40}


def test_public_projection_and_verifier_no_gold_leak(holdout):
    case = holdout[0]
    prompt = public_case(case)
    encoded = json.dumps(prompt)
    assert "gold" not in prompt and "provenance" not in prompt and "relations" not in encoded
    assert all(set(source) == {"source_ref", "text"} for source in prompt["sources"])
    assert prompt["question"] == case["question"]
    prompt["options"][0]["requirements"][0]["text"] = "altered"
    assert case["options"][0]["requirements"][0]["text"] == "support"
    claim = _all_claims(case)[0]
    args = [claim[k] for k in ("option_id", "criterion_id", "stance", "source_ref", "quote")]
    assert verify_relation(case, *args)
    for field, wrong in enumerate(("z", "z", "unknown", "missing", "faked quote")):
        modified = args.copy()
        modified[field] = wrong
        assert not verify_relation(case, *modified)
    assert not verify_relation(case, *args[:4], args[4][:5])
    assert not verify_relation(case, *args[:2], [], *args[3:])
    matrix, accepted, rejected = verify_claims(case, [claim, {}, ["bad"]])
    assert accepted == 1 and rejected == 2
    assert matrix[f"{claim['option_id']}:{claim['criterion_id']}"] == {claim["stance"]}


def test_all_annotated_claims_replay_gold(holdout, calibration):
    for case in holdout + calibration:
        matrix, accepted, rejected = verify_claims(case, _all_claims(case))
        assert accepted == len(_all_claims(case)) and not rejected
        assert matrix == relation_matrix(case)
        assert closure(matrix) == case["gold"]


def test_validate_and_frozen_hash_tampering(holdout, tmp_path):
    case = copy.deepcopy(holdout[0])
    case["gold"]["option_id"] = None
    with pytest.raises(ValueError, match="gold"):
        validate_case(case)
    case = copy.deepcopy(holdout[0])
    case["sources"][0]["relations"][0]["quote"] = "unquoted"
    with pytest.raises(ValueError, match="annotation"):
        validate_case(case)
    file = tmp_path / "dataset.jsonl"
    file.write_text(json.dumps(holdout[0]) + "\n", encoding="utf-8")
    assert load_cases(file) == [holdout[0]]
    with pytest.raises(ValueError, match="hash"):
        load_cases(file, expected_sha256="0" * 64)
    file.write_text('{"a":1,"a":2}\n', encoding="utf-8")
    with pytest.raises(ValueError, match="duplicate"):
        read_jsonl(file)
    file.write_text('{"a":NaN}\n', encoding="utf-8")
    with pytest.raises(ValueError, match="non-finite"):
        read_jsonl(file)


def test_score_evidence_and_usage(holdout):
    case = holdout[0]
    record = _fixture_record(case)
    good = score_record(case, record)
    assert good["correct"] == good["decision_supported"] == 1
    assert good["actual_tokens"] == 200
    assert good["within_budget"]
    assert good["rejected_claims"] == 0 and good["gold_relations"] == good["unique_verified_relations"]
    record["claims"] = []
    unsupported = score_record(case, record)
    assert unsupported["correct"] == 1
    assert unsupported["decision_supported"] == 0
    assert not unsupported["missing_report_supported"]
    record["output_tokens"] = None
    assert score_record(case, record)["actual_tokens"] is None
    assert not score_record(case, record)["within_budget"]
    record["output_tokens"] = 999
    assert not score_record(case, record)["within_budget"]


@pytest.mark.parametrize("field,value", [("input_tokens", True), ("attempts", -1), ("failures", 2),
                                          ("option_id", "fake"), ("missing", ["unknown"]), ("budget_tokens", 0)])
def test_invalid_results_rejected(holdout, field, value):
    r = _fixture_record(holdout[0])
    r[field] = value
    with pytest.raises(ValueError):
        score_record(holdout[0], r)


def test_call_ledger_bound_and_aggregate(holdout):
    r = _fixture_record(holdout[0])
    r["calls"] = [{"input_tokens": 180, "output_tokens": 20}]
    assert score_record(holdout[0], r)["within_budget"]
    r["calls"][0]["input_tokens"] = 100
    with pytest.raises(ValueError, match="aggregate"):
        score_record(holdout[0], r)
    r["input_tokens"] = r["calls"][0]["input_tokens"] = None
    assert score_record(holdout[0], r)["actual_tokens"] is None
    r["calls"] = []
    with pytest.raises(ValueError, match="every attempted"):
        score_record(holdout[0], r)


def test_abstention_requires_specific_gap_detection(holdout):
    missing = next(c for c in holdout if c["gold"]["missing"])
    conflict = next(c for c in holdout if c["gold"]["conflicts"])
    records = [_fixture_record(c, gold=False) for c in (missing, conflict)]
    summary = summarize([score_record(c, r) for c, r in zip((missing, conflict), records, strict=True)])
    assert summary["accuracy"] == 1
    assert summary["missing_detection_exact"] == 0
    assert summary["conflict_detection_exact"] == 0
    assert summary["false_closure"] == 0
    r = _fixture_record(missing, gold=True)
    r.update(status="failed", option_id=None)
    failed = score_record(missing, r)
    assert failed["correct"] == failed["missing_exact"] == 0
    r = _fixture_record(conflict, gold=True)
    r.update(status="decided", option_id=conflict["options"][0]["option_id"])
    assert score_record(conflict, r)["false_closure"] == 1


def test_pairing_and_gate(holdout):
    # Synthetic perfect records fixture tests scoring arithmetic, never model performance.
    records = [
        _fixture_record(case, arm=arm, tokens=100 if arm in CANDIDATES else 200)
        for case in holdout
        for arm in BASELINES + CANDIDATES
    ]
    summary = evaluate_records(holdout, records, resamples=100)
    m = summary["models"]["test-harness"]
    assert m["arms"]["route_a"]["accuracy"] == 1
    assert m["pairwise"]["route_a"]["fixed"]["accuracy_difference_ci"] == [0, 0]
    assert m["pairwise"]["route_a"]["fixed"]["token_savings_fraction"] == 0.5
    assert m["gates"]["route_a"]["empirical_pass"]
    assert not summary["major_release_gate_complete"]
    with pytest.raises(ValueError, match="duplicate"):
        evaluate_records(holdout, [*records, records[0]], resamples=100)
    summary = evaluate_records(holdout, records[:5], resamples=100)
    assert not summary["models"]["test-harness"]["gates"]["route_a"]["empirical_pass"]
    r = copy.deepcopy(records[0])
    r["budget_tokens"] = 100
    scored = score_record(holdout[0], r)
    other = score_record(holdout[0], records[1])
    assert not pairwise([scored], [other], resamples=100)["shared_per_case_ceilings"]
    with pytest.raises(ValueError, match="identical"):
        pairwise([scored], [], resamples=100)


# Independent local executable probes. These don't call the benchmark verifier,
# use its source relation rows as inputs, or run fake-model inference.
# They cross-check the manually annotated decisions against actual Python,
# SQLite and local Git behavior in sandboxed temp directories.


def test_python_subprocess_fact(holdout):
    command = [sys.executable, "-c", "print('output'); raise SystemExit(7)"]
    with pytest.raises(subprocess.CalledProcessError) as captured:
        subprocess.run(command, check=True, capture_output=True, text=True)
    assert captured.value.returncode == 7
    assert captured.value.stdout.strip() == "output"
    result = subprocess.run(command, check=False, capture_output=True, text=True)
    assert result.returncode == 7
    _assert_gold_label(_by_id(holdout, 1), "run(check=True,capture_output=True,text=True)")


def test_python_json_fact(holdout):
    with pytest.raises(ValueError):
        json.dumps({"b": 2, "a": float("nan")}, sort_keys=True, allow_nan=False)
    assert json.dumps({"b": 2, "a": 1}, sort_keys=True, allow_nan=False).startswith('{"a": 1')
    assert "NaN" in json.dumps({"a": float("nan")}, allow_nan=True)
    _assert_gold_label(_by_id(holdout, 6), "dumps(sort_keys=True,allow_nan=False)")


def test_python_path_fact(holdout, tmp_path):
    target = tmp_path / "parent" / "child"
    with pytest.raises(FileNotFoundError):
        target.mkdir(parents=False, exist_ok=True)
    target.mkdir(parents=True, exist_ok=True)
    target.mkdir(parents=True, exist_ok=True)
    f = tmp_path / "file"
    f.write_text("text", encoding="utf-8")
    with pytest.raises(FileExistsError):
        f.mkdir(parents=True, exist_ok=True)
    _assert_gold_label(_by_id(holdout, 11), "mkdir(parents=True,exist_ok=True)")


def test_python_temporary_directory_fact(holdout, tmp_path):
    with tempfile.TemporaryDirectory(dir=tmp_path) as folder:
        path = Path(folder)
        (path / "item").write_text("x", encoding="utf-8")
        assert path.exists()
    assert not path.exists()
    other = Path(tempfile.mkdtemp(dir=tmp_path))
    assert other.exists()
    _assert_gold_label(_by_id(holdout, 16), "with TemporaryDirectory()")


def test_python_count_and_queue_facts(holdout):
    q = deque(maxlen=2)
    q.extend([1, 2, 3])
    assert list(q) == [2, 3]
    _assert_gold_label(_by_id(holdout, 21), "deque(maxlen=50)")
    counter = Counter()
    default = defaultdict(int)
    assert counter["x"] == default["x"] == 0
    assert "x" not in counter and "x" in default
    _assert_gold_label(_by_id(holdout, 22), "Counter")


def test_sqlite_foreign_keys_fact(holdout):
    con = sqlite3.connect(":memory:")
    try:
        con.execute("PRAGMA foreign_keys=ON")
        con.executescript("CREATE TABLE parent(id PRIMARY KEY); "
                          "CREATE TABLE child(parent_id REFERENCES parent(id));")
        with pytest.raises(sqlite3.IntegrityError):
            con.execute("INSERT INTO child VALUES(99)")
        con.rollback()
        con.execute("PRAGMA foreign_keys=OFF")
        con.execute("INSERT INTO child VALUES(99)")
        assert con.execute("SELECT count(*) FROM child").fetchone() == (1,)
    finally:
        con.close()
    _assert_gold_label(_by_id(holdout, 26), "connection with foreign_keys=ON")


def test_sqlite_savepoint_fact(holdout):
    con = sqlite3.connect(":memory:")
    try:
        con.execute("BEGIN")
        with pytest.raises(sqlite3.OperationalError):
            con.execute("BEGIN")
        con.execute("SAVEPOINT unit")
        con.execute("RELEASE unit")
        con.rollback()
    finally:
        con.close()
    _assert_gold_label(_by_id(holdout, 32), "SAVEPOINT unit")


def test_sqlite_aggregate_fact(holdout):
    con = sqlite3.connect(":memory:")
    try:
        con.executescript("CREATE TABLE t(value); INSERT INTO t VALUES(1),(NULL),(1);")
        counts = con.execute("SELECT count(value), count(*), count(DISTINCT value) FROM t").fetchone()
        assert counts == (2, 3, 1)
        assert con.execute("SELECT sum(value), total(value) FROM t WHERE 0").fetchone() == (None, 0.0)
    finally:
        con.close()
    _assert_gold_label(_by_id(holdout, 36), "count(*)")
    _assert_gold_label(_by_id(holdout, 37), "total(value)")


def test_sqlite_constraint_fact(holdout):
    con = sqlite3.connect(":memory:")
    try:
        con.executescript("CREATE TABLE a(miles CHECK(miles>=0)); "
                          "CREATE TABLE b(miles NOT NULL CHECK(miles>=0));")
        con.execute("INSERT INTO a VALUES(NULL)")
        with pytest.raises(sqlite3.IntegrityError):
            con.execute("INSERT INTO b VALUES(NULL)")
        for table in ("a", "b"):
            with pytest.raises(sqlite3.IntegrityError):
                con.execute(f"INSERT INTO {table} VALUES(-1)")
    finally:
        con.close()
    _assert_gold_label(_by_id(holdout, 41), "NOT NULL CHECK(miles>=0)")


def test_sqlite_index_fact(holdout):
    con = sqlite3.connect(":memory:")
    try:
        con.execute("CREATE TABLE t(name)")
        con.execute("CREATE INDEX a ON t(lower(name))")
        with pytest.raises(sqlite3.OperationalError):
            con.execute("CREATE INDEX b ON t(random())")
    finally:
        con.close()
    _assert_gold_label(_by_id(holdout, 47), "lower(name)")


@pytest.fixture
def git_repo(tmp_path):
    if not shutil.which("git"):
        pytest.skip("Git executable not installed")
    repo = tmp_path / "repo"
    repo.mkdir()

    def git(*args, check=True):
        return subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True, check=check)

    git("init", "-q")
    git("config", "user.name", "Decision6 test")
    git("config", "user.email", "test@example.invalid")
    git("config", "commit.gpgsign", "false")
    git("config", "core.autocrlf", "false")
    target = repo / "f"
    target.write_text("old\n", encoding="utf-8")
    git("add", "f")
    git("commit", "-qm", "old")
    return git, target


def test_git_restore_fact(holdout, git_repo):
    git, target = git_repo
    target.write_text("new\n", encoding="utf-8")
    git("add", "f")
    head = git("rev-parse", "HEAD").stdout
    git("restore", "--staged", "f")
    assert git("diff", "--cached").stdout == ""
    assert git("rev-parse", "HEAD").stdout == head
    assert target.read_text(encoding="utf-8") == "new\n"
    _assert_gold_label(_by_id(holdout, 51), "git restore --staged f")


def test_git_soft_reset_fact(holdout, git_repo):
    git, target = git_repo
    old = git("rev-parse", "HEAD").stdout
    target.write_text("new\n", encoding="utf-8")
    git("add", "f")
    git("commit", "-qm", "new")
    git("reset", "--soft", "HEAD~1")
    assert git("rev-parse", "HEAD").stdout == old
    assert git("show", ":f").stdout == "new\n"
    assert target.read_text(encoding="utf-8") == "new\n"
    _assert_gold_label(_by_id(holdout, 56), "git reset --soft HEAD~1")


def test_git_revert_fact(holdout, git_repo):
    git, target = git_repo
    target.write_text("new\n", encoding="utf-8")
    git("add", "f")
    git("commit", "-qm", "new")
    bad = git("rev-parse", "HEAD").stdout.strip()
    assert git("revert", "--no-edit", bad).returncode == 0
    assert git("merge-base", "--is-ancestor", bad, "HEAD").returncode == 0
    assert git("rev-parse", "HEAD").stdout.strip() != bad
    assert target.read_text(encoding="utf-8") == "old\n"
    _assert_gold_label(_by_id(holdout, 61), "git revert badcommit")


def test_git_stash_fact(holdout, git_repo):
    git, target = git_repo
    target.write_text("edited\n", encoding="utf-8")
    git("stash", "push", "-m", "demo")
    saved = git("rev-parse", "refs/stash").stdout
    git("stash", "apply")
    assert git("rev-parse", "refs/stash").stdout == saved
    assert target.read_text(encoding="utf-8") == "edited\n"
    _assert_gold_label(_by_id(holdout, 66), "git stash apply")


def test_git_detach_fact(holdout, git_repo):
    git, _ = git_repo
    git("switch", "--detach", "HEAD")
    assert git("symbolic-ref", "-q", "HEAD", check=False).returncode != 0
    git("switch", "-c", "decision6-probe", "HEAD")
    assert git("symbolic-ref", "--short", "HEAD").stdout.strip() == "decision6-probe"
    _assert_gold_label(_by_id(holdout, 71), "git switch --detach old")
