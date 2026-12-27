"""Novel synthetic regression fixtures, not additional held-out model trials."""

import json

import pytest

from agh.decision import DecisionProblem
from agh.decision_guarded import run_guarded_mother_decision, run_guarded_single_decision
from agh.decision_model import DecisionModel
from agh.decision_single import DecisionControl
from agh.hive_matched import ModelReply


def problem(extra=()):
    return DecisionProblem(
        "Select a file converter which passes the round-trip test.",
        (("left", "Converter L"), ("right", "Converter R")),
        (("roundtrip", "Round-trip test passes"),),
        (("e1", '{"name":"left","successful":true}'),
         ("e2", '{"name":"right","successful":false}'), *extra),
    )


def verifier(option, criterion, stance, ref, quote):
    item = json.loads(quote)
    return (option, criterion, stance) == (
        item["name"], "roundtrip", "support" if item["successful"] else "refute",
    )


class OmissionBackend:
    """Always cites only e1/e2, even if an opposing observation exists."""

    def count_prompt(self, prompt):
        return 30

    def complete_decision(self, prompt, *, schema, max_output_tokens, seed):
        values = {"left:roundtrip": {"support": "e1", "refute": "none"},
                  "right:roundtrip": {"support": "none", "refute": "e2"}}
        return ModelReply(json.dumps({k: values[k] for k in schema["properties"]}), 30, 10)


def model():
    return DecisionModel(OmissionBackend(), mode="slots")


def execute(route, p, check=verifier, **kwargs):
    if route == "single":
        return run_guarded_single_decision(p, model(), verifier, coverage_verifier=check, **kwargs)
    return run_guarded_mother_decision(
        p, {"worker-left": model(), "worker-right": model()}, verifier,
        coverage_verifier=check, **kwargs,
    )


@pytest.mark.parametrize("route", ["single", "mother"])
def test_confirm_only_with_independent_full_coverage(route):
    result = execute(route, problem())
    assert result.status == "decided" and result.option_id == "left"
    assert result.coverage.complete and result.coverage.attempted_probes == 8
    assert not result.coverage.missing and not result.coverage.conflicts
    assert (result.raw.known_tokens if route == "single" else result.raw.spent_tokens) == 80


@pytest.mark.parametrize("route", ["single", "mother"])
def test_unselected_conflicting_observation_prevents_false_closure(route):
    p = problem((("e3", '{"name":"left","successful":false}'),))
    result = execute(route, p)
    assert (result.raw.status if route == "single" else result.raw.decision.status) == "decided"
    assert result.option_id is None and result.status == "abstained"
    assert result.coverage.complete and result.coverage.conflicts == ("left:roundtrip",)


@pytest.mark.parametrize("route", ["single", "mother"])
def test_missing_unknown_and_budget_are_different(route):
    incomplete = execute(route, problem(), max_probes=2)
    assert incomplete.option_id is None and not incomplete.coverage.complete
    assert not incomplete.coverage.missing
    unknown = execute(route, problem(), lambda *args: None)
    assert unknown.option_id is None and unknown.coverage.unresolved == ("left:roundtrip", "right:roundtrip")
    empty = execute(route, problem(), lambda *args: False)
    assert empty.option_id is None and empty.coverage.complete
    assert empty.coverage.missing == ("left:roundtrip", "right:roundtrip")
    assert empty.reason == "proposal and coverage verifiers disagree"


@pytest.mark.parametrize("route", ["single", "mother"])
def test_different_verifiers_cannot_silently_confirm_inconsistent_evidence(route):
    def disagree(option, criterion, stance, ref, quote):
        # Pretend a redundant supporting observation is not valid. The
        # separately verified alternative still proves the same option,
        # but the raw route and coverage disagree on one source.
        return ref != "e1" and verifier(option, criterion, stance, ref, quote)

    p = problem((("e3", '{"name":"left","successful":true}'),))
    result = execute(route, p, disagree)
    assert result.coverage.decision == "left"
    assert result.option_id is None and result.reason == "proposal and coverage verifiers disagree"


@pytest.mark.parametrize("route", ["single", "mother"])
def test_optional_veto_before_model_and_during_coverage(route):
    control = DecisionControl()
    key = "control" if route == "single" else "final_control"
    control.veto("operator paused")
    result = execute(route, problem(), **{key: control})
    assert result.status == "intervened" and result.coverage is None and result.option_id is None
    assert (result.raw.known_tokens if route == "single" else result.raw.spent_tokens) == 0

    control = DecisionControl()
    calls = []

    def stop(*args):
        calls.append(args)
        control.veto("operator stopped source scan")
        return verifier(*args)

    result = execute(route, problem(), stop, **{key: control})
    assert result.status == "intervened" and result.option_id is None
    assert len(calls) == 1 and result.final_intervention.action == "veto"


@pytest.mark.parametrize("route", ["single", "mother"])
def test_manual_override_never_counts_as_autonomous(route):
    control = DecisionControl()
    control.override("right", "operator choice")
    key = "control" if route == "single" else "final_control"
    result = execute(route, problem(), **{key: control})
    assert result.status == "intervened" and result.option_id is None
    assert result.final_intervention.option_id == "right"


@pytest.mark.parametrize("route", ["single", "mother"])
def test_invalid_coverage_budget_rejected_before_dispatch(route):
    with pytest.raises(ValueError, match="budget"):
        execute(route, problem(), max_probes=True)
