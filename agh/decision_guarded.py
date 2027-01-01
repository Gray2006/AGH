"""Strict advisory model routes with independently checked source closure.

Model evidence is a proposal, not a proof that all contradictions have been
looked for. These opt-in wrappers retain the original route report for audit
but expose an autonomous choice only when a bounded host coverage verifier
also confirms it. The verifier must be exhaustive for the declared sources;
a citation-only or positive-only verifier does not meet this contract.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from typing import Any, Literal

from .decision import DecisionProblem, RelationVerifier, run_mother_model_decision, run_single_model_decision
from .decision_coverage import CoverageEvidence, CoverageReview, audit_source_coverage
from .decision_gap_followup import GapFollowupPolicy
from .decision_model import DecisionModel
from .decision_mother import MotherConfig, MotherControl, MotherPlanner, MotherReport, verify_mother_report
from .decision_single import (
    DEFAULT_PERSPECTIVES,
    DecisionControl,
    HumanIntervention,
    Perspective,
    SingleDecisionAttempt,
    SingleDecisionConfig,
    SingleDecisionReport,
    TokenUsage,
    VerifiedClaim,
    _decision_state,
    _evidence_state,
    _missing_for,
    _possible,
    _supported,
)
from .eventlog import EventLog, LogTampered, state_digest
from .hive_evidence import EvidenceCandidate, EvidenceVerdict


@dataclass(frozen=True)
class GuardedDecisionReport:
    """Only option_id is an autonomously confirmed result; raw is diagnostic."""

    raw: SingleDecisionReport | MotherReport
    coverage: CoverageReview | None
    status: Literal["decided", "abstained", "intervened"]
    option_id: str | None
    reason: str
    final_intervention: HumanIntervention | None = None

    def as_dict(self) -> dict[str, Any]:
        """Full report for explicit export; may contain private source quotes."""
        return {
            "schema": "agh.guarded-decision/1",
            "raw": self.raw.as_dict(),
            "coverage": None if self.coverage is None else asdict(self.coverage),
            "status": self.status,
            "option_id": self.option_id,
            "reason": self.reason,
            "final_intervention": None if self.final_intervention is None else asdict(self.final_intervention),
        }


def _receipt(problem: DecisionProblem, report: GuardedDecisionReport) -> dict[str, Any]:
    # The log stores hashes, status and counts, never option/source text,
    # quotes, raw model output or the human intervention's reason.
    return {
        "schema": "agh.guarded-decision-receipt/1",
        "problem_digest": state_digest(asdict(problem)),
        "report_digest": state_digest(report.as_dict()),
        "route": "mother" if isinstance(report.raw, MotherReport) else "single",
        "status": report.status,
        "coverage_complete": report.coverage is not None and report.coverage.complete,
        "coverage_probes": 0 if report.coverage is None else report.coverage.attempted_probes,
    }


def _record_final(
    problem: DecisionProblem, report: GuardedDecisionReport, log: EventLog | None,
) -> GuardedDecisionReport:
    if log is not None:
        log.append("decision.guarded.closed", _receipt(problem, report))
    return report


def verify_guarded_log(log: EventLog, problem: DecisionProblem, report: GuardedDecisionReport) -> bool:
    """Verify final receipt and log integrity, not the truth of source assertions.

    A raw route receipt alone never certifies guarded closure. As with other
    hash chains, use an externally retained head/size to detect truncation or
    wholesale rewriting. The hashes are not anonymous or signatures.
    """
    try:
        log.verify()
        receipt = _receipt(problem, report)
        return any(entry.type == "decision.guarded.closed" and entry.payload == receipt for entry in log.entries)
    except (LogTampered, OSError, ValueError, TypeError, AttributeError):
        return False


_MAX_SINGLE_RECHECK_ATTEMPTS = 1024
_MAX_SINGLE_RECHECK_DIGESTS = 65_536


def _lower_sha(value: object) -> bool:
    return type(value) is str and len(value) == 64 and all(c in "0123456789abcdef" for c in value)


def _single_route_recheckable(
    problem: DecisionProblem, raw: SingleDecisionReport, option_id: str,
) -> bool:
    """Replay recorded single-route structural closure before any new probes.

    The legacy single report does not contain its config or the full declared
    perspectives. This verifies the universal minimum, actual recorded usage
    sum, evidence attribution and decision fields, not provider truth or the
    host's original configured budget. Anchored trace feedback additionally
    validates the original opened config and frozen perspectives.
    """
    if (
        type(raw) is not SingleDecisionReport
        or raw.status != "decided"
        or raw.option_id != option_id
        or raw.agent_id != "single-model"
        or raw.reason not in ("unique independently verified option",
                              "unique independently verified option after bounded follow-up")
        or raw.budget_valid is not True
        or type(raw.unknown_usage) is not int or raw.unknown_usage != 0
        or type(raw.known_tokens) is not int or raw.known_tokens < 0
        or raw.intervention is not None
        or type(raw.attempts) is not tuple
        or not 2 <= len(raw.attempts) <= _MAX_SINGLE_RECHECK_ATTEMPTS
        or type(raw.verified_evidence) is not tuple
    ):
        return False
    task = problem.single_task()
    options, sources = set(dict(problem.options)), dict(problem.sources)
    keys = set(task.evidence_keys)
    max_relations = len(keys) * len(sources) * 2
    if not 1 <= len(raw.verified_evidence) <= max_relations:
        return False
    accepted: dict[str, VerifiedClaim] = {}
    for item in raw.verified_evidence:
        if type(item) is not VerifiedClaim or type(item.candidate) is not EvidenceCandidate:
            return False
        claim, verdict = item.candidate, item.verdict
        if (
            type(verdict) is not EvidenceVerdict or verdict.status != "accept"
            or type(claim.claim_key) is not str or claim.claim_key not in keys
            or type(claim.text) is not str or claim.text not in ("support", "refute")
            or type(claim.source_ref) is not str or claim.source_ref not in sources
            # The guarded single-model adapter records the exact source, not
            # an arbitrary forged quote or an unrelated relationship.
            or type(claim.evidence_text) is not str or claim.evidence_text != sources[claim.source_ref]
        ):
            return False
        digest = claim.digest
        if digest in accepted:
            return False
        accepted[digest] = item
    seen_views: set[str] = set()
    seen_verdicts: dict[str, str] = {}
    accepted_order: dict[str, None] = {}
    total = completed = digest_count = 0
    for i, attempt in enumerate(raw.attempts):
        if (
            type(attempt) is not SingleDecisionAttempt
            or type(attempt.perspective) is not str or not attempt.perspective.strip()
            or attempt.perspective in seen_views
            or type(attempt.dispatched) is not bool
            or type(attempt.summary) is not str
            or (attempt.issue is not None and (type(attempt.issue) is not str or not attempt.issue.strip()))
            or (attempt.option_id is not None and (
                type(attempt.option_id) is not str or attempt.option_id not in options
            ))
            or type(attempt.reported_missing) is not tuple
            or len(attempt.reported_missing) > len(keys)
            or any(type(key) is not str or key not in keys for key in attempt.reported_missing)
            or len(set(attempt.reported_missing)) != len(attempt.reported_missing)
        ):
            return False
        seen_views.add(attempt.perspective)
        if attempt.dispatched:
            use = attempt.usage
            if (
                type(use) is not TokenUsage
                or type(use.prompt_tokens) is not int or use.prompt_tokens < 0
                or type(use.completion_tokens) is not int or use.completion_tokens < 0
            ):
                return False
            total += use.total_tokens
            completed += int(attempt.issue is None)
        elif (
            i != len(raw.attempts) - 1 or attempt.usage is not None
            or attempt.issue is None or attempt.option_id is not None
        ):
            return False
        current: set[str] = set()
        for status, digests in (
            ("accept", attempt.verified_digests),
            ("reject", attempt.rejected_digests),
            ("unresolved", attempt.unresolved_digests),
        ):
            if type(digests) is not tuple or len(digests) > max_relations:
                return False
            digest_count += len(digests)
            if digest_count > _MAX_SINGLE_RECHECK_DIGESTS:
                return False
            if digests and (not attempt.dispatched or attempt.issue is not None):
                return False
            for digest in digests:
                if not _lower_sha(digest) or digest in current:
                    return False
                current.add(digest)
                if digest in seen_verdicts and seen_verdicts[digest] != status:
                    return False
                seen_verdicts[digest] = status
                if status == "accept":
                    if digest not in accepted:
                        return False
                    accepted_order[digest] = None
                elif digest in accepted:
                    return False
    if completed < 2 or total != raw.known_tokens or tuple(accepted_order) != tuple(accepted):
        return False
    values, conflicts = _evidence_state(accepted)
    choice, _reason = _decision_state(task, values, conflicts)
    return (
        choice == option_id
        and raw.missing_keys == _missing_for(task, values)
        and raw.conflict_keys == conflicts
        and raw.possible_options == tuple(o.option_id for o in task.options if _possible(o, values))
        and raw.supported_options == tuple(o.option_id for o in task.options if _supported(o, values))
    )


def _route_recheckable(
    problem: DecisionProblem, raw: SingleDecisionReport | MotherReport, option_id: str,
) -> bool:
    """Use the same raw-route gate before issuing and when replaying closure."""
    try:
        if type(problem) is not DecisionProblem or type(option_id) is not str or option_id not in dict(problem.options):
            return False
        if isinstance(raw, SingleDecisionReport):
            return _single_route_recheckable(problem, raw, option_id)
        return (
            type(raw) is MotherReport
            and raw.decision.status == "decided" and raw.decision.option == option_id
            and verify_mother_report(problem.mother_task(), raw)
        )
    except (TypeError, ValueError, AttributeError, KeyError, OverflowError):
        return False


def recheck_guarded_choice(
    problem: DecisionProblem, report: GuardedDecisionReport, coverage_verifier: RelationVerifier, *,
    max_probes: int = 256,
) -> bool:
    """Independently recheck *current* source coverage for an autonomous choice.

    No model dispatch occurs. This does not certify the raw inference or
    reported provider cost; use the final receipt and provider records for
    those. A stopped/manual/abstained result is never a confirmed choice.
    Probe limits are supplied by the reviewing host, not by stored reports.
    """
    if not callable(coverage_verifier) or type(max_probes) is not int or max_probes < 0:
        raise ValueError("invalid recheck verifier or budget")
    if (
        type(report) is not GuardedDecisionReport
        or report.status != "decided" or type(report.option_id) is not str
        or report.final_intervention is not None
        or type(report.coverage) is not CoverageReview
    ):
        return False
    raw = report.raw
    if not _route_recheckable(problem, raw, report.option_id):
        return False
    current = audit_source_coverage(problem, coverage_verifier, max_probes=max_probes)
    return (current == report.coverage and current.confirms(report.option_id)
            and _accepted(raw).issubset(set(current.evidence)))


def _validate(verifier: RelationVerifier, coverage_verifier: RelationVerifier, max_probes: int) -> None:
    if not callable(verifier) or not callable(coverage_verifier):
        raise ValueError("proposal and exhaustive coverage verifiers required")
    if type(max_probes) is not int or max_probes < 0:
        raise ValueError("invalid coverage probe budget")


def _accepted(raw: SingleDecisionReport | MotherReport) -> set[CoverageEvidence]:
    if isinstance(raw, SingleDecisionReport):
        result = set()
        for item in raw.verified_evidence:
            claim = item.candidate
            option, _, criterion = claim.claim_key.partition(":")
            result.add(CoverageEvidence(option, criterion, claim.text, claim.source_ref))
        return result
    return {
        CoverageEvidence(e.claim.option, e.claim.criterion, e.claim.stance, e.claim.source_id)
        for attempt in raw.attempts for e in attempt.evidence if e.verdict == "accepted"
    }


def _finish(
    problem: DecisionProblem,
    raw: SingleDecisionReport | MotherReport,
    coverage_verifier: RelationVerifier,
    max_probes: int,
    final_control: DecisionControl | None,
) -> GuardedDecisionReport:
    status, choice = ((raw.status, raw.option_id) if isinstance(raw, SingleDecisionReport)
                      else (raw.decision.status, raw.decision.option))

    def intervention(review: CoverageReview | None) -> GuardedDecisionReport | None:
        value = final_control.snapshot() if final_control is not None else None
        if value is None:
            return None
        # Human overrides are retained separately, never reported as
        # autonomously confirmed options, even if coverage supports them.
        reason = ("invalid human override"
                  if value.action == "override" and value.option_id not in dict(problem.options)
                  else value.reason)
        return GuardedDecisionReport(raw, review, "intervened", None, reason, value)

    stopped = intervention(None)
    if stopped is not None:
        return stopped
    if status not in ("decided", "abstained"):
        return GuardedDecisionReport(raw, None, "intervened", None, "route stopped by human control")
    # An uncapped raw route can retain valid findings despite an unknown-usage
    # dispatch. It is useful diagnostically, but must never issue a guarded
    # receipt that its own independent replay would reject.
    if status == "decided" and (choice is None or not _route_recheckable(problem, raw, choice)):
        return GuardedDecisionReport(raw, None, "abstained", None, "raw route failed guarded replay gate")

    def check(*args: str) -> bool | None:
        if final_control is not None and final_control.snapshot() is not None:
            return None
        return coverage_verifier(*args)

    review = audit_source_coverage(problem, check, max_probes=max_probes)
    stopped = intervention(review)
    if stopped is not None:
        return stopped
    if not review.complete:
        return GuardedDecisionReport(raw, review, "abstained", None, "source coverage incomplete")
    if not _accepted(raw).issubset(set(review.evidence)):
        return GuardedDecisionReport(raw, review, "abstained", None, "proposal and coverage verifiers disagree")
    if review.conflicts:
        return GuardedDecisionReport(raw, review, "abstained", None, "verified source conflict")
    if status != "decided":
        return GuardedDecisionReport(raw, review, "abstained", None, "model route did not establish a decision")
    if not review.confirms(choice):
        return GuardedDecisionReport(raw, review, "abstained", None, "source coverage did not confirm proposal")
    return GuardedDecisionReport(raw, review, "decided", choice, "both route and complete source coverage confirm")


def run_guarded_single_decision(
    problem: DecisionProblem, model: DecisionModel, verifier: RelationVerifier, *,
    coverage_verifier: RelationVerifier, max_probes: int = 256,
    config: SingleDecisionConfig | None = None,
    perspectives: Sequence[Perspective] = DEFAULT_PERSPECTIVES,
    control: DecisionControl | None = None, log: EventLog | None = None, seed: int = 17,
    gap_followup: GapFollowupPolicy | None = None,
) -> GuardedDecisionReport:
    """Run one model route and a bounded host-only final coverage scan.

    Source scanning is separately metered in coverage.attempted_probes and
    never adds an implicit model dispatch. External verifier cost is the
    host's responsibility. The raw event log remains the route audit, not a
    certificate of guarded final closure. A distinct final receipt is
    appended when a log is supplied.
    """
    _validate(verifier, coverage_verifier, max_probes)
    raw = run_single_model_decision(problem, model, verifier, config=config,
                                    perspectives=perspectives, control=control, log=log, seed=seed,
                                    gap_followup=gap_followup)
    return _record_final(problem, _finish(problem, raw, coverage_verifier, max_probes, control), log)


def run_guarded_mother_decision(
    problem: DecisionProblem, models: Mapping[str, DecisionModel], verifier: RelationVerifier, *,
    coverage_verifier: RelationVerifier, max_probes: int = 256,
    config: MotherConfig | None = None, control: MotherControl | None = None,
    final_control: DecisionControl | None = None,
    agent_source_ids: Mapping[str, Sequence[str]] | None = None, log: EventLog | None = None,
    planner: MotherPlanner | None = None, seed: int = 17,
) -> GuardedDecisionReport:
    """Mother directly resolves its child tasks, guarded by host coverage.

    Normal mother control is unchanged. An optional final_control latch
    also lets the host halt closure during source scanning; no human
    approval or aggregation is required. Only the host sees the complete
    declared source set, and child source permissions are not expanded.
    """
    _validate(verifier, coverage_verifier, max_probes)

    # Interrupt before any planner or child work if final control was
    # already latched, and at all normal mother control boundaries.
    from .decision_mother import MotherIntervention

    def guarded_control(context):
        value = final_control.snapshot() if final_control is not None else None
        if value is not None:
            # Raw route never treats a late/manual override as autonomous.
            return MotherIntervention("veto", reason=value.reason)
        return control(context) if control is not None else MotherIntervention()

    raw = run_mother_model_decision(problem, models, verifier, config=config, control=guarded_control,
                                    agent_source_ids=agent_source_ids, log=log, planner=planner, seed=seed)
    return _record_final(problem, _finish(problem, raw, coverage_verifier, max_probes, final_control), log)
