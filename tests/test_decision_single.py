from __future__ import annotations

from collections import deque
from pathlib import Path

import pytest

from agh.decision_single import (
    BudgetUnavailable,
    ClaimRequirement,
    DecisionControl,
    DecisionOption,
    HumanIntervention,
    Perspective,
    PerspectiveReading,
    SingleDecisionConfig,
    SingleDecisionTask,
    TokenUsage,
    run_single_decision,
)
from agh.eventlog import EventLog, state_digest
from agh.hive_evidence import EvidenceCandidate, EvidenceVerdict


def requirement(key: str, value: str = "support") -> ClaimRequirement:
    return ClaimRequirement(key, value)


def option(id_: str, *requirements: ClaimRequirement) -> DecisionOption:
    return DecisionOption(id_, f"Option {id_}", requirements)


def candidate(key: str, value: str = "support", ref: str = "records:1") -> EvidenceCandidate:
    return EvidenceCandidate(value, ref, f"source establishes {key} = {value}", key)


TASK = SingleDecisionTask(
    "Choose the compatible proposal", (
        option("A", requirement("compatible", "A")),
        option("B", requirement("compatible", "B")),
    ), material="Authoritative record lives outside model output.",
)
A = candidate("compatible", "A")
B = candidate("compatible", "B", "records:2")


def reading(choice: str | None = "A", evidence: tuple[EvidenceCandidate, ...] = (), **changes) -> PerspectiveReading:
    kwargs = {"usage": TokenUsage(7, 3), **changes}
    return PerspectiveReading(choice, evidence, **kwargs)


class Agent:
    name = "same-agent"

    def __init__(self, *results):
        self.results = deque(results)
        self.calls = []

    def read(self, task, perspective, context, max_tokens):
        self.calls.append((task, perspective, context, max_tokens))
        if not self.results:
            return reading()
        result = self.results.popleft()
        if isinstance(result, Exception):
            raise result
        if callable(result):
            return result()
        return result


class Verifier:
    def __init__(self, *accepted):
        self.accepted = accepted
        self.calls = []

    def __call__(self, item):
        self.calls.append(item)
        if item in self.accepted:
            return EvidenceVerdict("accept", "independently found exact source assertion", "records")
        return EvidenceVerdict("reject", "source does not support this claim", "records")


def test_two_views_one_agent_direct_unique_verified_decision_and_hash_log(tmp_path: Path):
    agent = Agent(reading(evidence=(A,), summary="untrusted private-looking sentence"), reading(evidence=(A,)))
    verifier = Verifier(A)
    log = EventLog(tmp_path / "decision.jsonl")
    report = run_single_decision(TASK, agent, verifier=verifier, log=log)
    assert report.status == "decided" and report.option_id == "A"
    assert report.known_tokens == 20 and report.unknown_usage == 0 and report.budget_valid
    assert report.possible_options == report.supported_options == ("A",)
    assert report.missing_keys == report.conflict_keys == ()
    assert report.raw_vote_counts == {"A": 2} and not report.vote_disagreement
    assert len(report.verified_evidence) == len(verifier.calls) == 1
    assert len(agent.calls) == 2 and all(call[0] is TASK for call in agent.calls)
    assert agent.calls[0][1].name != agent.calls[1][1].name
    assert agent.calls[0][2].missing_keys == ("compatible",)
    assert agent.calls[1][2].verified_evidence == (A,)
    assert agent.calls[0][3] == 4000 and agent.calls[1][3] == 3990
    assert not hasattr(agent.calls[1][2], "previous_choices")
    log.verify()
    text = (tmp_path / "decision.jsonl").read_text(encoding="utf-8")
    assert "untrusted private-looking sentence" not in text and A.evidence_text not in text
    assert state_digest(report.as_dict()) in text
    counts = report.raw_vote_counts
    counts["A"] = 500
    assert report.raw_vote_counts == {"A": 2}


def test_unanimous_model_votes_without_evidence_never_decide():
    agent = Agent()
    report = run_single_decision(TASK, agent, verifier=Verifier(A))
    assert report.status == "abstained" and report.option_id is None
    assert len(agent.calls) == 4
    assert report.raw_vote_counts == {"A": 4}
    assert report.missing_keys == ("compatible",)


def test_model_wrong_votes_cannot_veto_proven_option():
    agent = Agent(reading("B", (A,)), reading("B"), reading("B"), reading("B"))
    report = run_single_decision(TASK, agent, verifier=Verifier(A))
    assert report.status == "decided" and report.option_id == "A"
    assert report.vote_disagreement and report.raw_vote_counts == {"B": 4}
    assert len(agent.calls) == 4
    assert "bounded follow-up" in report.reason


def test_conflicting_accepted_evidence_cannot_be_outvoted():
    agent = Agent(reading(evidence=(A,)), reading(evidence=(B,)), reading(), reading())
    report = run_single_decision(TASK, agent, verifier=Verifier(A, B))
    assert report.status == "abstained" and report.reason == "verified evidence conflict"
    assert report.conflict_keys == ("compatible",)
    assert len(report.verified_evidence) == 2
    assert agent.calls[2][2].verified_evidence == ()
    assert agent.calls[2][2].conflict_keys == ("compatible",)


def test_unsupported_alternative_is_not_excluded_by_missing_evidence():
    task = SingleDecisionTask("Choose one", (
        option("A", requirement("A/criterion")),
        option("B", requirement("B/criterion")),
    ))
    ca = candidate("A/criterion")
    report = run_single_decision(task, Agent(reading(evidence=(ca,))), verifier=Verifier(ca))
    assert report.status == "abstained"
    assert report.possible_options == ("A", "B") and report.supported_options == ("A",)
    assert report.missing_keys == ("B/criterion",)


def test_independently_refuted_alternative_does_not_need_other_missing_rules():
    task = SingleDecisionTask("Choose one", (
        option("A", requirement("A/criterion")),
        option("B", requirement("B/criterion"), requirement("B/other")),
    ))
    ca, cb = candidate("A/criterion"), candidate("B/criterion", "refute")
    report = run_single_decision(task, Agent(reading(evidence=(ca, cb))), verifier=Verifier(ca, cb))
    assert report.status == "decided" and report.option_id == "A"
    assert report.possible_options == ("A",) and not report.missing_keys


def test_missing_global_obligation_blocks_unique_option():
    task = SingleDecisionTask(TASK.question, TASK.options, ("authority",))
    report = run_single_decision(task, Agent(reading(evidence=(A,))), verifier=Verifier(A))
    assert report.status == "abstained" and report.missing_keys == ("authority",)


def test_multiple_supported_choices_never_use_votes_to_break_tie():
    task = SingleDecisionTask("Choose one", (
        option("A", requirement("first")),
        option("B", requirement("second")),
    ))
    ca, cb = candidate("first"), candidate("second")
    report = run_single_decision(task, Agent(reading(evidence=(ca, cb))), verifier=Verifier(ca, cb))
    assert report.status == "abstained" and report.supported_options == ("A", "B")
    assert report.reason == "multiple options compatible with verified evidence"


def test_all_choices_refuted():
    c = candidate("compatible", "C")
    report = run_single_decision(TASK, Agent(reading(evidence=(c,))), verifier=Verifier(c))
    assert report.status == "abstained" and report.possible_options == ()
    assert report.reason == "all options contradicted by verified evidence"


def test_unconstrained_fallback_option_cannot_launder_other_evidence():
    task = SingleDecisionTask("Choose one", (option("A", requirement("compatible", "A")), option("B")))
    report = run_single_decision(task, Agent(reading("B", (B,))), verifier=Verifier(B))
    assert report.status == "abstained" and report.reason == "chosen option has no declared evidence obligation"


def test_no_declared_evidence_obligations_abstains_without_call():
    agent = Agent()
    task = SingleDecisionTask("Choose one", (option("A"), option("B")))
    report = run_single_decision(task, agent, verifier=Verifier())
    assert report.status == "abstained" and report.reason == "no declared evidence obligations"
    assert not agent.calls


def test_rejected_forged_or_irrelevant_evidence_is_never_applied():
    forged = candidate("compatible", "A", "invented")
    irrelevant = candidate("irrelevant")
    blank = EvidenceCandidate("A", "", "fabricated", "compatible")
    verifier = Verifier(irrelevant, blank)
    report = run_single_decision(
        TASK, Agent(reading(evidence=(forged, irrelevant, blank))), verifier=verifier,
    )
    assert report.status == "abstained" and not report.verified_evidence
    assert len(report.attempts[0].rejected_digests) == 3
    assert verifier.calls == [forged]


@pytest.mark.parametrize("mode", ["malformed", "outage", "unresolved"])
def test_verifier_error_or_unresolved_cannot_promote(mode):
    def verify(_candidate):
        if mode == "malformed":
            return True
        if mode == "outage":
            raise OSError("unavailable")
        return EvidenceVerdict("unresolved", "source not authoritative")
    report = run_single_decision(TASK, Agent(reading(evidence=(A,))), verifier=verify)
    assert report.status == "abstained"
    assert report.attempts[0].unresolved_digests == (A.digest,)
    assert not report.verified_evidence


def test_reject_direct_same_agent_verifier():
    agent = Agent()
    with pytest.raises(ValueError, match="independent"):
        run_single_decision(TASK, agent, verifier=agent.read)
    with pytest.raises(ValueError, match="independent"):
        run_single_decision(TASK, agent, verifier=None)


def test_failed_model_or_unknown_usage_stops_capped_budget():
    for failing in (RuntimeError("unknown provider charge"), object(), reading(evidence=(A,), usage=None)):
        verifier = Verifier(A)
        agent = Agent(failing, reading(evidence=(A,)))
        report = run_single_decision(TASK, agent, verifier=verifier)
        assert report.status == "abstained" and not report.budget_valid
        assert report.unknown_usage == 1 and len(agent.calls) == 1
        assert not verifier.calls


def test_overreported_budget_prevents_even_verified_choice():
    verifier = Verifier(A)
    report = run_single_decision(
        TASK, Agent(reading(evidence=(A,), usage=TokenUsage(20, 5))), verifier=verifier,
        config=SingleDecisionConfig(max_tokens=20),
    )
    assert report.status == "abstained" and report.known_tokens == 25
    assert not report.budget_valid and report.reason == "token accounting invalid"
    assert not verifier.calls


def test_token_cap_reached_before_two_views():
    report = run_single_decision(
        TASK, Agent(reading(evidence=(A,))), verifier=Verifier(A),
        config=SingleDecisionConfig(max_tokens=10),
    )
    assert report.status == "abstained" and report.reason == "token budget exhausted"
    assert report.known_tokens == 10 and len(report.attempts) == 1


def test_preflight_blocks_dispatch_and_zero_spend_without_invalid_accounting():
    report = run_single_decision(TASK, Agent(BudgetUnavailable()), verifier=Verifier(A))
    assert report.status == "abstained" and report.budget_valid
    assert not report.attempts[0].dispatched and report.known_tokens == report.unknown_usage == 0
    assert "preflight" in report.reason


def test_preflight_after_proven_two_views_does_not_allow_model_disagreement_to_veto():
    agent = Agent(reading("B", (A,)), reading("B"), BudgetUnavailable())
    report = run_single_decision(TASK, agent, verifier=Verifier(A))
    assert report.status == "decided" and report.option_id == "A"
    assert report.known_tokens == 20 and report.vote_disagreement
    assert not report.attempts[2].dispatched


def test_later_unknown_usage_invalidates_prior_option():
    agent = Agent(reading("B", (A,)), reading("B"), RuntimeError("provider failed"))
    report = run_single_decision(TASK, agent, verifier=Verifier(A))
    assert report.status == "abstained" and not report.budget_valid


def test_explicit_unmetered_mode_does_not_conceal_unknown_counts():
    agent = Agent(RuntimeError("failed"), reading(evidence=(A,), usage=None), reading(usage=None))
    report = run_single_decision(TASK, agent, verifier=Verifier(A), config=SingleDecisionConfig(max_tokens=None))
    assert report.status == "decided" and report.option_id == "A"
    assert report.unknown_usage == 3 and report.known_tokens == 10


@pytest.mark.parametrize("mode", ["unknown_option", "count_limit", "size_limit", "reported_missing_limit"])
def test_bad_reading_does_not_supply_evidence(mode):
    config = SingleDecisionConfig(max_views=2, max_evidence_per_view=1, max_candidate_chars=64)
    if mode == "unknown_option":
        bad = reading("not-a-choice", (A,))
    elif mode == "count_limit":
        bad = reading(evidence=(A, B))
    elif mode == "size_limit":
        bad = reading(evidence=(A, candidate("compatible", "A", "x" * 65)))
        config = SingleDecisionConfig(max_views=2, max_candidate_chars=64)
    else:
        bad = reading(evidence=(A,), missing=("one", "two"))
    verifier = Verifier(A)
    report = run_single_decision(TASK, Agent(bad), verifier=verifier, config=config)
    assert report.status == "abstained" and report.attempts[0].issue is not None
    assert not verifier.calls


def test_reported_gap_routes_extra_but_does_not_create_obligation():
    agent = Agent(reading(evidence=(A,)), reading(missing=("unknown-new-key",)), reading())
    report = run_single_decision(TASK, agent, verifier=Verifier(A))
    assert report.status == "decided" and len(agent.calls) == 3
    assert report.missing_keys == ()


@pytest.mark.parametrize("action, status, option_id", [
    ("veto", "vetoed", None), ("takeover", "taken_over", None),
    ("override", "overridden", "B"), ("bad_override", "vetoed", None),
])
def test_host_intervention_before_read(action, status, option_id):
    agent, control = Agent(), DecisionControl()
    if action in ("override", "bad_override"):
        control.override("B" if action == "override" else "foreign", "trusted person chose")
    else:
        getattr(control, action)("trusted person stopped")
    report = run_single_decision(TASK, agent, verifier=Verifier(A), control=control)
    assert report.status == status and report.option_id == option_id and not agent.calls
    assert report.intervention == control.snapshot()
    with pytest.raises(RuntimeError, match="latched"):
        control.veto("cannot silently alter first command")


def test_veto_during_adapter_stops_verification_and_followup():
    control, verifier = DecisionControl(), Verifier(A)
    def intervene():
        control.veto("stop during work")
        return reading(evidence=(A,))
    agent = Agent(intervene, reading(evidence=(A,)))
    report = run_single_decision(TASK, agent, verifier=verifier, control=control)
    assert report.status == "vetoed" and len(agent.calls) == 1
    assert report.known_tokens == 10 and not report.verified_evidence
    assert not verifier.calls


def test_takeover_during_verifier_prevents_further_verification():
    control, calls = DecisionControl(), []
    def verify(item):
        calls.append(item)
        control.takeover("trusted host instruction")
        return EvidenceVerdict("accept", "source checked")
    agent = Agent(reading(evidence=(A, B)))
    report = run_single_decision(TASK, agent, verifier=verify, control=control)
    assert report.status == "taken_over" and calls == [A] and len(agent.calls) == 1


@pytest.mark.parametrize("config", [
    {"min_views": 1}, {"min_views": 3, "max_views": 2}, {"max_views": True},
    {"max_tokens": 0}, {"max_tokens": True}, {"max_candidate_chars": 0},
    {"max_evidence_per_view": -1}, {"max_summary_chars": 1.5},
])
def test_config_validation(config):
    with pytest.raises(ValueError):
        SingleDecisionConfig(**config)


@pytest.mark.parametrize("views", [
    (Perspective("one", "unique"),),
    (Perspective("same", "one"), Perspective("same", "two")),
    (Perspective("one", "Same View"), Perspective("two", " same  view ")),
    ("bad", "bad2"),
])
def test_no_duplicate_or_missing_distinct_perspectives(views):
    with pytest.raises((ValueError, TypeError)):
        run_single_decision(TASK, Agent(), verifier=Verifier(A), perspectives=views)


@pytest.mark.parametrize("construct", [
    lambda: ClaimRequirement("", "x"), lambda: ClaimRequirement("key", ""),
    lambda: DecisionOption("", "x"), lambda: DecisionOption("A", ""),
    lambda: DecisionOption("A", "A", [requirement("k")]),
    lambda: option("A", requirement("k"), requirement("k", "another")),
    lambda: SingleDecisionTask("", TASK.options), lambda: SingleDecisionTask("x", ()),
    lambda: SingleDecisionTask("x", (option("A"), option("A"))),
    lambda: SingleDecisionTask("x", TASK.options, ("k", "k")),
    lambda: SingleDecisionTask("x", TASK.options, ("",)),
    lambda: SingleDecisionTask("x", TASK.options, ["k"]),
    lambda: SingleDecisionTask("x", TASK.options, material=None),
    lambda: Perspective("", "x"), lambda: Perspective("x", ""),
    lambda: TokenUsage(True, 0), lambda: TokenUsage(1, -1),
    lambda: PerspectiveReading("", (A,)), lambda: PerspectiveReading("A", [A]),
    lambda: PerspectiveReading("A", evidence=("wrong",)),
    lambda: PerspectiveReading("A", missing=("k", "k")),
    lambda: PerspectiveReading("A", summary=None), lambda: PerspectiveReading("A", usage=10),
    lambda: HumanIntervention("unknown", "reason"), lambda: HumanIntervention("override", "reason"),
    lambda: HumanIntervention("veto", "reason", "A"), lambda: HumanIntervention("veto", ""),
    lambda: DecisionControl().set("not intervention"),
])
def test_reject_malformed_contract_fields(construct):
    with pytest.raises((TypeError, ValueError)):
        construct()
