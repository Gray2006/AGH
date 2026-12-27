"""Regression tests for honest learning bookkeeping and evidence admission."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from agh.hive import Frame, GestaltReading, HiveConfig, RuleWorker
from agh.hive_evidence import EvidenceCandidate, EvidenceVerdict
from agh.hive_kb import CachedSource, FileEvidenceSource, FileSource, load_entries
from agh.hive_learn import DictSource, run_learning_chain

MATERIAL = "测试系统包含缓存写满机制尚未明确。线程回收条件需要进一步审查。"
NEW = "实验报告给出了设备的温度上限四十度。"
OTHER = "新版实验报告显示设备的温度上限五十度。"
CFG = HiveConfig(max_rounds=1)


def worker(*, fail: bool = False) -> RuleWorker:
    def read(material: str, frame: Frame) -> GestaltReading:
        if fail:
            raise RuntimeError("offline")
        gap = "线程回收条件" if NEW in material else "缓存写满机制"
        return GestaltReading("reader", frame.name, frame.principle, figure=("测试系统",), gaps=(gap,), closure=0.3)

    return RuleWorker("reader", read)


class Source:
    name = "legacy-reader"

    def __init__(self, *batches: tuple[str, ...]):
        self.batches = list(batches)
        self.calls: list[tuple[str, int]] = []

    def query(self, question: str, *, limit: int = 3) -> tuple[str, ...]:
        self.calls.append((question, limit))
        return self.batches.pop(0)[:limit] if self.batches else ()


class RichSource:
    name = "rich-reader"

    def __init__(self, *batches: tuple[EvidenceCandidate, ...]):
        self.batches = list(batches)
        self.calls: list[tuple[str, int]] = []

    def query_evidence(self, question: str, *, limit: int = 3) -> tuple[EvidenceCandidate, ...]:
        self.calls.append((question, limit))
        return self.batches.pop(0)[:limit] if self.batches else ()


def accept(candidate: EvidenceCandidate) -> EvidenceVerdict:
    return EvidenceVerdict("accept", "local fixture independently confirms the quoted claim", "fixture")


def rich(text: str = NEW, *, key: str = "temperature", reference: str = "fixture:measurements") -> EvidenceCandidate:
    return EvidenceCandidate(text, reference, text, key)


def test_already_present_retrieval_is_not_learning() -> None:
    src = Source(("缓存写满机制", " 缓存写满机制 ", ""))
    report = run_learning_chain(MATERIAL, [worker()], src, cfg=CFG)
    assert report.rounds[0].fetched == ("缓存写满机制", " 缓存写满机制 ", "")
    assert report.rounds[0].applied == ()
    assert report.rounds[0].stagnant
    assert report.learned == report.questions == report.verified == ()
    assert report.material == MATERIAL
    assert [e.status for e in report.evidence] == ["duplicate", "duplicate", "rejected"]
    assert report.final_is_current


def test_fresh_text_only_once_and_no_default_extra_read() -> None:
    report = run_learning_chain(MATERIAL, [worker()], Source((NEW, NEW)), cfg=CFG, max_learn_rounds=1)
    assert report.learned == (NEW,)
    assert report.verified == ()
    assert report.rounds[0].applied == (NEW,)
    assert [e.status for e in report.evidence] == ["unverified", "duplicate"]
    assert report.material == MATERIAL + "\n" + NEW
    assert report.final_material == MATERIAL
    assert not report.final_is_current
    assert report.pending == (NEW,)
    assert "pending-reread" in report.closed_reason
    assert report.read_passes == report.retrieval_calls == 1
    assert not report.extra_final_read


def test_final_refresh_reads_enriched_material_without_retrieval() -> None:
    source = Source((NEW,))
    report = run_learning_chain(MATERIAL, [worker()], source, cfg=CFG, max_learn_rounds=1, refresh_final=True)
    assert report.read_passes == 2
    assert report.retrieval_calls == len(source.calls) == 1
    assert report.extra_final_read and report.final_is_current
    assert report.final_material == report.material != MATERIAL
    assert report.pending == ()
    assert report.final is not None and "线程回收条件" in report.final.open_gaps
    assert "pending-reread" not in report.closed_reason


def test_all_failed_read_does_not_query_or_mark_current() -> None:
    source = Source((NEW,))
    report = run_learning_chain(MATERIAL, [worker(fail=True)], source, cfg=CFG)
    assert report.closed_reason.startswith("read-failed")
    assert report.final is None and not report.final_is_current
    assert report.read_passes == 1 and report.retrieval_calls == len(source.calls) == 0


def test_strict_source_needs_explicit_verifier() -> None:
    report = run_learning_chain(MATERIAL, [worker()], RichSource((rich(),)), cfg=CFG)
    assert report.rounds[0].fetched == (NEW,)
    assert report.learned == report.verified == ()
    assert report.evidence[0].status == "unresolved"
    assert "verifier" in report.evidence[0].reason


def test_accepted_claim_records_provenance_and_verdict() -> None:
    candidate = rich()
    report = run_learning_chain(MATERIAL, [worker()], RichSource((candidate,)), cfg=CFG, verifier=accept)
    evidence, *_ = report.evidence
    assert report.verified == report.learned == (NEW,)
    assert evidence.candidate.source_ref == "fixture:measurements"
    assert evidence.candidate.digest == candidate.digest
    assert evidence.verdict == accept(candidate)
    assert evidence.source == "rich-reader" and evidence.query
    assert evidence.round_index == 0 and evidence.applied
    assert len(evidence.evidence_id) == 64


@pytest.mark.parametrize(
    "candidate",
    [
        EvidenceCandidate(NEW, "", NEW),
        EvidenceCandidate(NEW, "fixture:measurements", ""),
    ],
)
def test_incomplete_metadata_never_calls_verifier(candidate: EvidenceCandidate) -> None:
    def must_not_run(_: EvidenceCandidate) -> EvidenceVerdict:
        pytest.fail("must not call verifier without reference and support")

    report = run_learning_chain(MATERIAL, [worker()], RichSource((candidate,)), cfg=CFG, verifier=must_not_run)
    assert report.evidence[0].status == "unresolved"
    assert report.verified == ()


def test_explicit_verifier_does_not_upgrade_raw_legacy_strings() -> None:
    report = run_learning_chain(MATERIAL, [worker()], Source((NEW,)), cfg=CFG, verifier=accept)
    assert report.evidence[0].status == "unresolved"
    assert report.learned == ()


@pytest.mark.parametrize("status", ["reject", "unresolved"])
def test_verifier_rejection_uncertainty_does_not_change_context(status: str) -> None:
    report = run_learning_chain(
        MATERIAL,
        [worker()],
        RichSource((rich(),)),
        cfg=CFG,
        verifier=lambda _: EvidenceVerdict(status, "fixture does not establish the claim"),
    )
    assert report.evidence[0].status in ("rejected", "unresolved")
    assert report.material == MATERIAL
    assert report.learned == report.verified == ()


def test_verifier_exception_is_unresolved_not_accepted() -> None:
    def bad(_: EvidenceCandidate) -> EvidenceVerdict:
        raise RuntimeError("private provider error")

    report = run_learning_chain(MATERIAL, [worker()], RichSource((rich(),)), cfg=CFG, verifier=bad)
    assert report.evidence[0].status == "unresolved"
    assert report.evidence[0].reason == "verification failed: RuntimeError"
    assert report.learned == ()


def test_competing_accepted_claims_in_one_batch_are_quarantined() -> None:
    report = run_learning_chain(
        MATERIAL,
        [worker()],
        RichSource((rich(), rich(OTHER))),
        cfg=CFG,
        verifier=accept,
        max_learn_rounds=1,
    )
    assert [e.status for e in report.evidence] == ["conflict", "conflict"]
    assert report.learned == report.verified == ()
    assert report.material == MATERIAL


def test_later_conflicting_claim_retracts_previously_applied_text() -> None:
    report = run_learning_chain(
        MATERIAL,
        [worker()],
        RichSource((rich(),), (rich(OTHER),)),
        cfg=CFG,
        verifier=accept,
        max_learn_rounds=2,
    )
    assert len(report.rounds) == 2
    assert report.rounds[0].evidence[0].status == "accepted"  # history preserved
    assert report.rounds[1].evidence[0].status == "conflict"
    assert report.corrections[0].evidence_id == report.rounds[0].evidence[0].evidence_id
    assert report.corrections[0].round_index == 1
    assert report.learned == report.verified == ()
    assert report.material == MATERIAL
    assert report.final_material == MATERIAL + "\n" + NEW
    assert not report.final_is_current


def test_explicit_feedback_invalidates_active_context_not_history() -> None:
    report = run_learning_chain(
        MATERIAL,
        [worker()],
        RichSource((rich(),)),
        cfg=CFG,
        verifier=accept,
        max_learn_rounds=1,
        refresh_final=True,
    )
    ident = report.active_evidence[0].evidence_id
    report.retract(ident, "measurement was subsequently corrected")
    assert report.material == MATERIAL and not report.final_is_current
    assert report.verified == report.learned == ()
    assert report.evidence[0].status == "accepted"
    assert report.corrections[0].reason == "measurement was subsequently corrected"
    assert report.read_passes == 2 and report.retrieval_calls == 1
    with pytest.raises(ValueError):
        report.retract(ident, "repeat")


@pytest.mark.parametrize("kwargs", [{"max_added_chars": 0}, {"max_item_chars": 2}])
def test_evidence_material_budget_records_non_admission(kwargs: dict) -> None:
    report = run_learning_chain(MATERIAL, [worker()], RichSource((rich(),)), cfg=CFG, verifier=accept, **kwargs)
    assert report.evidence[0].status == "budget" and not report.evidence[0].applied
    assert report.material == MATERIAL


def test_zero_limit_never_queries_and_negative_limits_rejected() -> None:
    source = Source((NEW,))
    report = run_learning_chain(MATERIAL, [worker()], source, cfg=CFG, retrieval_limit=0)
    assert report.retrieval_calls == len(source.calls) == 0
    assert report.rounds[0].stagnant
    with pytest.raises(ValueError):
        run_learning_chain(MATERIAL, [worker()], source, cfg=CFG, retrieval_limit=-1)
    assert DictSource([NEW]).query("实验报告", limit=0) == ()


def test_file_evidence_source_preserves_given_reference(tmp_path: Path) -> None:
    path = tmp_path / "kb.jsonl"
    path.write_text(
        json.dumps({"q": "缓存写满机制", "a": "缓存写满机制：" + NEW, "src": "fixture:records"}, ensure_ascii=False)
        + "\n",
        encoding="utf-8",
    )
    rich_src = FileEvidenceSource(path)
    candidate = rich_src.query_evidence("缓存写满机制", limit=1)[0]
    assert candidate.source_ref == "fixture:records" and candidate.text == candidate.evidence_text
    assert FileSource(path).query("缓存写满机制", limit=1) == (candidate.text,)
    report = run_learning_chain(MATERIAL, [worker()], rich_src, cfg=CFG, max_learn_rounds=1)
    assert report.evidence[0].status == "unresolved" and report.learned == ()


class CountingSource:
    name = "counted"

    def __init__(self):
        self.calls: list[int] = []

    def query(self, question: str, *, limit: int = 3) -> tuple[str, ...]:
        self.calls.append(limit)
        return ("first", "second", "third")[:limit]


def test_batch_cache_expands_limit_and_survives_restart(tmp_path: Path) -> None:
    path = tmp_path / "cache.jsonl"
    inner = CountingSource()
    cache = CachedSource(inner, path)
    assert cache.query("question", limit=1) == ("first",)
    assert cache.query("question", limit=3) == ("first", "second", "third")
    assert inner.calls == [1, 3]
    assert cache.query("question", limit=2) == ("first", "second")
    assert cache.hits == 1
    reloaded = CachedSource(inner, path)
    assert reloaded.query("question", limit=3) == ("first", "second", "third")
    assert reloaded.hits == 1 and inner.calls == [1, 3]
    assert {entry.answer for entry in load_entries(path)} == {"first", "second", "third"}


def test_zero_limit_does_not_cache_miss(tmp_path: Path) -> None:
    path = tmp_path / "cache.jsonl"
    inner = CountingSource()
    cache = CachedSource(inner, path)
    assert cache.query("question", limit=0) == ()
    assert not path.exists() and not inner.calls and cache.hits == 0
    assert cache.query("question", limit=3) == ("first", "second", "third")
    assert inner.calls == [3]
    for bad in (-1, True, 1.1):
        with pytest.raises(ValueError):
            cache.query("question", limit=bad)


def test_empty_small_batch_does_not_starve_larger_query(tmp_path: Path) -> None:
    class Inner:
        name = "variable"

        def query(self, question: str, *, limit: int = 3) -> tuple[str, ...]:
            return () if limit == 1 else ("available",)

    path = tmp_path / "cache.jsonl"
    assert CachedSource(Inner(), path).query("question", limit=1) == ()
    assert CachedSource(Inner(), path).query("question", limit=3) == ("available",)


def test_legacy_miss_has_unknown_limit_and_is_refetched(tmp_path: Path) -> None:
    path = tmp_path / "cache.jsonl"
    path.write_text('{"q":"question","a":"","src":"__miss__"}\n')
    inner = CountingSource()
    assert CachedSource(inner, path).query("question", limit=3) == ("first", "second", "third")
    assert inner.calls == [3]


def test_cache_optional_ttl_and_explicit_refresh(tmp_path: Path) -> None:
    now = [100.0]
    inner = CountingSource()
    path = tmp_path / "cache.jsonl"
    cache = CachedSource(inner, path, ttl_seconds=10.0, clock=lambda: now[0])
    assert cache.query("question", limit=2)
    now[0] = 105.0
    assert cache.query("question", limit=2)
    assert inner.calls == [2]
    now[0] = 110.0
    reloaded = CachedSource(inner, path, ttl_seconds=10.0, clock=lambda: now[0])
    assert reloaded.query("question", limit=2)
    assert inner.calls == [2, 2]
    assert reloaded.query("question", limit=2, refresh=True)
    assert inner.calls == [2, 2, 2]


def test_cache_owner_prevents_accidental_cross_source_reuse(tmp_path: Path) -> None:
    path = tmp_path / "cache.jsonl"
    inner = CountingSource()
    CachedSource(inner, path, name="first-source").query("question")
    assert CachedSource(inner, path, name="second-source").query("question")
    assert inner.calls == [3, 3]


def test_optional_evidence_audit_hashes_only_and_feedback(tmp_path: Path) -> None:
    from agh.eventlog import EventLog

    log = EventLog(tmp_path / "evidence-log.jsonl", clock=lambda: 123)
    report = run_learning_chain(
        MATERIAL,
        [worker()],
        RichSource((rich(),)),
        cfg=CFG,
        verifier=accept,
        max_learn_rounds=1,
        log=log,
    )
    assert report.attempted_reads == report.successful_reads == 5
    assert report.failed_reads == 0
    assert [entry.type for entry in log.entries] == [
        "learning.started",
        "learning.read",
        "learning.retrieval",
        "learning.evidence",
        "learning.closed",
    ]
    evidence = report.evidence[0]
    assert log.entries[3].payload["evidence_id"] == evidence.evidence_id
    assert log.entries[3].payload["status"] == "accepted"
    assert log.entries[4].payload["final_is_current"] is False
    report.retract(evidence.evidence_id, "private correction note", log=log)
    log.verify()
    reopened = EventLog(tmp_path / "evidence-log.jsonl")
    reopened.verify()
    assert reopened.entries[-1].type == "learning.correction"
    assert reopened.entries[-1].payload["evidence_id"] == evidence.evidence_id
    wire = (tmp_path / "evidence-log.jsonl").read_text(encoding="utf-8")
    for private in (MATERIAL, NEW, "缓存写满机制", "fixture:measurements", "rich-reader", "private correction note"):
        assert private not in wire


def test_conflict_correction_is_logged_without_raw_claims() -> None:
    from agh.eventlog import EventLog

    log = EventLog()
    report = run_learning_chain(
        MATERIAL,
        [worker()],
        RichSource((rich(),), (rich(OTHER),)),
        cfg=CFG,
        verifier=accept,
        max_learn_rounds=2,
        log=log,
    )
    log.verify()
    corrections = [entry.payload for entry in log.entries if entry.type == "learning.correction"]
    assert len(corrections) == 1
    assert corrections[0]["evidence_id"] == report.corrections[0].evidence_id
    assert corrections[0]["round"] == 1
    assert log.entries[-1].payload["verified_count"] == 0


def test_failed_final_refresh_is_explicitly_pending() -> None:
    def read(material: str, frame: Frame) -> GestaltReading:
        if NEW in material:
            raise RuntimeError("failed reread")
        return worker().read(material, frame)

    report = run_learning_chain(
        MATERIAL, [RuleWorker("reader", read)], Source((NEW,)), cfg=CFG, max_learn_rounds=1, refresh_final=True
    )
    assert report.read_passes == 2
    assert report.retrieval_calls == 1
    assert report.pending == (NEW,)
    assert report.final_material == MATERIAL and not report.final_is_current
    assert "final-refresh-failed" in report.closed_reason
    assert "pending-reread" in report.closed_reason
    assert report.attempted_reads == report.successful_reads + report.failed_reads
    assert report.failed_reads > 0


def test_retrieval_error_not_misreported_as_empty_knowledge() -> None:
    class Inner:
        name = "bad"

        def query(self, question: str, *, limit: int = 3) -> tuple[str, ...]:
            raise RuntimeError("private upstream error")

    report = run_learning_chain(MATERIAL, [worker()], Inner(), cfg=CFG)
    assert report.closed_reason == "retrieval-error: RuntimeError"
    assert report.rounds[0].retrieval_error == "RuntimeError"
    assert report.learned == ()


def test_refreshed_cache_file_exposes_latest_snapshot_not_old_text(tmp_path: Path) -> None:
    class Inner:
        name = "changing"
        answer = "old answer"

        def query(self, question: str, *, limit: int = 3) -> tuple[str, ...]:
            return (self.answer,)

    path = tmp_path / "cache.jsonl"
    inner = Inner()
    cache = CachedSource(inner, path)
    assert cache.query("question") == ("old answer",)
    inner.answer = "new answer"
    assert cache.query("question", refresh=True) == ("new answer",)
    assert [e.answer for e in load_entries(path)] == ["new answer"]
    assert "old answer" in path.read_text(encoding="utf-8")  # retained audit history


def test_malformed_batch_and_partial_cache_line_are_not_knowledge(tmp_path: Path) -> None:
    path = tmp_path / "cache.jsonl"
    path.write_text('{"cache_version":2,"answers":["untrusted malformed"]}\n{"cache_version": 2,\n')
    assert load_entries(path) == []
    inner = CountingSource()
    assert CachedSource(inner, path).query("question", limit=2) == ("first", "second")
    assert inner.calls == [2]
