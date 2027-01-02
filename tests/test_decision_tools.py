import json

import pytest

from agh.decision import DecisionProblem
from agh.decision_single import DecisionControl
from agh.decision_tools import run_verified_tool_decision

PROBLEM = DecisionProblem(
    "Choose recovered service.", (("a", "A"), ("b", "B")), (("c", "recovery"),),
    (("s1", '{"option":"a","recovery":true}'), ("s2", '{"option":"b","recovery":false}')),
)


def verify(o, c, stance, ref, quote):
    data = json.loads(quote)
    return o == data["option"] and c == "c" and stance == ("support" if data["recovery"] else "refute")


@pytest.mark.parametrize("route", ["single", "mother"])
def test_two_tool_routes_independent_exact_probe_and_no_model_tokens(route):
    report = run_verified_tool_decision(PROBLEM, verify, route=route)
    assert report.option_id == "a" and report.coverage_complete
    assert report.probe_calls == report.expected_probes == 8 and report.independent_rechecks == 2
    if route == "mother":
        assert report.decision.spent_tokens == 0 and len(report.decision.called_agents) == 2
    else:
        assert report.decision.known_tokens == 0 and len(report.decision.attempts) == 2


@pytest.mark.parametrize("route", ["single", "mother"])
def test_conflicts_unknown_and_budget_never_confirm(route):
    conflict = DecisionProblem(PROBLEM.question, PROBLEM.options, PROBLEM.criteria,
                               (*PROBLEM.sources, ("s3", '{"option":"a","recovery":false}')))
    r = run_verified_tool_decision(conflict, verify, route=route)
    assert r.option_id is None and r.coverage_complete
    limited = run_verified_tool_decision(PROBLEM, verify, route=route, max_probes=1)
    assert limited.option_id is None and not limited.coverage_complete
    assert limited.probe_calls == 1
    r = run_verified_tool_decision(PROBLEM, lambda *args: None, route=route)
    assert r.option_id is None and not r.coverage_complete


def test_human_intervention_and_input_checks():
    control = DecisionControl()
    control.veto("suspend")
    r = run_verified_tool_decision(PROBLEM, verify, route="single", single_control=control)
    assert r.probe_calls == 0 and r.decision.status == "vetoed"
    with pytest.raises(ValueError):
        run_verified_tool_decision(PROBLEM, verify, route="mother", single_control=control)
