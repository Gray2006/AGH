from dataclasses import replace
from pathlib import Path

import pytest

from agh.decision_mother import (
    ChildAssignment,
    ChildContext,
    ChildResult,
    MotherClaim,
    MotherConfig,
    MotherIntervention,
    MotherPlan,
    MotherReport,
    MotherSource,
    MotherTask,
    run_mother,
    verify_mother_log,
    verify_mother_report,
)
from agh.eventlog import EventLog

TASK = MotherTask(
    "Choose an approved and ready design.",
    ("A", "B"),
    ("approved", "ready"),
    (
        MotherSource("approval", "A approved; B explicitly not approved."),
        MotherSource("readiness", "A ready; B not assessed."),
    ),
)
A_APPROVED = MotherClaim("A", "approved", "support", "approval", "A approved")
B_DENIED = MotherClaim("B", "approved", "refute", "approval", "B explicitly not approved")
A_READY = MotherClaim("A", "ready", "support", "readiness", "A ready")
APPROVAL = ChildAssignment("check-approval", "reader", ("A", "B"), ("approved",), ("approval",))
READINESS = ChildAssignment("check-readiness", "operator", ("A", "B"), ("ready",), ("readiness",))


def verify(task, claim):
    return task == TASK and claim in (A_APPROVED, B_DENIED, A_READY)


def fixture(*, plan=None, replies=None, verifier=verify, config=None, control=None, permissions=None, log=None):
    seen = []
    replies = replies or {}

    def planner(task, agents, remaining):
        seen.append(("planner", task, agents, remaining))
        if isinstance(plan, Exception):
            raise plan
        return plan if plan is not None else MotherPlan((APPROVAL, READINESS), 2)

    def reader(ctx, remaining):
        seen.append(("reader", ctx, remaining))
        reply = replies.get("reader", ChildResult((A_APPROVED, B_DENIED), 3))
        if isinstance(reply, list):
            reply = reply.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply

    def operator(ctx, remaining):
        seen.append(("operator", ctx, remaining))
        reply = replies.get("operator", ChildResult((A_READY,), 4))
        if isinstance(reply, Exception):
            raise reply
        return reply

    report = run_mother(
        TASK,
        planner,
        {"reader": reader, "operator": operator},
        verifier,
        config=config,
        control=control,
        agent_source_ids=permissions,
        log=log,
    )
    assert verify_mother_report(TASK, report)
    return report, seen


def test_mother_decomposes_and_decides_without_human(tmp_path: Path):
    log = EventLog(tmp_path / "mother.jsonl")
    report, seen = fixture(log=log, permissions={"reader": ["approval"], "operator": ["readiness"]})
    assert report.decision.status == "decided"
    assert report.decision.option == "A"
    assert report.decision.reason == "unique_verified_option"
    assert report.decision.gaps == (("B", "ready"),)  # disproved B does not require all other facts
    assert len(report.decision.evidence_ids) == 3
    assert report.calls == 3 and report.spent_tokens == 9
    assert report.called_agents == ("reader", "operator")
    assert [x[0] for x in seen] == ["planner", "reader", "operator"]
    assert seen[0][2] == ("operator", "reader")
    assert seen[1][1].sources == (TASK.sources[0],)
    assert seen[2][1].sources == (TASK.sources[1],)
    assert seen[1][2] == 4094 and seen[2][2] == 4091
    assert verify_mother_report(TASK, report, verifier=verify)
    assert not verify_mother_report(TASK, report, verifier=lambda _, __: False)
    assert verify_mother_log(EventLog(log.path), report)
    assert "A approved" not in log.path.read_text(encoding="utf-8")
    assert report.as_dict()["decision"]["option"] == "A"
    assert not verify_mother_log(log, replace(report, stop_reason="fake"))
    log.path.write_text(log.path.read_text(encoding="utf-8").replace("completed", "tampered"), encoding="utf-8")
    assert not verify_mother_log(EventLog(log.path), report)
    assert not verify_mother_log(log, report)


def test_dag_respects_dependency_order_and_only_scoped_reviewed_evidence():
    a = replace(
        READINESS,
        options=("A",),
        criteria=("approved", "ready"),
        source_ids=("approval", "readiness"),
        depends_on=(APPROVAL.id,),
    )
    report, seen = fixture(plan=MotherPlan((a, APPROVAL), 0))
    assert report.decision.option == "A"
    ctx = seen[2][1]
    assert isinstance(ctx, ChildContext)
    assert tuple(e.claim for e in ctx.dependency_evidence) == (A_APPROVED,)
    assert ctx.assignment.options == ("A",)
    assert report.attempts[0].assignment_id == APPROVAL.id


@pytest.mark.parametrize(
    "plan",
    [
        MotherPlan((), 1),
        MotherPlan((APPROVAL,), 1),
        MotherPlan([APPROVAL, READINESS], 1),
        MotherPlan((APPROVAL, None), 1),
        MotherPlan((APPROVAL, replace(READINESS, id=APPROVAL.id)), 1),
        MotherPlan((APPROVAL, replace(READINESS, agent_id="unregistered")), 1),
        MotherPlan((APPROVAL, replace(READINESS, agent_id=APPROVAL.agent_id)), 1),
        MotherPlan((APPROVAL, replace(APPROVAL, id="same-scope", agent_id="operator")), 1),
        MotherPlan((APPROVAL, replace(READINESS, options=("ungranted",))), 1),
        MotherPlan((APPROVAL, replace(READINESS, criteria=("invented",))), 1),
        MotherPlan((APPROVAL, replace(READINESS, source_ids=("secret",))), 1),
        MotherPlan((APPROVAL, replace(READINESS, source_ids=("readiness", "readiness"))), 1),
        MotherPlan((APPROVAL, replace(READINESS, depends_on=("missing",))), 1),
        MotherPlan((APPROVAL, replace(READINESS, depends_on=(READINESS.id,))), 1),
        MotherPlan((replace(APPROVAL, depends_on=(READINESS.id,)), replace(READINESS, depends_on=(APPROVAL.id,))), 1),
    ],
)
def test_malformed_plans_fail_before_children(plan):
    report, seen = fixture(plan=plan)
    assert report.stop_reason == "invalid_plan"
    assert report.plan is None and report.calls == 1
    assert len(seen) == 1 and report.decision.status == "abstained"


def test_agent_access_is_host_bounded_even_if_planner_requests_more():
    report, seen = fixture(
        plan=MotherPlan((APPROVAL, replace(READINESS, source_ids=("approval", "readiness"))), 1),
        permissions={"reader": ("approval",), "operator": ("readiness",)},
    )
    assert report.stop_reason == "invalid_plan" and len(seen) == 1


@pytest.mark.parametrize("usage", [None, -1, True, 2.5, "1"])
def test_bad_planner_usage_stops(usage):
    report, seen = fixture(plan=MotherPlan((APPROVAL, READINESS), usage))
    assert report.stop_reason == "unknown_usage" and report.spent_tokens is None and len(seen) == 1


def test_planner_error_or_overbudget_stops():
    report, _ = fixture(plan=RuntimeError("private"))
    assert report.stop_reason == "planner_failed" and report.calls == 1 and report.spent_tokens is None
    report, _ = fixture(plan=MotherPlan((APPROVAL, READINESS), 5), config=MotherConfig(max_tokens=4))
    assert report.stop_reason == "token_budget" and report.spent_tokens == 5


def test_missing_and_multiple_supported_and_no_viable_option():
    report, _ = fixture(replies={"operator": ChildResult((), 4)})
    assert report.decision.reason == "evidence_gap"
    all_plan = MotherPlan((replace(APPROVAL, source_ids=("approval",)), READINESS), 2)
    approved_b = replace(B_DENIED, stance="support")
    ready_b = replace(A_READY, option="B", quote="B not assessed")
    # Verifier acceptance here is intentionally synthetic. Structural replay
    # cannot identify an incorrect semantic verifier; caller is responsible.
    report, _ = fixture(
        plan=all_plan,
        verifier=lambda *_: True,
        replies={"reader": ChildResult((A_APPROVED, approved_b), 1), "operator": ChildResult((A_READY, ready_b), 1)},
    )
    assert report.decision.reason == "multiple_supported_options"
    denied_a = replace(A_APPROVED, stance="refute")
    report, _ = fixture(verifier=lambda *_: True, replies={"reader": ChildResult((denied_a, B_DENIED), 1)})
    assert report.decision.reason == "all_options_refuted"


def test_one_agent_cannot_achieve_mother_decision_alone():
    wide = replace(APPROVAL, criteria=TASK.criteria, source_ids=("approval", "readiness"))
    report, _ = fixture(
        plan=MotherPlan((wide, READINESS), 2),
        replies={"reader": ChildResult((A_APPROVED, B_DENIED, A_READY), 2), "operator": ChildResult((), 1)},
    )
    assert report.decision.reason == "insufficient_child_evidence"


def test_conflicts_are_not_majority_voted_away():
    conflict = replace(A_APPROVED, stance="refute")
    report, _ = fixture(
        verifier=lambda *_: True, replies={"reader": ChildResult((A_APPROVED, A_APPROVED, B_DENIED, conflict), 3)}
    )
    assert report.decision.reason == "conflicting_evidence"
    assert report.decision.conflicts == (("A", "approved"),)
    assert len(report.attempts[0].evidence) == 3  # repeats carry no extra weight


def test_reject_fabricated_quote_without_invoking_verifier():
    forged = replace(A_APPROVED, quote="A approved for all imaginable tasks")
    called = []

    def checking(task, claim):
        called.append(claim)
        return verify(task, claim)

    report, _ = fixture(verifier=checking, replies={"reader": ChildResult((forged, B_DENIED), 3)})
    assert report.decision.status == "abstained"
    assert forged not in called
    assert report.attempts[0].evidence[0].reason == "quote_not_in_source"


@pytest.mark.parametrize(
    "response,reason",
    [(False, "verification_rejected"), (None, "verification_inconclusive"), ("true", "verification_inconclusive")],
)
def test_semantic_verifier_not_replaced_by_literal_matching(response, reason):
    report, _ = fixture(verifier=lambda *_: response)
    assert report.decision.status == "abstained" and all(
        e.reason == reason for a in report.attempts for e in a.evidence
    )


def test_verifier_error_is_unresolved():
    def bad(*_):
        raise RuntimeError("not evidence")

    report, _ = fixture(verifier=bad)
    assert report.attempts[0].evidence[0].reason == "verifier_failed"
    assert report.decision.reason == "evidence_gap"


@pytest.mark.parametrize(
    "claim",
    [
        replace(A_APPROVED, option="C"),
        replace(A_APPROVED, criterion="ready"),
        replace(A_APPROVED, source_id="readiness"),
        replace(A_APPROVED, stance="maybe"),
        replace(A_APPROVED, quote=""),
        replace(A_APPROVED, quote={"injected": True}),
        None,
    ],
)
def test_child_cannot_widen_scope_or_inject_malformed_claim(claim):
    report, seen = fixture(replies={"reader": ChildResult((claim,), 3)})
    assert report.stop_reason == "invalid_child_result"
    assert not report.attempts[0].evidence and len(seen) == 2
    assert report.decision.status == "abstained"


@pytest.mark.parametrize(
    "result",
    [
        ChildResult([], 3),
        ChildResult((A_APPROVED,), 3, retryable=True),
        ChildResult((), 3, retryable="true"),
    ],
)
def test_malformed_child_result(result):
    report, _ = fixture(replies={"reader": result})
    assert report.stop_reason == "invalid_child_result"


def test_claims_and_plan_bounds():
    report, _ = fixture(config=MotherConfig(max_claims_per_task=1))
    assert report.stop_reason == "invalid_child_result"
    report, _ = fixture(config=MotherConfig(max_tasks=1))
    assert report.stop_reason == "invalid_plan"


@pytest.mark.parametrize(
    "result,reason",
    [
        (RuntimeError("private"), "child_failed_unknown_usage"),
        (object(), "unknown_usage"),
        (ChildResult((), None), "unknown_usage"),
        (ChildResult((), True), "unknown_usage"),
    ],
)
def test_unknown_child_usage_never_retries(result, reason):
    report, seen = fixture(replies={"reader": result})
    assert report.stop_reason == reason and report.spent_tokens is None
    assert len(seen) == 2


def test_known_retries_count_usage_and_attempt_budget():
    replies = [ChildResult((), 1, True), ChildResult((A_APPROVED, B_DENIED), 3)]
    report, _ = fixture(replies={"reader": replies})
    assert report.decision.option == "A" and report.calls == 4 and report.spent_tokens == 10
    assert [a.status for a in report.attempts] == ["retry", "complete", "complete"]

    report, _ = fixture(replies={"reader": ChildResult((), 1, True)}, config=MotherConfig(max_retries=1))
    assert report.stop_reason == "retry_limit" and report.calls == 3 and report.spent_tokens == 4

    report, _ = fixture(config=MotherConfig(max_calls=2))
    assert report.stop_reason == "call_budget" and report.calls == 2


def test_budget_bound_including_planner_and_failed_attempts():
    report, seen = fixture(config=MotherConfig(max_tokens=5))
    assert report.stop_reason == "token_budget" and report.spent_tokens == 5 and len(seen) == 2
    report, seen = fixture(config=MotherConfig(max_tokens=4))
    assert seen[-1][2] == 2
    assert report.stop_reason == "token_budget" and report.spent_tokens == 5
    assert report.attempts[-1].status == "over_budget"


def test_zero_token_host_rule_worker_compatible():
    report, _ = fixture(
        plan=MotherPlan((APPROVAL, READINESS), 0),
        config=MotherConfig(max_tokens=0),
        replies={"reader": ChildResult((A_APPROVED, B_DENIED), 0), "operator": ChildResult((A_READY,), 0)},
    )
    assert report.decision.option == "A" and report.spent_tokens == 0


@pytest.mark.parametrize(
    "intervention,status",
    [
        (MotherIntervention("veto", reason="halt"), "vetoed"),
        (MotherIntervention("takeover", reason="I will decide"), "takeover"),
        (MotherIntervention("override", "B", "human chooses"), "human_override"),
    ],
)
def test_optional_intervention_at_final_decision(intervention, status):
    stages = []

    def control(ctx):
        stages.append(ctx.stage)
        if ctx.stage == "before_decision":
            assert ctx.proposed_decision.option == "A"
            return intervention
        return MotherIntervention()

    report, _ = fixture(control=control)
    assert stages == ["before_plan", "before_child", "before_child", "before_decision"]
    assert report.decision.status == status
    assert report.decision.option == intervention.option


def test_human_intervention_before_any_dispatch_and_invalid_control():
    report, seen = fixture(control=lambda _: MotherIntervention("takeover", reason="handoff"))
    assert not seen and report.calls == 0 and report.decision.status == "takeover"
    report, _ = fixture(control=lambda _: MotherIntervention("override", "not allowed", "oops"))
    assert report.stop_reason == "invalid_control"
    report, seen = fixture(
        control=lambda ctx: (
            MotherIntervention("veto", reason="stop") if ctx.stage == "before_child" else MotherIntervention()
        )
    )
    assert report.calls == 1 and len(seen) == 1 and report.decision.status == "vetoed"

    def failed_control(_):
        raise RuntimeError("oops")

    report, _ = fixture(control=failed_control)
    assert report.stop_reason == "control_failed"


def test_report_replay_rejects_changed_task_claims_and_accounting():
    report, _ = fixture()
    assert not verify_mother_report(replace(TASK, question="different"), report)
    assert not verify_mother_report(TASK, replace(report, decision=replace(report.decision, option="B")))
    assert not verify_mother_report(TASK, replace(report, workers=("reader",)))
    assert not verify_mother_report(TASK, replace(report, permissions=(("reader", ("approval",)),)))
    assert not verify_mother_report(TASK, replace(report, planner_usage=99))
    assert not verify_mother_report(TASK, replace(report, stop_reason="unknown"))
    assert not verify_mother_report(TASK, replace(report, attempts=report.attempts[::-1]))
    assert not verify_mother_report(TASK, replace(report, attempts=report.attempts[:1]))
    first = report.attempts[0]
    assert not verify_mother_report(
        TASK, replace(report, attempts=(replace(first, used_tokens=-1), *report.attempts[1:]))
    )
    assert not verify_mother_report(
        TASK, replace(report, attempts=(replace(first, used_tokens=None), *report.attempts[1:]))
    )
    review = first.evidence[0]
    forged = replace(review, claim=replace(review.claim, quote="not in source"))
    invalid = replace(first, evidence=(forged, first.evidence[1]))
    assert not verify_mother_report(TASK, replace(report, attempts=(invalid, *report.attempts[1:])))
    invalid = replace(first, evidence=(replace(review, reason="invented"), first.evidence[1]))
    assert not verify_mother_report(TASK, replace(report, attempts=(invalid, *report.attempts[1:])))


@pytest.mark.parametrize(
    "task",
    [
        replace(TASK, question=""),
        replace(TASK, options=("A", "A")),
        replace(TASK, criteria=()),
        replace(TASK, sources=(TASK.sources[0], TASK.sources[0])),
        replace(TASK, sources=(None,)),
        replace(TASK, sources=(MotherSource("approval", None),)),
    ],
)
def test_invalid_host_task_input(task):
    def a(*_):
        return ChildResult((), 0)

    def b(*_):
        return ChildResult((), 0)

    with pytest.raises(ValueError):
        run_mother(task, lambda *_: MotherPlan((APPROVAL, READINESS), 0), {"reader": a, "operator": b}, verify)


def test_invalid_host_registry_and_config():
    def a(*_):
        return ChildResult((), 0)

    def b(*_):
        return ChildResult((), 0)

    def planner(*_):
        return MotherPlan((APPROVAL, READINESS), 0)

    with pytest.raises(ValueError, match="distinct"):
        run_mother(TASK, planner, {"reader": a, "operator": a}, verify)
    with pytest.raises(ValueError, match="invalid child registry"):
        run_mother(TASK, planner, {"reader": a, "operator": None}, verify)
    with pytest.raises(ValueError, match="explicitly cover"):
        run_mother(TASK, planner, {"reader": a, "operator": b}, verify, agent_source_ids={"reader": ("approval",)})
    with pytest.raises(ValueError, match="sequence"):
        run_mother(
            TASK,
            planner,
            {"reader": a, "operator": b},
            verify,
            agent_source_ids={"reader": "approval", "operator": ("readiness",)},
        )
    with pytest.raises(ValueError, match="permission"):
        run_mother(
            TASK,
            planner,
            {"reader": a, "operator": b},
            verify,
            agent_source_ids={"reader": ("secret",), "operator": ("readiness",)},
        )
    with pytest.raises(ValueError, match="verifier"):
        run_mother(TASK, planner, {"reader": a, "operator": b}, a)
    with pytest.raises(ValueError, match="verifier"):
        run_mother(TASK, planner, {"reader": a, "operator": b}, None)
    with pytest.raises(ValueError, match="integer"):
        MotherConfig(max_tokens=True)
    with pytest.raises(ValueError, match="integer"):
        MotherConfig(max_tasks=0)
    with pytest.raises(ValueError, match="character budget"):
        run_mother(TASK, planner, {"reader": a, "operator": b}, verify, config=MotherConfig(max_source_chars=1))


def test_serialized_report_roundtrip_and_reject_changed_derived_fields():
    report, _ = fixture()
    payload = report.as_dict()
    restored = MotherReport.from_dict(payload)
    assert restored == report and verify_mother_report(TASK, restored, verifier=verify)
    payload["spent_tokens"] = -1
    with pytest.raises(ValueError, match="invalid mother report"):
        MotherReport.from_dict(payload)

    payload = report.as_dict()
    payload["schema"] = "wrong"
    with pytest.raises(ValueError):
        MotherReport.from_dict(payload)

    payload = report.as_dict()
    payload["attempts"][0]["evidence"][0]["claim"]["option"] = "C"
    assert not verify_mother_report(TASK, MotherReport.from_dict(payload))

    report, _ = fixture(control=lambda _: MotherIntervention("veto", reason="stop"))
    assert MotherReport.from_dict(report.as_dict()) == report
    report, _ = fixture(plan=RuntimeError("planner error"))
    assert MotherReport.from_dict(report.as_dict()) == report


def test_control_receives_assignment_and_scoped_review_trace():
    received = []

    def control(ctx):
        received.append(ctx)
        return MotherIntervention()

    report, _ = fixture(control=control)
    assert received[1].assignment == APPROVAL
    assert received[2].assignment == READINESS
    assert tuple(e.claim for e in received[2].reviewed_evidence) == (A_APPROVED, B_DENIED)
    assert received[-1].proposed_decision == report.decision


def test_malformed_replay_payload_types_rejected():
    report, _ = fixture()
    assert not verify_mother_report(TASK, replace(report, plan_called=1))
    assert not verify_mother_report(TASK, replace(report, permissions=(("reader", None), ("operator", ("approval",)))))
    assert not verify_mother_report(TASK, replace(report, intervention=MotherIntervention("continue")))
    assert not verify_mother_report(TASK, replace(report, stop_reason="human_intervention"))


def test_echo_of_an_existing_relation_is_not_an_independent_child_contribution():
    wide = replace(APPROVAL, criteria=TASK.criteria, source_ids=("approval", "readiness"))
    repeated = replace(READINESS, options=("A",))
    report, _ = fixture(
        plan=MotherPlan((wide, repeated), 0),
        replies={"reader": ChildResult((A_APPROVED, B_DENIED, A_READY), 2),
                 "operator": ChildResult((A_READY,), 1)},
    )
    assert report.decision.status == "abstained"
    assert report.decision.reason == "insufficient_child_evidence"


def test_identical_source_aliases_do_not_create_independent_child_contribution():
    task = replace(TASK, sources=(*TASK.sources, MotherSource("copy", TASK.sources[1].text)))
    wide = replace(APPROVAL, criteria=TASK.criteria, source_ids=("approval", "readiness"))
    alias = replace(READINESS, options=("A",), source_ids=("copy",))
    report = run_mother(
        task, lambda *_: MotherPlan((wide, alias), 0),
        {"reader": lambda *_: ChildResult((A_APPROVED, B_DENIED, A_READY), 1),
         "operator": lambda *_: ChildResult((replace(A_READY, source_id="copy", quote="A ready;"),), 1)},
        lambda *_: True,
    )
    assert report.decision.reason == "insufficient_child_evidence"
    assert verify_mother_report(task, report, verifier=lambda *_: True)
