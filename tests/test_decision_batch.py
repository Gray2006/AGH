import json

import pytest

from agh.decision import DecisionProblem
from agh.decision_batch import run_batched_single_model_decision
from agh.decision_model import DecisionModel
from agh.decision_single import DecisionControl, SingleDecisionConfig
from agh.hive_matched import ModelReply

PROBLEM = DecisionProblem("Choose storage", (("a", "A"), ("b", "B")), (("c", "works"),),
                          (("s1", "A works"), ("s2", "B fails")))


class Backend:
    def __init__(self, bad=False, fail=False):
        self.bad, self.fail, self.calls = bad, fail, 0

    def count_prompt(self, prompt):
        return 40

    def complete_decision(self, prompt, *, schema, max_output_tokens, seed):
        self.calls += 1
        if self.fail:
            return ModelReply("{}", None, 20)
        base = {"a:c": {"support": "s1", "refute": "none"}, "b:c": {"support": "none", "refute": "s2"}}
        if "goal" in schema["properties"]:
            bad = {"goal": base} if self.bad else {"goal": base, "counterexample": base}
            return ModelReply(json.dumps(bad), 40, 40)
        return ModelReply(json.dumps(base), 40, 20)


def verify(o, c, v, ref, quote):
    return (o, c, v, ref, quote) in {
        ("a", "c", "support", "s1", "A works"), ("b", "c", "refute", "s2", "B fails"),
    }


def test_one_physical_two_logical_views():
    backend = Backend()
    report = run_batched_single_model_decision(PROBLEM, DecisionModel(backend, mode="slots"), verify,
                                               config=SingleDecisionConfig(max_tokens=200))
    assert report.decision.status == "decided"
    assert report.decision.option_id == "a" and report.decision.known_tokens == 80
    assert report.physical_dispatches == backend.calls == 1
    assert len(report.decision.attempts) == 2 and report.decision.attempts[1].usage.total_tokens == 0
    assert len(report.decision.verified_evidence) == 2  # duplicates not new evidence


def test_failed_packet_not_counted_as_valid_view():
    b = Backend(bad=True)
    r = run_batched_single_model_decision(PROBLEM, DecisionModel(b, mode="slots"), verify,
                                          config=SingleDecisionConfig(max_views=2, max_tokens=200))
    assert r.decision.status == "abstained" and r.physical_dispatches == 2
    assert r.decision.attempts[0].issue == "adapter reported failed read"


def test_unknown_usage_stops_all_further_dispatch():
    b = Backend(fail=True)
    r = run_batched_single_model_decision(PROBLEM, DecisionModel(b, mode="slots"), verify)
    assert r.decision.status == "abstained" and not r.decision.budget_valid
    assert r.physical_dispatches == 1


def test_no_dispatch_on_intervention_or_insufficient_budget():
    b = Backend()
    m = DecisionModel(b, mode="slots")
    control = DecisionControl()
    control.veto("stop")
    assert run_batched_single_model_decision(PROBLEM, m, verify, control=control).physical_dispatches == 0
    r = run_batched_single_model_decision(PROBLEM, m, verify, config=SingleDecisionConfig(max_tokens=41))
    assert r.physical_dispatches == 0 and r.decision.status == "abstained"
    with pytest.raises(ValueError):
        run_batched_single_model_decision(PROBLEM, DecisionModel(b), verify)
