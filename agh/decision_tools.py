"""Zero-model-token routes for decisions with executable source verifiers.

The host provides a *bounded, independent, deterministic* relation verifier
(e.g. checks a captured structured tool result). Workers request facts within
their assigned scope; they cannot widen permissions or invent evidence.
Neither route assumes a model vote establishes truth. The user may attach
model readers instead for natural-language tasks (agh.decision).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

from .decision import DecisionProblem, RelationVerifier, _planner, _verdict
from .decision_mother import (
    ChildContext,
    ChildResult,
    MotherClaim,
    MotherConfig,
    MotherControl,
    MotherReport,
    run_mother,
)
from .decision_single import (
    DecisionContext,
    DecisionControl,
    Perspective,
    PerspectiveReading,
    SingleDecisionConfig,
    SingleDecisionReport,
    SingleDecisionTask,
    TokenUsage,
    run_single_decision,
)
from .eventlog import EventLog
from .hive_evidence import EvidenceCandidate, EvidenceVerdict

TOOL_VIEWS = (
    Perspective("support", "Find source-verified support for each required proposition."),
    Perspective("refute", "Independently look for source-verified refutations and contradictions."),
)


@dataclass
class _ProbeMeter:
    problem: DecisionProblem
    verifier: RelationVerifier
    max_probes: int
    queries: int = 0
    rechecks: int = 0
    unresolved_keys: set[str] = field(default_factory=set)
    checked: dict[str, int] = field(default_factory=dict)
    stances: dict[str, set[str]] = field(default_factory=dict)

    def probe(self, o: str, c: str, stance: str, ref: str, source: str) -> bool | None:
        if self.queries >= self.max_probes:
            self.unresolved_keys.add(f"{o}:{c}")
            return None
        self.queries += 1
        value = _verdict(self.problem, self.verifier, o, c, stance, ref, source)
        key = f"{o}:{c}"
        if value is None:
            self.unresolved_keys.add(key)
        else:
            self.checked[key] = self.checked.get(key, 0) + 1
            if value:
                self.stances.setdefault(key, set()).add(stance)
        return value

    def check(self, o: str, c: str, stance: str, ref: str, source: str) -> bool | None:
        self.rechecks += 1
        result = _verdict(self.problem, self.verifier, o, c, stance, ref, source)
        if result is not True:
            self.unresolved_keys.add(f"{o}:{c}")
        return result


@dataclass(frozen=True)
class ToolDecisionReport:
    route: str
    decision: SingleDecisionReport | MotherReport
    probe_calls: int
    independent_rechecks: int
    expected_probes: int
    coverage_complete: bool
    unresolved_keys: tuple[str, ...]
    missing_keys: tuple[str, ...]
    conflict_keys: tuple[str, ...]
    # This API can only report zero MODEL tokens for a truly non-model
    # verifier. Host is responsible for external tool/verifier costs.

    @property
    def option_id(self) -> str | None:
        if not self.coverage_complete:
            return None
        if isinstance(self.decision, MotherReport):
            return self.decision.decision.option if self.decision.decision.status == "decided" else None
        return self.decision.option_id if self.decision.status == "decided" else None


def run_verified_tool_decision(
    problem: DecisionProblem, verifier: RelationVerifier, *,
    route: Literal["single", "mother"], max_probes: int = 256,
    single_control: DecisionControl | None = None, mother_control: MotherControl | None = None,
    log: EventLog | None = None,
) -> ToolDecisionReport:
    """Execute both routes using only a trusted structured tool verifier.

    Query budget counts the support/refute checks over all declared sources.
    Rechecks are separately metered and bounded by the accepted query count.
    Incomplete scans cannot independently confirm a decision.
    """
    if route not in ("single", "mother") or type(max_probes) is not int or max_probes < 0:
        raise ValueError("invalid route or probe budget")
    if not callable(verifier):
        raise ValueError("independent verifier required")
    if (route == "single" and mother_control is not None) or (route == "mother" and single_control is not None):
        raise ValueError("control belongs to a different route")
    expected = 2 * len(problem.options) * len(problem.criteria) * len(problem.sources)
    meter = _ProbeMeter(problem, verifier, max_probes)
    if route == "single":
        class ToolAgent:
            name = "structured-tool-single"

            def read(
                self, task: SingleDecisionTask, perspective: Perspective,
                context: DecisionContext, max_tokens: int | None,
            ) -> PerspectiveReading:
                candidates = []
                unresolved = False
                for o, _ in problem.options:
                    for c, _ in problem.criteria:
                        for ref, source in problem.sources:
                            value = meter.probe(o, c, perspective.name, ref, source)
                            if value is None:
                                unresolved = True
                            elif value:
                                candidates.append(EvidenceCandidate(perspective.name, ref, source, f"{o}:{c}"))
                if unresolved or len(candidates) > max_probes:
                    return PerspectiveReading(None, usage=TokenUsage(0, 0), error="incomplete source view")
                return PerspectiveReading(None, tuple(candidates), usage=TokenUsage(0, 0))

        def evidence_verifier(candidate):
            o, _, c = candidate.claim_key.partition(":")
            value = meter.check(o, c, candidate.text, candidate.source_ref, candidate.evidence_text)
            return EvidenceVerdict(
                "accept" if value is True else "reject" if value is False else "unresolved",
                "independently rechecked structured source",
                "structured-tool-verifier",
            )

        result = run_single_decision(
            problem.single_task(), ToolAgent(), verifier=evidence_verifier, perspectives=TOOL_VIEWS,
            config=SingleDecisionConfig(min_views=2, max_views=2, max_tokens=1,
                                        max_evidence_per_view=max(1, min(max_probes, 8192)),
                                        followup_on_untrusted_signals=False),
            control=single_control, log=log,
        )
    else:
        permissions = {name: tuple(dict(problem.sources)) for name in ("tool-child-a", "tool-child-b")}

        def make_worker():
            def worker(context: ChildContext, max_tokens: int) -> ChildResult:
                claims = []
                unresolved = False
                for o in context.assignment.options:
                    for c in context.assignment.criteria:
                        for source in context.sources:
                            for stance in ("support", "refute"):
                                value = meter.probe(o, c, stance, source.id, source.text)
                                if value is None:
                                    unresolved = True
                                elif value:
                                    claims.append(MotherClaim(o, c, stance, source.id, source.text))
                # This is a real known-zero-token failed tool attempt, not a
                # complete successful assignment; mother cannot decide on it.
                return ChildResult((), 0, retryable=True) if unresolved else ChildResult(tuple(claims), 0)

            return worker

        def claim_verifier(task, claim):
            return meter.check(claim.option, claim.criterion, claim.stance, claim.source_id, claim.quote)

        result = run_mother(
            problem.mother_task(), lambda task, agents, budget: _planner(task, agents, budget, permissions),
            {name: make_worker() for name in permissions}, claim_verifier,
            config=MotherConfig(max_tasks=2, max_calls=3, max_tokens=1, max_retries=0,
                                max_claims_per_task=max(1, min(max_probes, 8192))),
            control=mother_control, agent_source_ids=permissions, log=log,
        )
    keys = {f"{o}:{c}" for o, _ in problem.options for c, _ in problem.criteria}
    unresolved = meter.unresolved_keys | {
        key for key in keys if meter.checked.get(key, 0) != 2 * len(problem.sources)
    }
    complete = meter.queries == expected and not unresolved
    missing = tuple(sorted(key for key in keys - unresolved if not meter.stances.get(key)))
    conflicts = tuple(sorted(key for key in keys - unresolved if meter.stances.get(key) == {"support", "refute"}))
    return ToolDecisionReport(route, result, meter.queries, meter.rechecks, expected, complete,
                              tuple(sorted(unresolved)), missing, conflicts)
