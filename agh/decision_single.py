"""Bounded single-agent multi-perspective decision chain.

One agent adapter handles every view of the same immutable task. A separate,
host-injected verifier admits evidence; agreement between views of one model
is not independent corroboration or proof of truth. Decisions are advisory:
this module never executes an option or external side effect. Only explicitly
trusted host code receives the intervention control.
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Sequence
from dataclasses import asdict, dataclass, field
from threading import Lock
from typing import Any, Literal, Protocol

from .eventlog import EventLog, state_digest
from .hive_evidence import EvidenceCandidate, EvidenceVerdict, EvidenceVerifier


def _nonempty(value: str, name: str) -> None:
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{name} must be a nonempty string")


def _unique_strings(values: tuple[str, ...], name: str) -> None:
    if not isinstance(values, tuple):
        raise TypeError(f"{name} must be an immutable tuple")
    for value in values:
        _nonempty(value, name)
    if len(set(values)) != len(values):
        raise ValueError(f"{name} contains duplicate values")


@dataclass(frozen=True)
class ClaimRequirement:
    """An explicit option rule: this key must have this verified exact value."""

    claim_key: str
    text: str

    def __post_init__(self) -> None:
        _nonempty(self.claim_key, "claim_key")
        _nonempty(self.text, "claim text")


@dataclass(frozen=True)
class DecisionOption:
    option_id: str
    label: str
    requirements: tuple[ClaimRequirement, ...] = ()

    def __post_init__(self) -> None:
        _nonempty(self.option_id, "option_id")
        _nonempty(self.label, "option label")
        if not isinstance(self.requirements, tuple) or any(
            not isinstance(rule, ClaimRequirement) for rule in self.requirements
        ):
            raise TypeError("requirements must be a tuple of ClaimRequirement")
        _unique_strings(tuple(rule.claim_key for rule in self.requirements), "option requirement keys")


@dataclass(frozen=True)
class SingleDecisionTask:
    """The host declares evidence obligations before seeing the model output.

    The material is read-only and may contain untrusted text. Requirements
    describe decision rules, not hidden labels. The caller's verifier is
    responsible for checking cited source authority, claim key and semantics.
    """

    question: str
    options: tuple[DecisionOption, ...]
    required_claim_keys: tuple[str, ...] = ()
    material: str = ""

    def __post_init__(self) -> None:
        _nonempty(self.question, "question")
        if not isinstance(self.material, str):
            raise TypeError("material must be a string")
        if not isinstance(self.options, tuple) or not self.options or any(
            not isinstance(option, DecisionOption) for option in self.options
        ):
            raise TypeError("options must be a nonempty tuple of DecisionOption")
        _unique_strings(tuple(o.option_id for o in self.options), "option ids")
        _unique_strings(self.required_claim_keys, "required_claim_keys")

    @property
    def evidence_keys(self) -> tuple[str, ...]:
        return tuple(sorted(set(self.required_claim_keys).union(
            rule.claim_key for option in self.options for rule in option.requirements
        )))


@dataclass(frozen=True)
class Perspective:
    name: str
    instruction: str

    def __post_init__(self) -> None:
        _nonempty(self.name, "perspective name")
        _nonempty(self.instruction, "perspective instruction")


DEFAULT_PERSPECTIVES = (
    Perspective("goal", "Identify the task goal, eligible options and relevant source evidence."),
    Perspective("counterexample", "Seek counterevidence, check constraints and test the plausible alternatives."),
    Perspective("missing", "Look for unanswered required facts, omissions and source conflicts."),
    Perspective("tradeoff", "Compare the eligible alternatives and check the decision against the task objective."),
)


@dataclass(frozen=True)
class TokenUsage:
    prompt_tokens: int
    completion_tokens: int

    def __post_init__(self) -> None:
        if any(type(n) is not int or n < 0 for n in (self.prompt_tokens, self.completion_tokens)):
            raise ValueError("token counts must be nonnegative integers")

    @property
    def total_tokens(self) -> int:
        return self.prompt_tokens + self.completion_tokens


@dataclass(frozen=True)
class PerspectiveReading:
    """Only public evidence, chosen option and short decision summary.

    The summary and reported missing keys are untrusted model observations.
    The kernel derives missing/contradictory evidence independently.
    """

    option_id: str | None
    evidence: tuple[EvidenceCandidate, ...] = ()
    missing: tuple[str, ...] = ()
    summary: str = ""
    usage: TokenUsage | None = None
    error: str | None = None

    def __post_init__(self) -> None:
        if self.option_id is not None:
            _nonempty(self.option_id, "option_id")
        if not isinstance(self.evidence, tuple) or any(
            not isinstance(c, EvidenceCandidate) for c in self.evidence
        ):
            raise TypeError("evidence must be an immutable tuple of EvidenceCandidate")
        _unique_strings(self.missing, "reported missing")
        if not isinstance(self.summary, str):
            raise TypeError("summary must be a string")
        if self.usage is not None and not isinstance(self.usage, TokenUsage):
            raise TypeError("usage must be TokenUsage or None")
        if self.error is not None:
            _nonempty(self.error, "reading error")
            if self.option_id is not None or self.evidence:
                raise ValueError("failed read cannot contribute a decision or evidence")


@dataclass(frozen=True)
class DecisionContext:
    """The same agent sees verified, unconflicted evidence and observed gaps.

    Previous choices and raw private reasoning are intentionally not passed
    between perspectives. This limits herding but does not make their outputs
    statistically independent.
    """

    verified_evidence: tuple[EvidenceCandidate, ...] = ()
    missing_keys: tuple[str, ...] = ()
    conflict_keys: tuple[str, ...] = ()


class BudgetUnavailable(RuntimeError):
    """Adapter preflight refused dispatch, guaranteed no model call was made."""


class SingleDecisionAgent(Protocol):
    name: str

    def read(
        self, task: SingleDecisionTask, perspective: Perspective, context: DecisionContext,
        max_tokens: int | None,
    ) -> PerspectiveReading:
        """At most one dispatch. Preflight full prompt and output budget.

        No hidden retries. If the available budget cannot accommodate the
        prompt and one output token, raise BudgetUnavailable before dispatch.
        Report actual input/output usage; rule adapters can report (0, 0).
        """
        raise NotImplementedError(f"adapter must respect total token limit {max_tokens}")


@dataclass(frozen=True)
class SingleDecisionConfig:
    min_views: int = 2
    max_views: int = 4
    max_tokens: int | None = 4000
    max_evidence_per_view: int = 32
    max_candidate_chars: int = 16000
    max_summary_chars: int = 2000
    followup_on_untrusted_signals: bool = True

    def __post_init__(self) -> None:
        for name in ("min_views", "max_views", "max_evidence_per_view", "max_candidate_chars", "max_summary_chars"):
            value = getattr(self, name)
            if type(value) is not int or value < 1:
                raise ValueError(f"{name} must be a positive integer")
        if type(self.followup_on_untrusted_signals) is not bool:
            raise ValueError("followup_on_untrusted_signals must be a bool")
        if self.min_views < 2 or self.min_views > self.max_views:
            raise ValueError("require at least two views and min_views <= max_views")
        if self.max_tokens is not None and (type(self.max_tokens) is not int or self.max_tokens < 1):
            raise ValueError("max_tokens must be a positive integer or None")


@dataclass(frozen=True)
class HumanIntervention:
    action: Literal["veto", "override", "takeover"]
    reason: str
    option_id: str | None = None

    def __post_init__(self) -> None:
        if self.action not in ("veto", "override", "takeover"):
            raise ValueError("unknown intervention")
        _nonempty(self.reason, "intervention reason")
        if self.action == "override":
            _nonempty(self.option_id, "override option")  # type: ignore[arg-type]
        elif self.option_id is not None:
            raise ValueError("only override carries option_id")


@dataclass
class DecisionControl:
    """Host-only, one-way intervention latch. Checked before and after reads.

    It does not cancel an in-flight provider call; it prevents automatic
    output/extra dispatches after the next boundary. No automatic release or
    side effects occur. First intervention wins; create a new control for a
    fresh run. The same object is never handed to the agent or verifier.
    """

    _intervention: HumanIntervention | None = field(default=None, init=False, repr=False)
    _lock: Lock = field(default_factory=Lock, init=False, repr=False)

    def set(self, intervention: HumanIntervention) -> None:
        if not isinstance(intervention, HumanIntervention):
            raise TypeError("intervention must be HumanIntervention")
        with self._lock:
            if self._intervention is not None:
                raise RuntimeError("intervention already latched")
            self._intervention = intervention

    def veto(self, reason: str) -> None:
        self.set(HumanIntervention("veto", reason))

    def override(self, option_id: str, reason: str) -> None:
        self.set(HumanIntervention("override", reason, option_id))

    def takeover(self, reason: str) -> None:
        self.set(HumanIntervention("takeover", reason))

    def snapshot(self) -> HumanIntervention | None:
        with self._lock:
            return self._intervention


@dataclass(frozen=True)
class VerifiedClaim:
    candidate: EvidenceCandidate
    verdict: EvidenceVerdict


@dataclass(frozen=True)
class SingleDecisionAttempt:
    perspective: str
    option_id: str | None
    summary: str
    reported_missing: tuple[str, ...]
    usage: TokenUsage | None
    dispatched: bool
    verified_digests: tuple[str, ...] = ()
    rejected_digests: tuple[str, ...] = ()
    unresolved_digests: tuple[str, ...] = ()
    issue: str | None = None

    @property
    def clean(self) -> bool:
        return self.dispatched and self.issue is None and not (self.rejected_digests or self.unresolved_digests)


DecisionStatus = Literal["decided", "abstained", "vetoed", "overridden", "taken_over"]


@dataclass(frozen=True)
class SingleDecisionReport:
    status: DecisionStatus
    option_id: str | None
    reason: str
    agent_id: str
    attempts: tuple[SingleDecisionAttempt, ...]
    verified_evidence: tuple[VerifiedClaim, ...]
    missing_keys: tuple[str, ...]
    conflict_keys: tuple[str, ...]
    known_tokens: int
    unknown_usage: int
    budget_valid: bool
    possible_options: tuple[str, ...]
    supported_options: tuple[str, ...]
    intervention: HumanIntervention | None = None

    @property
    def raw_vote_counts(self) -> dict[str, int]:
        return dict(Counter(a.option_id for a in self.attempts if a.option_id is not None))

    @property
    def vote_disagreement(self) -> bool:
        votes = self.raw_vote_counts
        return len(votes) > 1 or (self.option_id is not None and any(v != self.option_id for v in votes))

    def as_dict(self) -> dict[str, Any]:
        return {
            **asdict(self), "raw_vote_counts": self.raw_vote_counts, "vote_disagreement": self.vote_disagreement,
        }


def _evidence_state(
    accepted: dict[str, VerifiedClaim],
) -> tuple[dict[str, str], tuple[str, ...]]:
    by_key: dict[str, set[str]] = {}
    for claim in accepted.values():
        candidate = claim.candidate
        by_key.setdefault(candidate.claim_key, set()).add(candidate.text)
    conflicts = tuple(sorted(k for k, texts in by_key.items() if len(texts) > 1))
    values = {k: next(iter(texts)) for k, texts in by_key.items() if len(texts) == 1}
    return values, conflicts


def _possible(option: DecisionOption, values: dict[str, str]) -> bool:
    # A partially evaluated option stays possible. One independently proven
    # mismatching rule is sufficient to exclude it; missing unrelated facts
    # from an excluded option must not indefinitely block a decision.
    return all(rule.claim_key not in values or values[rule.claim_key] == rule.text for rule in option.requirements)


def _supported(option: DecisionOption, values: dict[str, str]) -> bool:
    return all(values.get(rule.claim_key) == rule.text for rule in option.requirements)


def _missing_for(task: SingleDecisionTask, values: dict[str, str]) -> tuple[str, ...]:
    keys = set(task.required_claim_keys)
    keys.update(
        rule.claim_key
        for option in task.options if _possible(option, values)
        for rule in option.requirements
    )
    return tuple(sorted(keys - values.keys()))


def _decision_state(
    task: SingleDecisionTask, values: dict[str, str], conflicts: tuple[str, ...],
) -> tuple[str | None, str]:
    if conflicts:
        return None, "verified evidence conflict"
    possible = [option for option in task.options if _possible(option, values)]
    if _missing_for(task, values):
        return None, "required evidence missing"
    if not possible:
        return None, "all options contradicted by verified evidence"
    if len(possible) != 1:
        return None, "multiple options compatible with verified evidence"
    option = possible[0]
    if not _supported(option, values):
        return None, "option not fully supported by verified evidence"
    if not (task.required_claim_keys or option.requirements):
        return None, "chosen option has no declared evidence obligation"
    return option.option_id, "unique independently verified option"


def _verify_candidate(
    candidate: EvidenceCandidate, task: SingleDecisionTask, verifier: EvidenceVerifier, limit: int,
) -> EvidenceVerdict:
    fields = (candidate.claim_key, candidate.text, candidate.source_ref, candidate.evidence_text)
    if any(not f.strip() or len(f) > limit for f in fields):
        return EvidenceVerdict("reject", "incomplete or oversized evidence")
    if candidate.claim_key not in task.evidence_keys:
        return EvidenceVerdict("reject", "undeclared or irrelevant evidence key")
    try:
        verdict = verifier(candidate)
        if not isinstance(verdict, EvidenceVerdict):
            return EvidenceVerdict("unresolved", "malformed verifier verdict")
        return verdict
    except Exception:
        # A verifier outage must not promote an unverified proposal.
        return EvidenceVerdict("unresolved", "independent verifier unavailable")


def run_single_decision(
    task: SingleDecisionTask,
    agent: SingleDecisionAgent,
    *,
    verifier: EvidenceVerifier,
    perspectives: Sequence[Perspective] = DEFAULT_PERSPECTIVES,
    config: SingleDecisionConfig | None = None,
    control: DecisionControl | None = None,
    log: EventLog | None = None,
    experimental_verified_evaluator: Callable[[SingleDecisionTask, dict[str, VerifiedClaim]], dict[str, Any] | None]
    | None = None,
) -> SingleDecisionReport:
    """Sequentially gather distinct views and decide only from verified facts.

    The declared evidence obligations and option constraints are authoritative
    checks, so a model's silence about missing evidence cannot close a gap.
    An option is selectable only if every declared rule for it is verified
    and every alternative is independently excluded by a verified mismatch.
    Any evidence conflict blocks selection. At least two completed distinct
    views are required; on missing evidence, invalid readings or raw vote
    disagreement, further perspectives are attempted within the budget.
    Raw model choices are routing signals, never votes that prove/veto facts.
    Once a unique option is independently verified, a remaining raw model
    disagreement does not supersede that evidence.
    This is not a calibrated estimator of decision truth. The caller is
    responsible for constructing meaningful requirements and a genuinely
    independent verifier.
    """
    if not isinstance(task, SingleDecisionTask):
        raise TypeError("task must be SingleDecisionTask")
    _nonempty(agent.name, "agent name")
    if not callable(verifier) or verifier is agent or getattr(verifier, "__self__", None) is agent:
        raise ValueError("an independent verifier callback is required")
    policy = config or SingleDecisionConfig()
    views = tuple(perspectives)
    if any(not isinstance(p, Perspective) for p in views):
        raise TypeError("perspectives must contain Perspective")
    _unique_strings(tuple(p.name for p in views), "perspective names")
    _unique_strings(tuple(" ".join(p.instruction.casefold().split()) for p in views), "perspective instructions")
    if len(views) < policy.min_views:
        raise ValueError("fewer declared distinct perspectives than min_views")
    attempts: list[SingleDecisionAttempt] = []
    accepted: dict[str, VerifiedClaim] = {}
    verdicts: dict[str, EvidenceVerdict] = {}
    known_tokens = unknown_usage = 0
    budget_valid = True
    option_ids = {option.option_id for option in task.options}

    def outcome(
        status: DecisionStatus, option_id: str | None, reason: str,
        intervention: HumanIntervention | None = None,
    ) -> SingleDecisionReport:
        result = (
            experimental_verified_evaluator(task, accepted) if experimental_verified_evaluator is not None else None
        )
        if result is None:
            values, conflicts = _evidence_state(accepted)
            missing = _missing_for(task, values)
            possible = tuple(o.option_id for o in task.options if _possible(o, values))
            supported = tuple(o.option_id for o in task.options if _supported(o, values))
        else:
            conflicts, missing = result["conflicts"], result["missing"]
            possible, supported = result["possible"], result["supported"]
        report = SingleDecisionReport(
            status, option_id, reason, agent.name, tuple(attempts),
            tuple(accepted.values()), missing, conflicts,
            known_tokens, unknown_usage, budget_valid,
            possible, supported,
            intervention,
        )
        if log is not None:
            log.append("decision.single.closed", {
                "status": report.status, "record_sha256": state_digest(report.as_dict()),
                "attempts": len(attempts), "known_tokens": known_tokens,
                "unknown_usage": unknown_usage, "budget_valid": budget_valid,
            })
        return report

    def intervened() -> SingleDecisionReport | None:
        request = control.snapshot() if control is not None else None
        if request is None:
            return None
        if request.action == "override":
            if request.option_id not in option_ids:
                return outcome("vetoed", None, "invalid trusted override option", request)
            return outcome("overridden", request.option_id, "trusted human override; not auto-validated", request)
        if request.action == "veto":
            return outcome("vetoed", None, "trusted human veto", request)
        return outcome("taken_over", None, "trusted human takeover", request)

    if log is not None:
        log.append("decision.single.opened", {
            "task_sha256": state_digest(asdict(task)),
            "perspectives_sha256": state_digest([asdict(p) for p in views]),
            "config": asdict(policy),
        })
    if report := intervened():
        return report
    # A host must declare what facts would make a decision evidence-backed.
    # Without obligations, an unrelated true sentence is not decision proof.
    if not task.evidence_keys:
        return outcome("abstained", None, "no declared evidence obligations")

    reason = "insufficient distinct verified views"
    ready_option: str | None = None
    for view in views[:policy.max_views]:
        if report := intervened():
            return report
        remaining = None if policy.max_tokens is None else policy.max_tokens - known_tokens
        if remaining is not None and remaining <= 0:
            reason = "token budget exhausted"
            break
        result = (
            experimental_verified_evaluator(task, accepted) if experimental_verified_evaluator is not None else None
        )
        if result is None:
            values, conflicts = _evidence_state(accepted)
            missing_context = _missing_for(task, values)
        else:
            values, conflicts, missing_context = result["values"], result["conflicts"], result["missing"]
        # Never forward a contradictory claim as settled context.
        context = DecisionContext(
            tuple(claim.candidate for claim in accepted.values() if claim.candidate.claim_key in values),
            missing_context, conflicts,
        )
        reading: PerspectiveReading | None = None
        issue: str | None = None
        dispatched = True
        try:
            result = agent.read(task, view, context, remaining)
            if isinstance(result, PerspectiveReading):
                reading = result
                if result.error is not None:
                    issue = "adapter reported failed read"
            else:
                issue = "malformed perspective reading"
        except BudgetUnavailable:
            dispatched = False
            issue = "adapter preflight refused dispatch"
        except Exception:
            issue = "perspective adapter failed; usage may be unknown"

        usage = reading.usage if reading is not None else None
        if dispatched:
            if usage is None:
                unknown_usage += 1
                if policy.max_tokens is not None:
                    budget_valid = False
                    issue = "unknown actual usage"
            else:
                known_tokens += usage.total_tokens
                if policy.max_tokens is not None and known_tokens > policy.max_tokens:
                    budget_valid = False
                    issue = "reported usage exceeds token budget"
        if control is not None and control.snapshot() is not None:
            issue = issue or "human intervention latched before verification"
        choice = None
        summary = ""
        missing: tuple[str, ...] = ()
        verifies: list[str] = []
        rejects: list[str] = []
        unresolved: list[str] = []
        if reading is not None:
            choice = reading.option_id
            summary = reading.summary[:policy.max_summary_chars]
            missing = reading.missing[:policy.max_evidence_per_view]
            if choice is not None and choice not in option_ids:
                issue = issue or "unknown option id"
                choice = None
            if (
                len(reading.evidence) > policy.max_evidence_per_view
                or len(reading.missing) > policy.max_evidence_per_view
            ):
                issue = issue or "perspective response exceeds evidence limit"
            # Validate the entire size envelope before any verifier calls.
            if issue is None and any(
                len(f) > policy.max_candidate_chars
                for candidate in reading.evidence
                for f in (candidate.claim_key, candidate.text, candidate.source_ref, candidate.evidence_text)
            ):
                issue = "oversized candidate"
            if issue is None:
                for candidate in reading.evidence:
                    if control is not None and control.snapshot() is not None:
                        issue = "human intervention latched during verification"
                        break
                    digest = candidate.digest
                    if digest not in verdicts:
                        verdicts[digest] = _verify_candidate(candidate, task, verifier, policy.max_candidate_chars)
                    verdict = verdicts[digest]
                    if verdict.status == "accept":
                        accepted[digest] = VerifiedClaim(candidate, verdict)
                        verifies.append(digest)
                    elif verdict.status == "reject":
                        rejects.append(digest)
                    else:
                        unresolved.append(digest)
        attempt = SingleDecisionAttempt(
            view.name, choice, summary, missing, usage, dispatched,
            tuple(verifies), tuple(rejects), tuple(unresolved), issue,
        )
        attempts.append(attempt)
        if log is not None:
            log.append("decision.single.read", {
                "index": len(attempts) - 1, "record_sha256": state_digest(asdict(attempt)),
                "dispatched": dispatched, "known_tokens": known_tokens,
                "unknown_usage": unknown_usage,
            })
        if report := intervened():
            return report
        if not budget_valid:
            reason = "token accounting invalid"
            break
        if not dispatched:
            reason = "adapter preflight prevented further dispatch"
            break

        result = (
            experimental_verified_evaluator(task, accepted) if experimental_verified_evaluator is not None else None
        )
        if result is None:
            values, conflicts = _evidence_state(accepted)
            ready_option, reason = _decision_state(task, values, conflicts)
        else:
            values, conflicts = result["values"], result["conflicts"]
            ready_option, reason = result["decision"]
        if ready_option is not None:
            completed_views = sum(a.dispatched and a.issue is None for a in attempts)
            if completed_views < policy.min_views:
                ready_option = None
                reason = "minimum completed perspectives not reached"
            else:
                # These are untrusted routing signals, not evidence gates.
                # Try additional perspectives when suspicious, but preserve
                # an independently proved option if no more views fit.
                disagreement = any(a.option_id != ready_option for a in attempts if a.dispatched)
                reported_open = any(k not in values for k in attempt.reported_missing)
                # An independently *rejected* claim is not a competing fact.
                # Economy mode ignores raw votes and rejected hypotheses once
                # obligations are proved, but never ignores unresolved verification.
                suspicious = (disagreement or reported_open or not attempt.clean) if (
                    policy.followup_on_untrusted_signals
                ) else any(a.unresolved_digests for a in attempts)
                if not suspicious:
                    if report := intervened():
                        return report
                    return outcome("decided", ready_option, "unique independently verified option")
    if report := intervened():
        return report
    if budget_valid and ready_option is not None:
        return outcome("decided", ready_option, "unique independently verified option after bounded follow-up")
    return outcome("abstained", None, reason)


__all__ = [
    "DEFAULT_PERSPECTIVES",
    "BudgetUnavailable",
    "ClaimRequirement",
    "DecisionContext",
    "DecisionControl",
    "DecisionOption",
    "HumanIntervention",
    "Perspective",
    "PerspectiveReading",
    "SingleDecisionAgent",
    "SingleDecisionAttempt",
    "SingleDecisionConfig",
    "SingleDecisionReport",
    "SingleDecisionTask",
    "TokenUsage",
    "VerifiedClaim",
    "run_single_decision",
]
