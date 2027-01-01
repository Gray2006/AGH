"""Bounded, evidence-governed mother-hive decision orchestration.

A mother plans a DAG, dispatches scoped assignments to independently registered
child callables, validates returned evidence and decides automatically. This is
an analysis/decision API, not an executor of external actions. A host controls
the registry, source permissions, verifier and optional human intervention.

Provider adapters must preflight token allowances and report actual usage,
including any retries; the coordinator stops on unknown usage or overspend,
which cannot undo already consumed tokens. No worker is given an action or
tool authority, although the host remains responsible for sandboxing adapters.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass
from typing import Literal

from .eventlog import EventLog, LogTampered
from .rust_preview import compare_replay, compare_schedule, dispatch, mother_result

Stance = Literal["support", "refute"]
Verdict = Literal["accepted", "rejected", "unresolved"]
ControlAction = Literal["continue", "veto", "takeover", "override"]


def _hash(value: object) -> str:
    return hashlib.sha256(
        json.dumps(value, ensure_ascii=True, sort_keys=True, separators=(",", ":"), allow_nan=False).encode("utf-8")
    ).hexdigest()


def _nonempty(value: object, *, limit: int = 200) -> bool:
    return type(value) is str and bool(value.strip()) and len(value) <= limit


def _unique(values: object, *, allow_empty: bool = False, limit: int = 200) -> bool:
    return (
        isinstance(values, tuple)
        and (allow_empty or bool(values))
        and all(_nonempty(v, limit=limit) for v in values)
        and len(set(values)) == len(values)
    )


@dataclass(frozen=True)
class MotherSource:
    id: str
    text: str


@dataclass(frozen=True)
class MotherTask:
    question: str
    options: tuple[str, ...]
    criteria: tuple[str, ...]
    sources: tuple[MotherSource, ...]

    @property
    def digest(self) -> str:
        return _hash(asdict(self))


@dataclass(frozen=True)
class ChildAssignment:
    id: str
    agent_id: str
    options: tuple[str, ...]
    criteria: tuple[str, ...]
    source_ids: tuple[str, ...]
    depends_on: tuple[str, ...] = ()


@dataclass(frozen=True)
class MotherPlan:
    assignments: tuple[ChildAssignment, ...]
    used_tokens: int | None


@dataclass(frozen=True)
class MotherClaim:
    option: str
    criterion: str
    stance: Stance
    source_id: str
    quote: str


@dataclass(frozen=True)
class ChildResult:
    claims: tuple[MotherClaim, ...]
    used_tokens: int | None
    retryable: bool = False
    """True only for an explicitly measured failed attempt; no claims allowed."""


@dataclass(frozen=True)
class ReviewedClaim:
    claim: MotherClaim
    verdict: Verdict
    reason: str
    assignment_id: str
    agent_id: str

    @property
    def id(self) -> str:
        return _hash(asdict(self))


@dataclass(frozen=True)
class ChildContext:
    assignment: ChildAssignment
    question: str
    sources: tuple[MotherSource, ...]
    dependency_evidence: tuple[ReviewedClaim, ...]


@dataclass(frozen=True)
class MotherConfig:
    max_tasks: int = 16
    max_calls: int = 32
    max_tokens: int = 4096
    max_retries: int = 1
    max_claims_per_task: int = 32
    max_task_chars: int = 8192
    max_source_chars: int = 100_000
    max_quote_chars: int = 2000
    max_options: int = 16
    max_criteria: int = 16
    max_sources: int = 32

    def __post_init__(self) -> None:
        for name, value in asdict(self).items():
            minimum = 0 if name in ("max_tokens", "max_retries") else 1
            if type(value) is not int or value < minimum:
                raise ValueError(f"{name} must be an integer >= {minimum}")


@dataclass(frozen=True)
class MotherIntervention:
    action: ControlAction = "continue"
    option: str | None = None
    reason: str = ""


@dataclass(frozen=True)
class MotherDecision:
    status: Literal["decided", "abstained", "vetoed", "takeover", "human_override"]
    option: str | None
    reason: str
    evidence_ids: tuple[str, ...] = ()
    gaps: tuple[tuple[str, str], ...] = ()
    conflicts: tuple[tuple[str, str], ...] = ()


@dataclass(frozen=True)
class MotherControlContext:
    stage: Literal["before_plan", "before_child", "before_decision"]
    assignment_id: str | None
    spent_tokens: int
    calls: int
    proposed_decision: MotherDecision | None = None
    assignment: ChildAssignment | None = None
    reviewed_evidence: tuple[ReviewedClaim, ...] = ()


@dataclass(frozen=True)
class MotherAttempt:
    assignment_id: str
    agent_id: str
    used_tokens: int | None
    status: Literal["complete", "retry", "malformed", "error", "unknown_usage", "over_budget"]
    evidence: tuple[ReviewedClaim, ...] = ()


@dataclass(frozen=True)
class MotherReport:
    task_digest: str
    config: MotherConfig
    workers: tuple[str, ...]
    permissions: tuple[tuple[str, tuple[str, ...]], ...]
    plan_called: bool
    plan: MotherPlan | None
    planner_usage: int | None
    attempts: tuple[MotherAttempt, ...]
    stop_reason: str
    intervention: MotherIntervention | None
    decision: MotherDecision

    @property
    def called_agents(self) -> tuple[str, ...]:
        return tuple(dict.fromkeys(attempt.agent_id for attempt in self.attempts))

    @property
    def spent_tokens(self) -> int | None:
        usages = ([self.planner_usage] if self.plan_called else []) + [a.used_tokens for a in self.attempts]
        return sum(v for v in usages if v is not None) if all(v is not None for v in usages) else None

    @property
    def calls(self) -> int:
        return int(self.plan_called) + len(self.attempts)

    def as_dict(self) -> dict:
        # Only claims/quotes and scopes are included; entire source texts and
        # model's private reasoning are not stored in the audit report.
        # JSON normalization makes the serialized shape stable.
        return json.loads(
            json.dumps(
                {
                    **asdict(self),
                    "schema": "agh.mother-report/1",
                    "called_agents": self.called_agents,
                    "spent_tokens": self.spent_tokens,
                    "calls": self.calls,
                },
                ensure_ascii=True,
                allow_nan=False,
            )
        )

    @classmethod
    def from_dict(cls, payload: dict) -> MotherReport:
        """Restore a JSON report; use verify_mother_report for semantic/structural replay."""
        try:
            if payload.get("schema") != "agh.mother-report/1":
                raise ValueError("unsupported report schema")

            def assignment(raw: dict) -> ChildAssignment:
                return ChildAssignment(
                    raw["id"],
                    raw["agent_id"],
                    tuple(raw["options"]),
                    tuple(raw["criteria"]),
                    tuple(raw["source_ids"]),
                    tuple(raw["depends_on"]),
                )

            def review(raw: dict) -> ReviewedClaim:
                return ReviewedClaim(
                    MotherClaim(**raw["claim"]), raw["verdict"], raw["reason"], raw["assignment_id"], raw["agent_id"]
                )

            def attempt(raw: dict) -> MotherAttempt:
                return MotherAttempt(
                    raw["assignment_id"],
                    raw["agent_id"],
                    raw["used_tokens"],
                    raw["status"],
                    tuple(review(e) for e in raw["evidence"]),
                )

            plan = payload["plan"]
            intervention = payload["intervention"]
            decision = payload["decision"]
            report = cls(
                payload["task_digest"],
                MotherConfig(**payload["config"]),
                tuple(payload["workers"]),
                tuple((agent, tuple(sources)) for agent, sources in payload["permissions"]),
                payload["plan_called"],
                None
                if plan is None
                else MotherPlan(tuple(assignment(a) for a in plan["assignments"]), plan["used_tokens"]),
                payload["planner_usage"],
                tuple(attempt(a) for a in payload["attempts"]),
                payload["stop_reason"],
                None if intervention is None else MotherIntervention(**intervention),
                MotherDecision(
                    decision["status"],
                    decision["option"],
                    decision["reason"],
                    tuple(decision["evidence_ids"]),
                    tuple(tuple(pair) for pair in decision["gaps"]),
                    tuple(tuple(pair) for pair in decision["conflicts"]),
                ),
            )
            # Reject unknown fields, alternate encodings and changed computed
            # fields rather than normalizing away evidence of tampering.
            if _hash(payload) != _hash(report.as_dict()):
                raise ValueError("report fields mismatch")
            return report
        except (TypeError, ValueError, KeyError, AttributeError) as exc:
            raise ValueError("invalid mother report") from exc


MotherPlanner = Callable[[MotherTask, tuple[str, ...], int], MotherPlan]
ChildWorker = Callable[[ChildContext, int], ChildResult]
MotherVerifier = Callable[[MotherTask, MotherClaim], bool | None]
MotherControl = Callable[[MotherControlContext], MotherIntervention]


def _validate_task(task: MotherTask, cfg: MotherConfig) -> dict[str, MotherSource]:
    if (
        not isinstance(task, MotherTask)
        or not _nonempty(task.question, limit=cfg.max_task_chars)
        or not _unique(task.options)
        or len(task.options) > cfg.max_options
        or not _unique(task.criteria)
        or len(task.criteria) > cfg.max_criteria
        or not isinstance(task.sources, tuple)
        or len(task.sources) > cfg.max_sources
    ):
        raise ValueError("invalid or oversized decision task")
    sources: dict[str, MotherSource] = {}
    total = 0
    for source in task.sources:
        if (
            not isinstance(source, MotherSource)
            or not _nonempty(source.id)
            or source.id in sources
            or type(source.text) is not str
        ):
            raise ValueError("invalid or duplicate source")
        sources[source.id] = source
        total += len(source.text)
        if total > cfg.max_source_chars:
            raise ValueError("source character budget exceeded")
    return sources


def _validate_registry(
    workers: Mapping[str, ChildWorker],
    sources: Mapping[str, MotherSource],
    permissions: Mapping[str, Sequence[str]] | None,
) -> dict[str, tuple[str, ...]]:
    if not all(_nonempty(agent) and callable(worker) for agent, worker in workers.items()):
        raise ValueError("invalid child registry")
    if len(workers) < 2 or len({id(worker) for worker in workers.values()}) != len(workers):
        raise ValueError("mother route requires distinct registered child workers")
    if permissions is not None and set(permissions) != set(workers):
        raise ValueError("permissions must explicitly cover all registered workers")
    out = {}
    for agent in sorted(workers):
        if permissions is not None and isinstance(permissions[agent], (str, bytes)):
            raise ValueError("permissions must be a sequence of source IDs")
        scope = tuple(sources) if permissions is None else tuple(permissions[agent])
        if not _unique(scope, allow_empty=True) or not set(scope) <= set(sources):
            raise ValueError("invalid worker source permission")
        out[agent] = scope
    return out


def _ordered_plan(
    task: MotherTask,
    plan: MotherPlan,
    permissions: Mapping[str, tuple[str, ...]],
    cfg: MotherConfig,
) -> tuple[ChildAssignment, ...]:
    if (
        not isinstance(plan, MotherPlan)
        or not isinstance(plan.assignments, tuple)
        or not 2 <= len(plan.assignments) <= cfg.max_tasks
    ):
        raise ValueError("invalid plan size")
    assignments: dict[str, ChildAssignment] = {}
    agents: set[str] = set()
    scopes: set[tuple[frozenset[str], frozenset[str], frozenset[str]]] = set()
    for a in plan.assignments:
        if (
            not isinstance(a, ChildAssignment)
            or not _nonempty(a.id)
            or a.id in assignments
            or not _nonempty(a.agent_id)
            or a.agent_id not in permissions
            or not _unique(a.options)
            or not set(a.options) <= set(task.options)
            or not _unique(a.criteria)
            or not set(a.criteria) <= set(task.criteria)
            or not _unique(a.source_ids, allow_empty=True)
            or not set(a.source_ids) <= set(permissions[a.agent_id])
            or not _unique(a.depends_on, allow_empty=True)
        ):
            raise ValueError("invalid, duplicate, or out-of-scope child assignment")
        assignments[a.id] = a
        agents.add(a.agent_id)
        scopes.add((frozenset(a.options), frozenset(a.criteria), frozenset(a.source_ids)))
    if len(agents) < 2 or len(scopes) < 2:
        raise ValueError("a mother plan must decompose scopes and use at least two independent agent identities")
    for a in plan.assignments:
        if a.id in a.depends_on or not set(a.depends_on) <= set(assignments):
            raise ValueError("missing or self-dependency")
    if (native := dispatch("schedule", plan.assignments)) is not None:
        return native
    done: set[str] = set()
    order: list[ChildAssignment] = []
    while len(order) < len(assignments):
        ready = [a for a in plan.assignments if a.id not in done and set(a.depends_on) <= done]
        if not ready:
            raise ValueError("cyclic dependency")
        # Stable declared order across equally ready assignments.
        order.extend(ready)
        done.update(a.id for a in ready)
    compare_schedule(plan.assignments, order)
    return tuple(order)


def _usage(value: object) -> int | None:
    return value if type(value) is int and value >= 0 else None


def _review_claim(
    task: MotherTask,
    a: ChildAssignment,
    claim: MotherClaim,
    sources: Mapping[str, MotherSource],
    cfg: MotherConfig,
    verifier: MotherVerifier,
) -> ReviewedClaim:
    # Cap/validate all untrusted fields *before* recording or invoking verifier.
    if (
        not isinstance(claim, MotherClaim)
        or not _nonempty(claim.option)
        or not _nonempty(claim.criterion)
        or type(claim.stance) is not str
        or claim.stance not in ("support", "refute")
        or not _nonempty(claim.source_id)
        or not _nonempty(claim.quote, limit=cfg.max_quote_chars)
    ):
        raise ValueError("malformed claim")
    if claim.option not in a.options or claim.criterion not in a.criteria or claim.source_id not in a.source_ids:
        # Store no attempted quote from a foreign source.
        raise ValueError("claim outside assignment scope")
    if claim.quote not in sources[claim.source_id].text:
        return ReviewedClaim(claim, "rejected", "quote_not_in_source", a.id, a.agent_id)
    try:
        verdict = verifier(task, claim)
    except Exception:
        return ReviewedClaim(claim, "unresolved", "verifier_failed", a.id, a.agent_id)
    if verdict is True:
        return ReviewedClaim(claim, "accepted", "verified", a.id, a.agent_id)
    if verdict is False:
        return ReviewedClaim(claim, "rejected", "verification_rejected", a.id, a.agent_id)
    return ReviewedClaim(claim, "unresolved", "verification_inconclusive", a.id, a.agent_id)


def _aggregate(task: MotherTask, evidence: Sequence[ReviewedClaim]) -> MotherDecision:
    accepted = [entry for entry in evidence if entry.verdict == "accepted"]
    return mother_result(task, accepted, _reference_aggregate)


def _reference_aggregate(task: MotherTask, accepted: Sequence[ReviewedClaim]) -> MotherDecision:
    states: dict[tuple[str, str], set[Stance]] = {}
    for entry in accepted:
        claim = entry.claim
        states.setdefault((claim.option, claim.criterion), set()).add(claim.stance)
    gaps = tuple((o, c) for o in task.options for c in task.criteria if not states.get((o, c)))
    conflicts = tuple(
        (o, c) for o in task.options for c in task.criteria if states.get((o, c)) == {"support", "refute"}
    )
    refs = tuple(dict.fromkeys(entry.id for entry in accepted))
    if conflicts:
        return MotherDecision("abstained", None, "conflicting_evidence", refs, gaps, conflicts)
    ruled_out = {o for o in task.options if any("refute" in states.get((o, c), ()) for c in task.criteria)}
    complete = [o for o in task.options if all(states.get((o, c)) == {"support"} for c in task.criteria)]
    if len(complete) == 1 and len(ruled_out) == len(task.options) - 1:
        # Credit a new source relation once, even when multiple children
        # cite it, vary the quote, or use a different ID for identical
        # source text. Otherwise a single child could establish the entire
        # decision and a second child merely echo it to fake decomposition.
        sources = {source.id: source.text for source in task.sources}
        first_contributor: dict[tuple[str, str, str, str], str] = {}
        for e in accepted:
            claim = e.claim
            key = (claim.option, claim.criterion, claim.stance, sources[claim.source_id])
            first_contributor.setdefault(key, e.agent_id)
        contributing = set(first_contributor.values())
        if len(contributing) < 2:
            return MotherDecision("abstained", None, "insufficient_child_evidence", refs, gaps)
        return MotherDecision("decided", complete[0], "unique_verified_option", refs, gaps)
    reason = (
        "multiple_supported_options"
        if len(complete) > 1
        else "all_options_refuted"
        if len(ruled_out) == len(task.options)
        else "evidence_gap"
    )
    return MotherDecision("abstained", None, reason, refs, gaps)


def _valid_control(intervention: object, task: MotherTask) -> bool:
    return (
        isinstance(intervention, MotherIntervention)
        and intervention.action in ("continue", "veto", "takeover", "override")
        and (
            (intervention.action == "override" and intervention.option in task.options)
            or (intervention.action != "override" and intervention.option is None)
        )
        and (
            (
                intervention.action == "continue"
                and type(intervention.reason) is str
                and len(intervention.reason) <= 1000
            )
            or (intervention.action != "continue" and _nonempty(intervention.reason, limit=1000))
        )
    )


def _decision_for_stop(
    task: MotherTask,
    evidence: Sequence[ReviewedClaim],
    stop: str,
    intervention: MotherIntervention | None,
) -> MotherDecision:
    computed = _aggregate(task, evidence)
    if intervention is not None:
        status = {"veto": "vetoed", "takeover": "takeover", "override": "human_override"}[intervention.action]
        return MotherDecision(
            status, intervention.option, intervention.reason, computed.evidence_ids, computed.gaps, computed.conflicts
        )
    if stop == "completed":
        return computed
    return MotherDecision("abstained", None, stop, computed.evidence_ids, computed.gaps, computed.conflicts)


def run_mother(
    task: MotherTask,
    planner: MotherPlanner,
    workers: Mapping[str, ChildWorker],
    verifier: MotherVerifier,
    *,
    config: MotherConfig | None = None,
    control: MotherControl | None = None,
    agent_source_ids: Mapping[str, Sequence[str]] | None = None,
    log: EventLog | None = None,
) -> MotherReport:
    """Plan, dispatch scoped child tasks and directly decide. No human required.

    All criteria are hard requirements; one option is chosen only when every
    criterion for it is supported and every competing option is independently
    refuted on at least one criterion. A literal quote alone does not verify
    entailment: the independent verifier must attest support/refutation.
    The verifier is a trusted local check, not an unmetered model call. A
    decision also requires separate scoped assignments and verified evidence
    contributions from at least two registered children.
    """
    cfg = config or MotherConfig()
    sources = _validate_task(task, cfg)
    registry = dict(workers)
    permissions = _validate_registry(registry, sources, agent_source_ids)
    if not callable(planner) or not callable(verifier):
        raise ValueError("planner and independent verifier are required")
    if planner is verifier or any(verifier is w for w in registry.values()):
        raise ValueError("the host verifier must not be the planner or child callable")

    attempts: list[MotherAttempt] = []
    completed: dict[str, tuple[ReviewedClaim, ...]] = {}
    plan_called = False
    plan_usage: int | None = None
    plan: MotherPlan | None = None
    spent = 0
    intervention: MotherIntervention | None = None

    def evidence() -> tuple[ReviewedClaim, ...]:
        return tuple(entry for entries in completed.values() for entry in entries)

    def finish(stop: str) -> MotherReport:
        result = MotherReport(
            task.digest,
            cfg,
            tuple(sorted(registry)),
            tuple(permissions.items()),
            plan_called,
            plan,
            plan_usage,
            tuple(attempts),
            stop,
            intervention,
            _decision_for_stop(task, evidence(), stop, intervention),
        )
        if log is not None:
            # No source/quote text in the hash-chain by default. Keep the
            # complete report explicitly if offline evidence replay is needed.
            log.append(
                "mother.decision",
                {
                    "task_digest": result.task_digest,
                    "report_digest": _hash(result.as_dict()),
                    "decision_status": result.decision.status,
                    "stop_reason": stop,
                    "calls": result.calls,
                    "spent_tokens": result.spent_tokens,
                },
            )
        compare_replay(result)
        return result

    def inspect(
        stage: Literal["before_plan", "before_child", "before_decision"],
        assignment: ChildAssignment | None = None,
    ) -> str | None:
        nonlocal intervention
        if control is None:
            return None
        try:
            proposal = _aggregate(task, evidence()) if stage == "before_decision" else None
            action = control(
                MotherControlContext(
                    stage,
                    assignment.id if assignment else None,
                    spent,
                    int(plan_called) + len(attempts),
                    proposal,
                    assignment,
                    evidence(),
                )
            )
        except Exception:
            return "control_failed"
        if not _valid_control(action, task):
            return "invalid_control"
        if action.action != "continue":
            intervention = action
            return "human_intervention"
        return None

    if (stop := inspect("before_plan")) is not None:
        return finish(stop)
    plan_called = True
    try:
        proposed_plan = planner(task, tuple(sorted(registry)), cfg.max_tokens)
    except Exception:
        return finish("planner_failed")
    plan_usage = _usage(proposed_plan.used_tokens) if isinstance(proposed_plan, MotherPlan) else None
    if plan_usage is None:
        return finish("unknown_usage")
    spent += plan_usage
    if spent > cfg.max_tokens:
        return finish("token_budget")
    try:
        order = _ordered_plan(task, proposed_plan, permissions, cfg)
    except ValueError:
        return finish("invalid_plan")
    plan = proposed_plan

    for a in order:
        # Topological order ensures dependencies have completed. All failure
        # paths terminate before invoking another task.
        for attempt_index in range(cfg.max_retries + 1):
            if (stop := inspect("before_child", a)) is not None:
                return finish(stop)
            if 1 + len(attempts) >= cfg.max_calls:
                return finish("call_budget")
            if spent >= cfg.max_tokens and cfg.max_tokens > 0:
                return finish("token_budget")
            deps = tuple(
                e
                for d in a.depends_on
                for e in completed[d]
                if e.verdict == "accepted"
                and e.claim.source_id in a.source_ids
                and e.claim.option in a.options
                and e.claim.criterion in a.criteria
            )
            context = ChildContext(a, task.question, tuple(sources[s] for s in a.source_ids), deps)
            try:
                result = registry[a.agent_id](context, cfg.max_tokens - spent)
            except Exception:
                attempts.append(MotherAttempt(a.id, a.agent_id, None, "error"))
                return finish("child_failed_unknown_usage")
            used = _usage(result.used_tokens) if isinstance(result, ChildResult) else None
            if used is None:
                attempts.append(MotherAttempt(a.id, a.agent_id, None, "unknown_usage"))
                return finish("unknown_usage")
            spent += used
            if spent > cfg.max_tokens:
                attempts.append(MotherAttempt(a.id, a.agent_id, used, "over_budget"))
                return finish("token_budget")
            if (
                not isinstance(result.claims, tuple)
                or len(result.claims) > cfg.max_claims_per_task
                or type(result.retryable) is not bool
                or (result.retryable and result.claims)
            ):
                attempts.append(MotherAttempt(a.id, a.agent_id, used, "malformed"))
                return finish("invalid_child_result")
            if result.retryable:
                attempts.append(MotherAttempt(a.id, a.agent_id, used, "retry"))
                if attempt_index == cfg.max_retries:
                    return finish("retry_limit")
                continue
            try:
                reviews = tuple(_review_claim(task, a, c, sources, cfg, verifier) for c in result.claims)
            except ValueError:
                attempts.append(MotherAttempt(a.id, a.agent_id, used, "malformed"))
                return finish("invalid_child_result")
            # Exact repeats do not constitute independent evidence.
            reviews = tuple(dict.fromkeys(reviews))
            attempts.append(MotherAttempt(a.id, a.agent_id, used, "complete", reviews))
            completed[a.id] = reviews
            break
    if (stop := inspect("before_decision")) is not None:
        return finish(stop)
    return finish("completed")


def verify_mother_report(
    task: MotherTask,
    report: MotherReport,
    *,
    verifier: MotherVerifier | None = None,
) -> bool:
    """Check a report's plan, chronology, scopes, budget and deterministic decision.

    Without the optional independent semantic verifier this is structural replay,
    not proof that recorded verifier verdicts are correct. Rechecking with that
    verifier costs whatever the caller's verifier implementation costs.
    """
    try:
        sources = _validate_task(task, report.config)
        if (
            task.digest != report.task_digest
            or not _unique(report.workers)
            or len(report.workers) < 2
            or type(report.plan_called) is not bool
        ):
            return False
        permissions = dict(report.permissions)
        if tuple(permissions) != tuple(sorted(report.workers)) or len(permissions) != len(report.permissions):
            return False
        if any(
            not _unique(scope, allow_empty=True) or not set(scope) <= set(sources) for scope in permissions.values()
        ):
            return False
        if report.intervention is not None and (
            not _valid_control(report.intervention, task)
            or report.intervention.action == "continue"
            or report.stop_reason != "human_intervention"
        ):
            return False
        if report.intervention is None and report.stop_reason == "human_intervention":
            return False
        if not report.plan_called:
            return (
                report.plan is None
                and report.planner_usage is None
                and not report.attempts
                and report.stop_reason in ("invalid_control", "control_failed", "human_intervention")
                and report.decision == _decision_for_stop(task, (), report.stop_reason, report.intervention)
            )
        plan_usage = report.planner_usage
        if report.plan is None:
            valid_stop = (plan_usage is None and report.stop_reason in ("planner_failed", "unknown_usage")) or (
                _usage(plan_usage) is not None
                and (
                    (plan_usage > report.config.max_tokens and report.stop_reason == "token_budget")
                    or (plan_usage <= report.config.max_tokens and report.stop_reason == "invalid_plan")
                )
            )
            return bool(
                valid_stop
                and not report.attempts
                and report.intervention is None
                and report.decision == _decision_for_stop(task, (), report.stop_reason, None)
            )
        cfg = report.config
        if (
            _usage(plan_usage) is None
            or plan_usage != report.plan.used_tokens
            or plan_usage > cfg.max_tokens
            or report.calls > cfg.max_calls
        ):
            return False
        order = _ordered_plan(task, report.plan, permissions, cfg)
        completed: set[str] = set()
        evidence: list[ReviewedClaim] = []
        index = 0
        retries = 0
        spent = plan_usage
        terminal: str | None = None
        for attempt in report.attempts:
            if terminal is not None or index >= len(order) or (spent >= cfg.max_tokens and cfg.max_tokens > 0):
                return False
            a = order[index]
            if attempt.assignment_id != a.id or attempt.agent_id != a.agent_id or not set(a.depends_on) <= completed:
                return False
            used = attempt.used_tokens
            if used is None:
                terminal = {"error": "child_failed_unknown_usage", "unknown_usage": "unknown_usage"}.get(attempt.status)
                if terminal is None or attempt.evidence:
                    return False
                continue
            if _usage(used) is None:
                return False
            spent += used
            if spent > cfg.max_tokens:
                if attempt.status != "over_budget" or attempt.evidence:
                    return False
                terminal = "token_budget"
                continue
            if attempt.status == "retry":
                if attempt.evidence or retries > cfg.max_retries:
                    return False
                retries += 1
                if retries > cfg.max_retries:
                    terminal = "retry_limit"
                continue
            if attempt.status == "malformed" and not attempt.evidence:
                terminal = "invalid_child_result"
                continue
            if (
                attempt.status != "complete"
                or len(attempt.evidence) > cfg.max_claims_per_task
                or len(set(attempt.evidence)) != len(attempt.evidence)
            ):
                return False
            for reviewed in attempt.evidence:
                # Reconstruct expected structural verdict; use recorded
                # semantic verdict only when no new verifier was supplied.
                accepted = {
                    "verified": True,
                    "verification_rejected": False,
                    "verification_inconclusive": None,
                    "verifier_failed": None,
                    "quote_not_in_source": None,
                }
                if reviewed.reason not in accepted:
                    return False
                verdict = accepted[reviewed.reason]
                checker = verifier or (lambda _task, _claim, value=verdict: value)
                rechecked = _review_claim(task, a, reviewed.claim, sources, cfg, checker)
                if reviewed.reason == "verifier_failed" and verifier is None:
                    if rechecked.reason != "verification_inconclusive":
                        return False
                    rechecked = ReviewedClaim(
                        rechecked.claim,
                        rechecked.verdict,
                        "verifier_failed",
                        rechecked.assignment_id,
                        rechecked.agent_id,
                    )
                if rechecked != reviewed:
                    return False
                evidence.append(reviewed)
            completed.add(a.id)
            index += 1
            retries = 0
        if terminal is not None:
            valid_stop = report.stop_reason == terminal and report.intervention is None
        elif report.stop_reason == "completed":
            valid_stop = index == len(order)
        elif report.stop_reason == "call_budget":
            valid_stop = index < len(order) and report.calls >= cfg.max_calls
        elif report.stop_reason == "token_budget":
            valid_stop = index < len(order) and spent >= cfg.max_tokens and cfg.max_tokens > 0
        else:
            valid_stop = report.stop_reason in ("human_intervention", "invalid_control", "control_failed")
        return bool(
            valid_stop
            and report.decision == _decision_for_stop(task, evidence, report.stop_reason, report.intervention)
        )
    except (TypeError, ValueError, AttributeError, KeyError):
        return False


def verify_mother_log(log: EventLog, report: MotherReport) -> bool:
    """Verify hash-chain integrity and that this report has a matching receipt."""
    try:
        log.verify()
    except LogTampered:
        return False
    digest = _hash(report.as_dict())
    return any(
        e.type == "mother.decision"
        and e.payload.get("task_digest") == report.task_digest
        and e.payload.get("report_digest") == digest
        for e in log.entries
    )


__all__ = [
    "ChildAssignment",
    "ChildContext",
    "ChildResult",
    "ChildWorker",
    "MotherAttempt",
    "MotherClaim",
    "MotherConfig",
    "MotherControl",
    "MotherControlContext",
    "MotherDecision",
    "MotherIntervention",
    "MotherPlan",
    "MotherPlanner",
    "MotherReport",
    "MotherSource",
    "MotherTask",
    "MotherVerifier",
    "ReviewedClaim",
    "run_mother",
    "verify_mother_log",
    "verify_mother_report",
]
