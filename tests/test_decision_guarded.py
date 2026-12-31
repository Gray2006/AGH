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


@pytest.mark.parametrize("route", ["single", "mother"])
def test_final_guard_receipt_not_raw_route_and_recheck(route, tmp_path):
    from dataclasses import replace

    from agh.decision_guarded import recheck_guarded_choice, verify_guarded_log
    from agh.eventlog import EventLog

    log = EventLog(tmp_path / "decisions.jsonl")
    p = problem()
    report = execute(route, p, log=log)
    assert log.entries[-1].type == "decision.guarded.closed"
    assert log.entries[-1].payload["status"] == "decided"
    assert verify_guarded_log(EventLog(log.path), p, report)
    assert recheck_guarded_choice(p, report, verifier)
    assert not recheck_guarded_choice(p, report, verifier, max_probes=1)
    assert not recheck_guarded_choice(p, report, lambda *args: None)
    assert not verify_guarded_log(log, p, replace(report, option_id="right"))
    assert not verify_guarded_log(log, problem((("e3", '{"name":"left","successful":false}'),)), report)
    assert "Converter" not in log.path.read_text(encoding="utf-8")
    assert '"successful"' not in log.path.read_text(encoding="utf-8")

    # A perfectly intact prefix ending at the raw decision is not a final
    # guarded receipt. Externally retained head/size detect truncation.
    lines = log.path.read_text(encoding="utf-8").splitlines()
    log.path.write_text("\n".join(lines[:-1]) + "\n", encoding="utf-8")
    assert not verify_guarded_log(EventLog(log.path), p, report)
    assert not verify_guarded_log(log, p, report)


@pytest.mark.parametrize("route", ["single", "mother"])
def test_guarded_receipt_records_abstention_despite_raw_decision(route, tmp_path):
    from agh.decision_guarded import recheck_guarded_choice, verify_guarded_log
    from agh.eventlog import EventLog

    p = problem((("e3", '{"name":"left","successful":false}'),))
    log = EventLog(tmp_path / "guard.jsonl")
    result = execute(route, p, log=log)
    assert result.status == "abstained"
    assert log.entries[-1].type == "decision.guarded.closed"
    assert log.entries[-1].payload["status"] == "abstained"
    assert verify_guarded_log(log, p, result)
    assert not recheck_guarded_choice(p, result, verifier)


def test_receipt_deleted_file_and_modified_coverage_do_not_validate(tmp_path):
    from dataclasses import replace

    from agh.decision_guarded import recheck_guarded_choice, verify_guarded_log
    from agh.eventlog import EventLog

    log = EventLog(tmp_path / "receipt.jsonl")
    p = problem()
    result = execute("mother", p, log=log)
    changed = replace(result, coverage=replace(result.coverage, attempted_probes=0))
    assert not recheck_guarded_choice(p, changed, verifier)
    assert not verify_guarded_log(log, p, changed)
    log.path.unlink()
    assert not verify_guarded_log(log, p, result)


def test_uncapped_unknown_usage_cannot_issue_unreplayable_guarded_closure(tmp_path):
    from agh.decision_guarded import recheck_guarded_choice, verify_guarded_log
    from agh.decision_single import SingleDecisionConfig
    from agh.eventlog import EventLog

    class InterruptedBackend(OmissionBackend):
        def __init__(self):
            self.calls = 0

        def complete_decision(self, prompt, *, schema, max_output_tokens, seed):
            self.calls += 1
            reply = super().complete_decision(
                prompt, schema=schema, max_output_tokens=max_output_tokens, seed=seed,
            )
            if self.calls == 3:
                return ModelReply(reply.text, None, None)
            return reply

    backend = InterruptedBackend()
    p = problem()
    log = EventLog(tmp_path / "guarded.jsonl")
    calls = []

    def coverage(*args):
        calls.append(args)
        return verifier(*args)

    r = run_guarded_single_decision(
        p, DecisionModel(backend, mode="slots"), verifier, coverage_verifier=coverage,
        config=SingleDecisionConfig(min_views=3, max_views=4, max_tokens=None,
                                    followup_on_untrusted_signals=False), log=log,
    )
    assert backend.calls == 4 and r.raw.status == "decided"
    assert r.raw.unknown_usage == 1 and r.raw.budget_valid
    assert r.status == "abstained" and r.option_id is None and r.coverage is None
    assert r.reason == "raw route failed guarded replay gate" and not calls
    assert verify_guarded_log(log, p, r)
    assert not recheck_guarded_choice(p, r, verifier)


def test_uncapped_known_usage_remains_independently_recheckable():
    from agh.decision_guarded import recheck_guarded_choice
    from agh.decision_single import SingleDecisionConfig

    p = problem()
    r = execute("single", p, config=SingleDecisionConfig(max_tokens=None))
    assert r.status == "decided" and r.option_id == "left"
    assert r.raw.unknown_usage == 0 and recheck_guarded_choice(p, r, verifier)
