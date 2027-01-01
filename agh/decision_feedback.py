"""Optional guarded decision -> independently rechecked evidence feedback.

A receipt binds a historical, externally anchored trace, not proof of source
truth or model identity. A host must own the external checkpoint, immutable
source snapshot and independent verifier; no model dispatch or strategy
promotion occurs here. All admitted feedback goes through the existing
atomic hash-only evidence-memory transaction.
"""
from __future__ import annotations

from collections.abc import Sequence
from dataclasses import asdict, dataclass

from .decision import DecisionProblem, RelationVerifier
from .decision_coverage import CoverageEvidence, CoverageReview, remember_coverage
from .decision_guarded import (
    GuardedDecisionReport,
    _accepted,
    _lower_sha,
    _receipt,
    _route_recheckable,
)
from .decision_memory import DecisionMemory, EvidenceReceipt
from .decision_mother import MotherReport
from .decision_mother import _hash as _mother_hash
from .decision_single import DEFAULT_PERSPECTIVES, Perspective, SingleDecisionConfig, SingleDecisionReport
from .eventlog import EventLog, LogTampered, state_digest

_MAX_ANCHOR_ENTRIES = 100_000
_MAX_PERSPECTIVES = 1024


@dataclass(frozen=True)
class GuardedFeedbackReceipt:
    """Returned provenance hashes/counts and live receipt statuses; no raw quotes."""

    report_digest: str
    anchor_head: str
    anchor_size: int
    verification_probes: int
    receipts: tuple[EvidenceReceipt, ...]


def _valid_checkpoint(head: str, size: int) -> bool:
    return _lower_sha(head) and type(size) is int and 1 <= size <= _MAX_ANCHOR_ENTRIES


def _closed_shape(problem: DecisionProblem, report: GuardedDecisionReport) -> bool:
    if (
        type(problem) is not DecisionProblem
        or type(report) is not GuardedDecisionReport
        or report.status != "decided"
        or type(report.option_id) is not str
        or report.final_intervention is not None
        or type(report.coverage) is not CoverageReview
    ):
        return False
    review = report.coverage
    keys = {f"{o}:{c}" for o, _ in problem.options for c, _ in problem.criteria}
    options, criteria, sources = set(dict(problem.options)), set(dict(problem.criteria)), set(dict(problem.sources))
    scan = len(keys) * len(sources) * 2
    if (
        review.complete is not True
        or type(review.missing) is not tuple
        or len(review.missing) > len(keys)
        or any(type(key) is not str or key not in keys for key in review.missing)
        or len(set(review.missing)) != len(review.missing)
        or type(review.conflicts) is not tuple or review.conflicts
        or type(review.unresolved) is not tuple or review.unresolved
        or not review.confirms(report.option_id)
        or type(review.attempted_probes) is not int or review.attempted_probes != scan
        or type(review.required_probes) is not int or review.required_probes != scan
        or type(review.evidence) is not tuple or not 1 <= len(review.evidence) <= scan
        or not _route_recheckable(problem, report.raw, report.option_id)
    ):
        return False
    for record in review.evidence:
        if (
            type(record) is not CoverageEvidence
            or type(record.option) is not str or record.option not in options
            or type(record.criterion) is not str or record.criterion not in criteria
            or type(record.stance) is not str or record.stance not in ("support", "refute")
            or type(record.source_ref) is not str or record.source_ref not in sources
        ):
            return False
    evidence = set(review.evidence)
    return len(evidence) == len(review.evidence) and _accepted(report.raw).issubset(evidence)


def _single_trace(
    problem: DecisionProblem,
    report: SingleDecisionReport,
    log: EventLog,
    perspectives: Sequence[Perspective],
) -> bool:
    # Exact contiguous opened/read/closed prefix immediately before the
    # guarded final receipt; a dedicated immutable run snapshot is required.
    n = len(report.attempts)
    if len(log.entries) < n + 3:
        return False
    opened, reads, closed = log.entries[-n - 3], log.entries[-n - 2:-2], log.entries[-2]
    if opened.type != "decision.single.opened" or closed.type != "decision.single.closed":
        return False
    if (
        not isinstance(perspectives, (tuple, list))
        or not 2 <= len(perspectives) <= _MAX_PERSPECTIVES
        or any(type(view) is not Perspective for view in perspectives)
    ):
        return False
    views = tuple(perspectives)
    if any(
        type(v.name) is not str or not v.name.strip()
        or type(v.instruction) is not str or not v.instruction.strip()
        for v in views
    ):
        return False
    if len({v.name for v in views}) != len(views) or len({
        " ".join(v.instruction.casefold().split()) for v in views
    }) != len(views):
        return False
    if type(opened.payload.get("config")) is not dict:
        return False
    cfg = SingleDecisionConfig(**opened.payload["config"])
    if opened.payload != {
        "task_sha256": state_digest(asdict(problem.single_task())),
        "perspectives_sha256": state_digest([asdict(v) for v in views]),
        "config": asdict(cfg),
    }:
        return False
    if (
        not cfg.min_views <= len(views)
        or n > min(cfg.max_views, len(views))
        or tuple(a.perspective for a in report.attempts) != tuple(v.name for v in views[:n])
        or sum(a.dispatched and a.issue is None for a in report.attempts) < cfg.min_views
    ):
        return False
    spent = 0
    for i, (attempt, entry) in enumerate(zip(report.attempts, reads, strict=True)):
        if (
            (cfg.max_tokens is not None and spent >= cfg.max_tokens)
            or len(attempt.summary) > cfg.max_summary_chars
            or len(attempt.reported_missing) > cfg.max_evidence_per_view
            or sum(map(len, (attempt.verified_digests, attempt.rejected_digests, attempt.unresolved_digests)))
            > cfg.max_evidence_per_view
        ):
            return False
        if attempt.dispatched:
            assert attempt.usage is not None  # shared raw structural gate checked this
            spent += attempt.usage.total_tokens
        if cfg.max_tokens is not None and spent > cfg.max_tokens:
            return False
        if entry.type != "decision.single.read" or entry.payload != {
            "index": i,
            "record_sha256": state_digest(asdict(attempt)),
            "dispatched": attempt.dispatched,
            "known_tokens": spent,
            "unknown_usage": 0,
        }:
            return False
    if any(
        len(field) > cfg.max_candidate_chars
        for verified in report.verified_evidence
        for field in (
            verified.candidate.claim_key,
            verified.candidate.text,
            verified.candidate.source_ref,
            verified.candidate.evidence_text,
        )
    ):
        return False
    return closed.payload == {
        "status": report.status,
        "record_sha256": state_digest(report.as_dict()),
        "attempts": n,
        "known_tokens": spent,
        "unknown_usage": 0,
        "budget_valid": True,
    }


def verify_anchored_guarded_trace(
    problem: DecisionProblem,
    report: GuardedDecisionReport,
    log: EventLog,
    *,
    expected_head: str,
    expected_size: int,
    perspectives: Sequence[Perspective] = DEFAULT_PERSPECTIVES,
) -> bool:
    """Verify decided route structure and an externally retained log checkpoint.

    Does not call a model or verifier. Does not independently attest provider
    usage or source semantics. Single trace includes the frozen configured
    limits and perspective digest; mother trace binds its existing replayable
    report. Require the file-backed snapshot to end at this exact final guard.
    """
    try:
        if (
            not isinstance(log, EventLog) or log.path is None
            or not _valid_checkpoint(expected_head, expected_size)
            or len(log.entries) != expected_size
            or not _closed_shape(problem, report)
        ):
            return False
        log.verify_against(expected_head, expected_size)
        if log.entries[-1].type != "decision.guarded.closed" or log.entries[-1].payload != _receipt(problem, report):
            return False
        if isinstance(report.raw, SingleDecisionReport):
            return _single_trace(problem, report.raw, log, perspectives)
        if type(report.raw) is not MotherReport or len(log.entries) < 2:
            return False
        raw = report.raw
        parent = log.entries[-2]
        return parent.type == "mother.decision" and parent.payload == {
            "task_digest": raw.task_digest,
            "report_digest": _mother_hash(raw.as_dict()),
            "decision_status": raw.decision.status,
            "stop_reason": raw.stop_reason,
            "calls": raw.calls,
            "spent_tokens": raw.spent_tokens,
        }
    except (LogTampered, OSError, ValueError, TypeError, AttributeError, KeyError, OverflowError):
        return False


def remember_guarded_feedback(
    problem: DecisionProblem,
    report: GuardedDecisionReport,
    log: EventLog,
    memory: DecisionMemory,
    coverage_verifier: RelationVerifier,
    *,
    expected_head: str,
    expected_size: int,
    max_total_probes: int,
    scope: str,
    source_versions: dict[str, str],
    producer_id: str,
    reviewer_id: str,
    perspectives: Sequence[Perspective] = DEFAULT_PERSPECTIVES,
) -> GuardedFeedbackReceipt:
    """Learn only a structurally closed anchored decision's current relations.

    The total bound counts the exhaustive source probes AND every accepted
    relation recheck. Refuse malformed/stale/conflicted/manual decisions
    before writing. The existing memory operation atomically rechecks and
    stores hash-only receipts. Same evidence is idempotent (not a new learning
    or strategy-promotion event). Host owns verifier independence, source
    versions and a stable dedicated log/source snapshot across callbacks.
    No provider call, replay score synthesis, or strategy activation.
    """
    if (
        type(max_total_probes) is not int or max_total_probes < 0
        or not callable(coverage_verifier) or type(memory) is not DecisionMemory
        or not isinstance(producer_id, str) or not producer_id.strip()
        or not isinstance(reviewer_id, str) or not reviewer_id.strip()
        or producer_id.strip() == reviewer_id.strip()
    ):
        raise ValueError("invalid independent feedback verifier, actor or total probe budget")
    if not verify_anchored_guarded_trace(
        problem, report, log, expected_head=expected_head, expected_size=expected_size, perspectives=perspectives
    ):
        raise ValueError("guarded decision or anchored route trace is not recheckable")
    review = report.coverage
    assert review is not None
    scan = len(problem.options) * len(problem.criteria) * len(problem.sources) * 2
    if (
        type(review.attempted_probes) is not int or review.attempted_probes != scan
        or type(review.required_probes) is not int or review.required_probes != scan
        or type(review.evidence) is not tuple or not 1 <= len(review.evidence) <= scan
    ):
        raise ValueError("invalid complete coverage probe accounting")
    needed = scan + len(review.evidence)
    if needed > max_total_probes:
        raise ValueError("total feedback probe budget is insufficient")
    report_digest = state_digest(report.as_dict())
    used = 0

    def metered(*args: str) -> bool | None:
        nonlocal used
        if used >= needed:
            return None
        used += 1
        value = coverage_verifier(*args)
        if used == needed:
            # Recheck the same externally anchored log after the last
            # callback, before the atomic memory write. Host still owns
            # stable snapshots across the cross-file boundary.
            try:
                log.verify_against(expected_head, expected_size)
            except (LogTampered, OSError, ValueError, TypeError):
                return None
        return value

    receipts = remember_coverage(
        problem, review, memory, metered, scope=scope, source_versions=source_versions,
        producer_id=producer_id, reviewer_id=reviewer_id, max_probes=scan,
    )
    # The frozen memory path scans every declared relation and rechecks
    # every positive before committing. Return actual metered usage; never
    # introduce a new exception after a successful atomic commit.
    return GuardedFeedbackReceipt(report_digest, expected_head, expected_size, used, receipts)
