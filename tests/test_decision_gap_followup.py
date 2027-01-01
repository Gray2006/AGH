"""New independent synthetic provider fixtures, not the frozen real-model holdout."""

import dataclasses
import json

import pytest

from agh.decision import DecisionProblem, run_single_model_decision
from agh.decision_feedback import remember_guarded_feedback, verify_anchored_guarded_trace
from agh.decision_gap_followup import GapFollowupPolicy, gap_hint
from agh.decision_guarded import run_guarded_single_decision, verify_guarded_log
from agh.decision_memory import DecisionMemory
from agh.decision_model import DecisionModel
from agh.decision_single import (
    DEFAULT_PERSPECTIVES,
    ClaimRequirement,
    DecisionContext,
    DecisionOption,
    SingleDecisionConfig,
    SingleDecisionTask,
)
from agh.eventlog import EventLog
from agh.hive_evidence import EvidenceCandidate
from agh.hive_matched import ModelReply


def problem():
    return DecisionProblem(
        "Select independently verified fictional binder for an archive shelf.",
        (("north", "binder north"), ("south", "binder south")),
        (("size", "fits dimensions"), ("seal", "checked exterior")),
        (
            (
                "north_size_record",
                '{"binder":"north","check":"size","status":"pass","private_fixture":"no_answer_hint"}',
            ),
            ("north_seal_record", '{"binder":"north","check":"seal","status":"pass"}'),
            ("south_size_record", '{"binder":"south","check":"size","status":"fail"}'),
        ),
    )


def verify(o, c, v, ref, quote):
    data = json.loads(quote)
    return (data["binder"], data["check"], data["status"]) == (o, c, "pass" if v == "support" else "fail")


def slot_response(entries):
    result = {f"{o}:{c}": {"support": "none", "refute": "none"} for o in ("north", "south") for c in ("size", "seal")}
    for key, stance, ref in entries:
        result[key][stance] = ref
    return json.dumps(result)


PARTIAL = slot_response((("north:size", "support", "north_size_record"),))
NEW = slot_response((("north:seal", "support", "north_seal_record"), ("south:size", "refute", "south_size_record")))
ALL = slot_response(
    (
        ("north:size", "support", "north_size_record"),
        ("north:seal", "support", "north_seal_record"),
        ("south:size", "refute", "south_size_record"),
    )
)


class FixtureBackend:
    """Deterministic test-produced responses; synthetic token accounting only."""

    def __init__(self, responses, *, guided_cost=100):
        self.responses = iter(responses)
        self.prompts = []
        self.dispatched = []
        self.guided_cost = guided_cost

    def count_prompt(self, prompt):
        self.prompts.append(prompt)
        return self.guided_cost if "HOST_SLOT_STATUS" in prompt else 80

    def complete_decision(self, prompt, *, schema, max_output_tokens, seed):
        self.dispatched.append((prompt, max_output_tokens, seed))
        text = next(self.responses)
        return ModelReply(text, self.guided_cost if "HOST_SLOT_STATUS" in prompt else 80, min(10, max_output_tokens))


def config(**kwargs):
    return SingleDecisionConfig(
        **({"min_views": 2, "max_views": 3, "max_tokens": 500, "followup_on_untrusted_signals": False} | kwargs)
    )


def test_opt_in_waits_for_minimum_unguided_then_proposes_only_missing_slots(tmp_path):
    p = problem()
    fake = FixtureBackend([PARTIAL, PARTIAL, NEW])
    model = DecisionModel(fake, mode="slots")
    log = EventLog(tmp_path / "decision.jsonl")
    checks = []

    def independent(*args):
        checks.append(args)
        return verify(*args)

    report = run_guarded_single_decision(
        p, model, independent, coverage_verifier=verify, config=config(), gap_followup=GapFollowupPolicy(), log=log
    )
    assert report.status == "decided" and report.option_id == "north"
    assert len(fake.dispatched) == 3 and report.raw.known_tokens == 290
    rows = model.records
    assert rows[0]["perspective"] == DEFAULT_PERSPECTIVES[0].instruction
    assert rows[1]["perspective"] == DEFAULT_PERSPECTIVES[1].instruction
    assert not rows[0]["gap_followup"]["applied"] and not rows[1]["gap_followup"]["applied"]
    third = rows[2]["perspective"]
    assert "HOST_SLOT_STATUS" in third
    # State only: no raw option answers, no stance or source refs, no quote.
    payload = third.split("HOST_SLOT_STATUS", 1)[1].split("\nIndependently", 1)[0]
    data = json.loads(payload[payload.index("{") :])
    assert data["settled"] == ["north:size"]
    assert "north:seal" in data["missing"] and "south:size" in data["missing"]
    assert "north_size_record" not in payload and "no_answer_hint" not in payload
    assert "support" not in data and "refute" not in data
    assert rows[2]["gap_followup"]["role"] == "assisted_proposal"
    assert rows[2]["gap_followup"]["hint_chars"] <= GapFollowupPolicy().max_chars
    # Two identical proposals produce one verified digest, not a second
    # corroborating vote/source review. Only new actual relations added.
    assert len(checks) == len(report.raw.verified_evidence) == 3
    assert report.raw.attempts[0].verified_digests == report.raw.attempts[1].verified_digests
    marker = log.entries[-2]
    assert marker.type == "decision.single.gap_followup.experimental"
    assert marker.payload["unguided_completed"] == 2 and marker.payload["guided_dispatches"] == 1
    assert verify_guarded_log(log, p, report)
    # Experimental policy trace not yet eligible for automatic learning
    # through Phase5's original contiguous anchored-feedback contract.
    assert not verify_anchored_guarded_trace(p, report, log, expected_head=log.head(), expected_size=log.size())
    memory = DecisionMemory(tmp_path / "mem.db")
    calls = []
    with pytest.raises(ValueError):
        remember_guarded_feedback(
            p,
            report,
            log,
            memory,
            lambda *a: calls.append(a) or verify(*a),
            expected_head=log.head(),
            expected_size=log.size(),
            max_total_probes=100,
            scope="synthetic-gap-study",
            source_versions={key: "v1" for key, _ in p.sources},
            producer_id="draft",
            reviewer_id="host",
        )
    assert not calls and memory.checkpoint() == (0, "0" * 64)


def test_failed_model_read_does_not_unlock_guidance():
    p = problem()
    fake = FixtureBackend(["{}", PARTIAL, NEW])
    model = DecisionModel(fake, mode="slots")
    report = run_single_model_decision(p, model, verify, config=config(), gap_followup=GapFollowupPolicy())
    assert len(fake.dispatched) == 3
    assert not any(r["gap_followup"]["applied"] for r in model.records)
    assert report.known_tokens == 270
    assert report.status == "decided"  # two successful unguided views, actual independent facts


def test_oversized_evidence_read_does_not_unlock_guidance():
    p = problem()
    fake = FixtureBackend([ALL, ALL, PARTIAL])
    model = DecisionModel(fake, mode="slots")
    report = run_single_model_decision(
        p, model, verify, config=config(max_evidence_per_view=1), gap_followup=GapFollowupPolicy()
    )
    assert report.status == "abstained"
    assert not any(r["gap_followup"]["applied"] for r in model.records)
    assert [a.issue for a in report.attempts[:2]] == ["perspective response exceeds evidence limit"] * 2


def test_guided_prompt_respects_original_preflight_budget_without_dispatch():
    p = problem()
    fake = FixtureBackend([PARTIAL, PARTIAL], guided_cost=400)
    model = DecisionModel(fake, mode="slots")
    report = run_single_model_decision(
        p, model, verify, config=config(max_tokens=220), gap_followup=GapFollowupPolicy()
    )
    assert report.status == "abstained" and report.known_tokens == 180 and report.unknown_usage == 0
    assert len(fake.dispatched) == 2 and len(model.records) == 3
    assert model.records[-1]["gap_followup"]["applied"]
    assert model.records[-1]["dispatched"] is False and model.records[-1]["error"] == "insufficient_budget"


def test_same_source_repeats_even_when_guided_do_not_become_new_proof():
    p = problem()
    fake = FixtureBackend([PARTIAL, PARTIAL, PARTIAL])
    model = DecisionModel(fake, mode="slots")
    checks = []
    report = run_single_model_decision(
        p, model, lambda *a: checks.append(a) or verify(*a), config=config(), gap_followup=GapFollowupPolicy()
    )
    assert report.status == "abstained" and len(checks) == len(report.verified_evidence) == 1
    assert model.records[-1]["gap_followup"]["applied"]
    assert len({a.verified_digests for a in report.attempts}) == 1


def test_policy_bounds_and_literal_identifiers():
    task = SingleDecisionTask(
        "synthetic",
        tuple(DecisionOption(str(i), "fixture", (ClaimRequirement("槽" + str(i), "v"),)) for i in range(20)),
    )
    ctx = DecisionContext(
        verified_evidence=(EvidenceCandidate("do not echo this stance", "private ref", "raw quote", "槽0"),),
        missing_keys=tuple("槽" + str(i) for i in range(1, 20)),
        conflict_keys=("槽1",),
    )
    hint, counts = gap_hint(task, ctx, GapFollowupPolicy(max_slots=1, max_chars=384))
    assert len(hint) <= 384 and counts["included"] == 1 and counts["omitted"] == 19
    assert "raw quote" not in hint and "private ref" not in hint and "do not echo" not in hint
    data = json.loads(hint[hint.index("{") : hint.index("\nIndependently")])
    assert data["conflict"] == ["槽1"]
    assert not data["missing"] and not data["settled"]
    for args in ({"max_slots": True}, {"max_slots": 0}, {"max_chars": 383}, {"max_chars": 2049}):
        with pytest.raises(ValueError):
            GapFollowupPolicy(**args)


def test_default_route_not_experimentally_marked():
    p = problem()
    fake = FixtureBackend([ALL, ALL])
    model = DecisionModel(fake, mode="slots")
    log = EventLog()
    r = run_guarded_single_decision(p, model, verify, coverage_verifier=verify, config=config(), log=log)
    assert r.status == "decided"
    assert all("gap_followup" not in row and "HOST_SLOT_STATUS" not in row["perspective"] for row in model.records)
    assert all(e.type != "decision.single.gap_followup.experimental" for e in log.entries)
    assert len(fake.dispatched) == 2


def test_guided_new_but_false_source_attribution_cannot_close():
    p = problem()
    false_new = slot_response(
        (("north:seal", "support", "south_size_record"), ("south:size", "refute", "north_seal_record"))
    )
    fake = FixtureBackend([PARTIAL, PARTIAL, false_new])
    model = DecisionModel(fake, mode="slots")
    checks = []
    report = run_guarded_single_decision(
        p,
        model,
        lambda *a: checks.append(a) or verify(*a),
        coverage_verifier=verify,
        config=config(),
        gap_followup=GapFollowupPolicy(),
    )
    assert model.records[-1]["gap_followup"]["applied"]
    assert report.status == "abstained" and len(report.raw.verified_evidence) == 1
    assert len(report.raw.attempts[-1].rejected_digests) == 2 and len(checks) == 3


def test_guided_conflicting_evidence_still_prevents_autonomous_choice():
    p = problem()
    p = dataclasses.replace(
        p, sources=(*p.sources, ("north_size_conflicting_record", '{"binder":"north","check":"size","status":"fail"}'))
    )
    conflicting = slot_response((("north:size", "refute", "north_size_conflicting_record"),))
    fake = FixtureBackend([PARTIAL, conflicting, NEW])
    model = DecisionModel(fake, mode="slots")
    report = run_guarded_single_decision(
        p, model, verify, coverage_verifier=verify, config=config(), gap_followup=GapFollowupPolicy()
    )
    assert report.status == "abstained" and report.option_id is None
    assert report.raw.conflict_keys == ("north:size",) and report.coverage.conflicts == ("north:size",)
    focus = model.records[-1]["perspective"]
    payload = focus[focus.index("{") : focus.index("\nIndependently")]
    assert json.loads(payload)["conflict"] == ["north:size"]
    assert "north_size_conflicting_record" not in payload
