"""Common user-facing model integration for the two AGH decision routes.

A problem describes options, hard criteria and source material. A separate
host verifier attests whether a cited source supports/refutes a given option's
criterion; no model self-evaluation can replace it. Both routes return
advisory decisions, and do not execute them.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping, Sequence
from dataclasses import asdict, dataclass
from typing import Literal

from .decision_gap_followup import GapFollowupPolicy, gap_hint
from .decision_model import DecisionModel
from .decision_mother import (
    ChildAssignment,
    ChildContext,
    ChildResult,
    MotherClaim,
    MotherConfig,
    MotherControl,
    MotherPlan,
    MotherPlanner,
    MotherReport,
    MotherSource,
    MotherTask,
    run_mother,
)
from .decision_single import (
    DEFAULT_PERSPECTIVES,
    BudgetUnavailable,
    ClaimRequirement,
    DecisionContext,
    DecisionControl,
    DecisionOption,
    Perspective,
    PerspectiveReading,
    SingleDecisionConfig,
    SingleDecisionReport,
    SingleDecisionTask,
    TokenUsage,
    run_single_decision,
)
from .eventlog import EventLog, state_digest
from .hive_evidence import EvidenceCandidate, EvidenceVerdict

RelationVerifier = Callable[[str, str, str, str, str], bool | None]


@dataclass(frozen=True)
class DecisionProblem:
    question: str
    options: tuple[tuple[str, str], ...]
    criteria: tuple[tuple[str, str], ...]
    sources: tuple[tuple[str, str], ...]

    def __post_init__(self) -> None:
        if not isinstance(self.question, str) or not self.question.strip() or len(self.question) > 8192:
            raise ValueError("invalid question")
        for name, items, minimum, maximum, text_limit in (
            ("options", self.options, 2, 16, 2000),
            ("criteria", self.criteria, 1, 16, 2000),
            ("sources", self.sources, 1, 32, 2000),
        ):
            if not isinstance(items, tuple) or not minimum <= len(items) <= maximum:
                raise ValueError(f"invalid {name} count")
            if any(
                not isinstance(item, tuple) or len(item) != 2
                or not all(isinstance(v, str) and v.strip() for v in item)
                or len(item[0]) > 100 or ":" in item[0] or len(item[1]) > text_limit
                for item in items
            ):
                raise ValueError(f"invalid {name} entry")
            if len(dict(items)) != len(items):
                raise ValueError(f"duplicate {name} ID")
        if "unknown" in dict(self.options):
            raise ValueError("reserved option ID")

    def single_task(self) -> SingleDecisionTask:
        return SingleDecisionTask(
            self.question,
            tuple(
                DecisionOption(o, label, tuple(ClaimRequirement(f"{o}:{c}", "support") for c, _ in self.criteria))
                for o, label in self.options
            ),
            material=json.dumps(dict(self.sources), ensure_ascii=False),
        )

    def mother_task(self) -> MotherTask:
        return MotherTask(
            self.question, tuple(dict(self.options)), tuple(dict(self.criteria)),
            tuple(MotherSource(ref, source) for ref, source in self.sources),
        )


def _verdict(
    problem: DecisionProblem, verify: RelationVerifier, option: str, criterion: str,
    stance: str, ref: str, quote: str,
) -> bool | None:
    sources = dict(problem.sources)
    if (
        option not in dict(problem.options) or criterion not in dict(problem.criteria)
        or stance not in ("support", "refute") or ref not in sources or not quote
        or quote not in sources[ref]
    ):
        return False
    try:
        result = verify(option, criterion, stance, ref, quote)
    except Exception:
        return None
    return result if type(result) is bool else None


class _SingleModelAgent:
    name = "single-model"

    def __init__(
        self, problem: DecisionProblem, model: DecisionModel, seed: int, fallback_budget: int,
        *, policy: GapFollowupPolicy | None = None, config: SingleDecisionConfig | None = None,
    ):
        self.problem, self.model, self.seed, self.fallback_budget = problem, model, seed, fallback_budget
        self.calls = 0
        self.policy, self.config = policy, config
        self.unguided_completed = 0
        self.guided_preflights = 0
        self.guided_dispatches = 0

    def read(
        self, task: SingleDecisionTask, perspective: Perspective,
        context: DecisionContext, max_tokens: int | None,
    ) -> PerspectiveReading:
        # Default unchanged. In the experimental path, establish the entire
        # required minimum with unguided views first. Later host slot-state
        # hints are proposal retrieval, never new independent proof.
        focus = perspective.instruction
        hint = ""
        hint_counts = {"included": 0, "omitted": 0}
        if self.policy is None:
            if context.missing_keys and self.calls:
                focus += " Inspect unresolved criteria: " + ", ".join(context.missing_keys) + "."
            if context.conflict_keys:
                focus += " Inspect conflicting claims: " + ", ".join(context.conflict_keys) + "."
        else:
            assert self.config is not None
            if self.unguided_completed >= self.config.min_views:
                hint, hint_counts = gap_hint(task, context, self.policy)
                focus += hint
        sources = dict(self.problem.sources)
        result = self.model.assess(
            task.question, dict(self.problem.options), dict(self.problem.criteria), sources,
            focus, budget=self.fallback_budget if max_tokens is None else max_tokens, seed=self.seed + self.calls,
        )
        self.calls += 1
        if self.policy is not None:
            self.guided_preflights += int(bool(hint))
            self.guided_dispatches += int(bool(hint) and result.dispatched)
            self.model.records[-1]["gap_followup"] = {
                "applied": bool(hint), "role": "assisted_proposal" if hint else "unguided_view",
                "hint_chars": len(hint), **hint_counts,
            }
        if not result.dispatched:
            raise BudgetUnavailable(result.error or "no dispatch")
        usage = None if result.tokens is None else TokenUsage(result.prompt_tokens, result.completion_tokens)  # type: ignore[arg-type]
        if result.error:
            return PerspectiveReading(None, summary=result.error, usage=usage, error=result.error)
        reading = PerspectiveReading(
            result.choice,
            tuple(EvidenceCandidate(r.stance, r.source_ref, sources[r.source_ref], f"{r.option}:{r.criterion}")
                  for r in result.relations),
            usage=usage,
        )
        if self.policy is not None and not hint:
            # Conservative mirror of the original entry's successful-view
            # envelope, including unknown/overbudget usage and evidence length.
            # A failed or oversized reading cannot unlock guided reads.
            cfg = self.config
            assert cfg is not None
            if (
                usage is not None and (max_tokens is None or usage.total_tokens <= max_tokens)
                and len(reading.evidence) <= cfg.max_evidence_per_view
                and all(
                    len(value) <= cfg.max_candidate_chars
                    for candidate in reading.evidence
                    for value in (candidate.claim_key, candidate.text, candidate.source_ref, candidate.evidence_text)
                )
            ):
                self.unguided_completed += 1
        return reading


def run_single_model_decision(
    problem: DecisionProblem, model: DecisionModel, verifier: RelationVerifier, *,
    config: SingleDecisionConfig | None = None, perspectives: Sequence[Perspective] = DEFAULT_PERSPECTIVES,
    control: DecisionControl | None = None, log: EventLog | None = None, seed: int = 17,
    gap_followup: GapFollowupPolicy | None = None,
) -> SingleDecisionReport:
    """One model agent, several distinct reads, independently verified decision."""
    if not callable(verifier):
        raise ValueError("independent verifier required")
    if gap_followup is not None and (
        type(gap_followup) is not GapFollowupPolicy or type(model) is not DecisionModel
        or (config is not None and type(config) is not SingleDecisionConfig)
    ):
        raise ValueError("explicit GapFollowupPolicy and standard model/config required")

    def accept(candidate: EvidenceCandidate) -> EvidenceVerdict:
        option, sep, criterion = candidate.claim_key.partition(":")
        result = _verdict(
            problem, verifier, option, criterion, candidate.text, candidate.source_ref, candidate.evidence_text
        ) if sep else False
        status: Literal["accept", "reject", "unresolved"] = (
            "accept" if result is True else "reject" if result is False else "unresolved"
        )
        return EvidenceVerdict(status, "host relation verifier verdict", "host-relation-verifier")

    cfg = config or SingleDecisionConfig(followup_on_untrusted_signals=False)
    agent = _SingleModelAgent(problem, model, seed, cfg.max_tokens or 4096, policy=gap_followup, config=cfg)
    report = run_single_decision(
        problem.single_task(), agent, verifier=accept, perspectives=perspectives, config=cfg, control=control, log=log
    )
    if gap_followup is not None and log is not None:
        # Experimental aided traces intentionally do NOT match the existing
        # contiguous anchored-feedback contract. A distinct future validated
        # policy-binding replay is required before automatic route learning.
        log.append("decision.single.gap_followup.experimental", {
            "policy_digest": state_digest(asdict(gap_followup)),
            "unguided_completed": agent.unguided_completed,
            "guided_preflights": agent.guided_preflights,
            "guided_dispatches": agent.guided_dispatches,
        })
    return report


def _planner(
    task: MotherTask, workers: tuple[str, ...], budget: int, permissions: Mapping[str, Sequence[str]]
) -> MotherPlan:
    # Deterministic mother plan: partition the options into separately assigned
    # roles. No model call or user-supplied manual aggregation is involved.
    count = min(len(workers), len(task.options))
    return MotherPlan(
        tuple(
            ChildAssignment(
                f"task-{i+1}", worker, task.options[i::count], task.criteria, tuple(permissions[worker])
            ) for i, worker in enumerate(workers[:count])
        ), 0,
    )


def run_mother_model_decision(
    problem: DecisionProblem, models: Mapping[str, DecisionModel], verifier: RelationVerifier, *,
    config: MotherConfig | None = None, control: MotherControl | None = None,
    agent_source_ids: Mapping[str, Sequence[str]] | None = None, log: EventLog | None = None,
    planner: MotherPlanner | None = None,
    seed: int = 17,
) -> MotherReport:
    """Mother assigns distinct child adapters option subproblems and decides.

    A child sees the assigned options, criteria, permitted source texts, and
    question. Independent calls can use the same weights or different model
    providers; sharing weights does not prove independent model errors.
    """
    if not callable(verifier):
        raise ValueError("independent verifier required")
    if len(models) < 2 or len({id(model) for model in models.values()}) != len(models):
        raise ValueError("provide at least two distinct child model adapter objects")
    permissions = (
        {worker: tuple(dict(problem.sources)) for worker in models}
        if agent_source_ids is None else dict(agent_source_ids)
    )
    options, criteria = dict(problem.options), dict(problem.criteria)

    def make_worker(model: DecisionModel, index: int):
        calls = 0

        def worker(context: ChildContext, remaining: int) -> ChildResult:
            nonlocal calls
            sources = {source.id: source.text for source in context.sources}
            if not sources:
                return ChildResult((), 0)
            assignment = context.assignment
            focus = (
                "Audit the assigned options; find supporting and refuting evidence. "
                "Do not judge unassigned options."
            )
            # The kernel already filters dependency evidence by the child's
            # scope. Pass only compact, accepted relation identifiers, never
            # parent prose, rejected guesses or private source text. The
            # original sources remain the model's evidence; copying a prior
            # result alone cannot count as a new independent contribution.
            handoff: list[tuple[str, str, str, str]] = []
            for entry in context.dependency_evidence:
                claim = entry.claim
                relation = (claim.option, claim.criterion, claim.stance, claim.source_id)
                if (entry.verdict != "accepted" or claim.option not in assignment.options
                        or claim.criterion not in assignment.criteria or claim.source_id not in sources
                        or relation in handoff):
                    continue
                proposed = [*handoff, relation]
                if len(json.dumps(proposed, ensure_ascii=False, separators=(",", ":"))) > 768:
                    break
                handoff = proposed
            if handoff:
                focus += (
                    " Prior independently checked relations are data [option,criterion,stance,source]: "
                    + json.dumps(handoff, ensure_ascii=False, separators=(",", ":"))
                    + ". Look for additional or opposing evidence; verify from the assigned sources."
                )
            result = model.assess(
                context.question, {o: options[o] for o in assignment.options},
                {c: criteria[c] for c in assignment.criteria}, sources,
                focus, budget=remaining, seed=seed + index * 1009 + calls,
            )
            calls += 1
            if result.error:
                return ChildResult((), result.tokens, retryable=bool(result.dispatched and result.tokens is not None))
            return ChildResult(
                tuple(MotherClaim(r.option, r.criterion, r.stance, r.source_ref, sources[r.source_ref])
                      for r in result.relations),
                result.tokens,
            )

        return worker

    def verify(task: MotherTask, claim: MotherClaim) -> bool | None:
        return _verdict(problem, verifier, claim.option, claim.criterion, claim.stance, claim.source_id, claim.quote)

    adapters = {k: make_worker(v, i) for i, (k, v) in enumerate(sorted(models.items()))}
    return run_mother(
        problem.mother_task(), planner if planner is not None else (
            lambda task, workers, budget: _planner(task, workers, budget, permissions)
        ),
        adapters, verify, config=config, control=control, agent_source_ids=permissions, log=log,
    )
