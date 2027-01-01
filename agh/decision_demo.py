"""A zero-Token example of the new decision APIs with trusted structured records.

This deterministic demo is explicitly not a real model benchmark. The records
are fixture data; the verifier checks exact option/criterion/stance/reference.
"""

from __future__ import annotations

from .decision_mother import (
    ChildAssignment,
    ChildResult,
    MotherClaim,
    MotherIntervention,
    MotherPlan,
    MotherSource,
    MotherTask,
    run_mother,
    verify_mother_report,
)
from .decision_single import (
    ClaimRequirement,
    DecisionControl,
    DecisionOption,
    PerspectiveReading,
    SingleDecisionTask,
    TokenUsage,
    run_single_decision,
)
from .hive_evidence import EvidenceCandidate, EvidenceVerdict

RECORDS = {
    "restore-a": ("A", "restore", "support", "Restore drill A: passed."),
    "restore-b": ("B", "restore", "refute", "Restore drill B: failed."),
}


def demo(route: str, *, human_veto: bool = False) -> dict:
    if route == "single":
        task = SingleDecisionTask(
            "Choose a backup strategy that passed the restore drill.",
            tuple(DecisionOption(k, k, (ClaimRequirement(f"{k}:restore", "support"),)) for k in ("A", "B")),
        )

        class RuleAgent:
            name = "one-rule-agent"

            def read(self, task, perspective, context, max_tokens):
                ref = "restore-a" if perspective.name == "goal" else "restore-b"
                option, criterion, stance, text = RECORDS[ref]
                return PerspectiveReading(
                    "A", (EvidenceCandidate(stance, ref, text, f"{option}:{criterion}"),), usage=TokenUsage(0, 0)
                )

        def verify(candidate):
            record = RECORDS.get(candidate.source_ref)
            valid = record is not None and (
                candidate.claim_key, candidate.text, candidate.evidence_text
            ) == (f"{record[0]}:{record[1]}", record[2], record[3])
            return EvidenceVerdict("accept" if valid else "reject", "fixture record comparison", "fixture-validator")

        control = DecisionControl()
        if human_veto:
            control.veto("Demo operator suspended the decision.")
        report = run_single_decision(task, RuleAgent(), verifier=verify, control=control)
        return {"route": route, "kind": "deterministic_fixture", "report": report.as_dict()}
    if route == "mother":
        task = MotherTask(
            "Choose a backup strategy that passed the restore drill.", ("A", "B"), ("restore",),
            tuple(MotherSource(ref, record[3]) for ref, record in RECORDS.items()),
        )

        def plan(task, agents, budget):
            return MotherPlan(tuple(
                ChildAssignment(f"a{i}", agent, (option,), task.criteria, (ref,))
                for i, (agent, option, ref) in enumerate(zip(agents, task.options, RECORDS, strict=True))
            ), 0)

        def factory():
            def worker(context, budget):
                source, = context.sources
                o, c, stance, text = RECORDS[source.id]
                return ChildResult((MotherClaim(o, c, stance, source.id, text),), 0)
            return worker

        def verify(task, claim):
            return RECORDS.get(claim.source_id) == (claim.option, claim.criterion, claim.stance, claim.quote)

        control = (
            (lambda _: MotherIntervention("veto", reason="Demo operator suspended the decision."))
            if human_veto else None
        )
        report = run_mother(task, plan, {"child-a": factory(), "child-b": factory()}, verify, control=control)
        return {
            "route": route, "kind": "deterministic_fixture", "report": report.as_dict(),
            "offline_replay": verify_mother_report(task, report, verifier=verify),
        }
    raise ValueError("choose single or mother")
