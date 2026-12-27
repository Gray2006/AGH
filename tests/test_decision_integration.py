import json

import pytest

from agh.decision import DecisionProblem, run_mother_model_decision, run_single_model_decision
from agh.decision_model import DecisionModel
from agh.decision_mother import MotherConfig, MotherIntervention, verify_mother_report
from agh.decision_single import DecisionControl, SingleDecisionConfig
from agh.hive_matched import ModelReply

PROBLEM = DecisionProblem(
    "Choose a database meeting the recovery requirement.",
    (("a", "Database A"), ("b", "Database B")),
    (("recovery", "Recovery test passed"),),
    (("s1", "Database A passed recovery."), ("s2", "Database B failed recovery.")),
)


def verify(option, criterion, stance, ref, quote):
    return (option, criterion, stance, ref, quote) in {
        ("a", "recovery", "support", "s1", "Database A passed recovery."),
        ("b", "recovery", "refute", "s2", "Database B failed recovery."),
    }


class SlotBackend:
    def __init__(self, wrong=False):
        self.wrong = wrong
        self.prompts = []

    def count_prompt(self, prompt):
        self.prompts.append(prompt)
        return 30

    def complete_decision(self, prompt, *, schema, max_output_tokens, seed):
        slots = {"a:recovery": {"support": "s1", "refute": "none"},
                 "b:recovery": {"support": "none", "refute": "s2"}}
        if self.wrong:
            slots["a:recovery"]["support"] = "s2"
        data = {slot: slots[slot] for slot in schema["properties"]}
        return ModelReply(json.dumps(data), 30, 25)


def model(wrong=False):
    return DecisionModel(SlotBackend(wrong), mode="slots")


def test_two_routes_and_evidence():
    one = model()
    single = run_single_model_decision(PROBLEM, one, verify, config=SingleDecisionConfig(max_tokens=500))
    assert single.status == "decided" and single.option_id == "a"
    assert len(one.records) == 2 and single.known_tokens == 110
    assert len({row["perspective"] for row in one.records}) == 2
    a, b = model(), model()
    mother = run_mother_model_decision(PROBLEM, {"worker1": a, "worker2": b}, verify,
                                       config=MotherConfig(max_tokens=500, max_retries=0))
    assert mother.decision.status == "decided" and mother.decision.option == "a"
    assert mother.spent_tokens == 110 and mother.called_agents == ("worker1", "worker2")
    assert len(a.records) == len(b.records) == 1
    assert "Database A meets Recovery" in a.backend.prompts[0]
    assert "Database B meets Recovery" not in a.backend.prompts[0]
    assert verify_mother_report(PROBLEM.mother_task(), mother)


def test_faulty_source_never_promotes_and_verifier_outage():
    single = run_single_model_decision(PROBLEM, model(True), verify)
    assert single.status == "abstained"
    mother = run_mother_model_decision(PROBLEM, {"worker1": model(True), "worker2": model()}, verify)
    assert mother.decision.status == "abstained"
    assert run_single_model_decision(PROBLEM, model(), lambda *a: None).status == "abstained"


def test_human_intervention_optional():
    control = DecisionControl()
    control.veto("operator halted")
    one = model()
    assert run_single_model_decision(PROBLEM, one, verify, control=control).status == "vetoed"
    assert one.records == []
    a, b = model(), model()
    report = run_mother_model_decision(
        PROBLEM, {"worker1": a, "worker2": b}, verify,
        control=lambda _: MotherIntervention("takeover", reason="operator takeover"),
    )
    assert report.decision.status == "takeover" and not a.records and not b.records


def test_mother_permissions_and_distinct_adapters():
    same = model()
    with pytest.raises(ValueError, match="distinct"):
        run_mother_model_decision(PROBLEM, {"a": same, "b": same}, verify)
    a, b = model(), model()
    report = run_mother_model_decision(
        PROBLEM, {"a": a, "b": b}, verify, agent_source_ids={"a": ("s1",), "b": ("s2",)}
    )
    assert report.decision.status == "decided"
    assert "Database B failed recovery." not in a.backend.prompts[0]
    assert "Database A passed recovery." not in b.backend.prompts[0]


def test_invalid_problem():
    with pytest.raises(ValueError):
        DecisionProblem("question", (("a", "A"), ("a", "B")), (("c", "criteria"),), (("s", "source"),))
    with pytest.raises(ValueError):
        DecisionProblem("question", (("a", "A"), ("unknown", "B")), (("c", "criteria"),), (("s", "source"),))


def test_cli_two_routes_and_veto(capsys):
    from agh.cli import main
    for route in ("single", "mother"):
        assert main(["decision-demo", "--route", route]) == 0
        value = json.loads(capsys.readouterr().out)
        assert value["kind"] == "deterministic_fixture"
        status = value["report"].get("status", value["report"].get("decision", {}).get("status"))
        assert status == "decided"
        assert main(["decision-demo", "--route", route, "--veto"]) == 0
        value = json.loads(capsys.readouterr().out)
        status = value["report"].get("status", value["report"].get("decision", {}).get("status"))
        assert status == "vetoed"
        if route == "mother":
            assert value["offline_replay"]


def test_failed_view_does_not_satisfy_minimum():
    class BadSecond(SlotBackend):
        def complete_decision(self, prompt, *, schema, max_output_tokens, seed):
            if len(self.prompts) > 1:
                return ModelReply("incomplete", 30, 25, False)
            return super().complete_decision(prompt, schema=schema, max_output_tokens=max_output_tokens, seed=seed)

    result = run_single_model_decision(
        PROBLEM, DecisionModel(BadSecond(), mode="slots"), verify,
        config=SingleDecisionConfig(max_views=2, max_tokens=500),
    )
    assert result.status == "abstained"
    assert result.known_tokens == 110
    assert result.attempts[-1].issue == "adapter reported failed read"


def test_economy_ends_when_rejected_hypothesis_cannot_change_verified_decision():
    class WrongSecond(SlotBackend):
        def complete_decision(self, prompt, *, schema, max_output_tokens, seed):
            if len(self.prompts) > 1:
                return ModelReply(
                    '{"a:recovery":{"support":"s2","refute":"none"},'
                    '"b:recovery":{"support":"s1","refute":"none"}}', 30, 25
                )
            return super().complete_decision(prompt, schema=schema, max_output_tokens=max_output_tokens, seed=seed)

    adapter = DecisionModel(WrongSecond(), mode="slots")
    result = run_single_model_decision(PROBLEM, adapter, verify)
    assert result.status == "decided" and result.option_id == "a"
    assert len(result.attempts) == 2
    assert result.attempts[1].rejected_digests


def test_model_dag_handoff_contains_only_scoped_independently_accepted_relations():
    from agh.decision_mother import ChildAssignment, MotherPlan

    problem = DecisionProblem("Choose a converter", (("a", "Converter A"), ("b", "Converter B")),
                              (("c", "passes test"),),
                              (("s1", "A passed"), ("s2", "B failed"), ("s3", "A failed later")))

    class Backend:
        def __init__(self, outputs):
            self.outputs = outputs
            self.prompts = []

        def count_prompt(self, prompt):
            self.prompts.append(prompt)
            return 60

        def complete_decision(self, prompt, *, schema, max_output_tokens, seed):
            return ModelReply(json.dumps(self.outputs.pop(0)), 60, 10)

    w1 = Backend([{"a:c": {"support": "s1", "refute": "s2"},
                   "b:c": {"support": "none", "refute": "s2"}}])
    w2 = Backend([{"a:c": {"support": "none", "refute": "s3"}}])

    report = run_mother_model_decision(
        problem, {"w1": DecisionModel(w1, mode="slots"), "w2": DecisionModel(w2, mode="slots")},
        lambda o, c, v, s, q: (o, c, v, s) in {
            ("a", "c", "support", "s1"), ("b", "c", "refute", "s2"), ("a", "c", "refute", "s3"),
        },
        planner=lambda *_: MotherPlan((
            ChildAssignment("first", "w1", ("a", "b"), ("c",), ("s1", "s2")),
            ChildAssignment("second", "w2", ("a",), ("c",), ("s1", "s3"), ("first",)),
        ), 0),
        config=MotherConfig(max_tokens=500),
        agent_source_ids={"w1": ("s1", "s2"), "w2": ("s1", "s3")},
    )
    assert report.decision.status == "abstained"
    assert report.decision.conflicts == (("a", "c"),)
    assert report.spent_tokens == 140
    assert "Prior independently checked" not in w1.prompts[0]
    assert '[["a","c","support","s1"]]' in w2.prompts[0]
    assert "s2" not in w2.prompts[0] and "B failed" not in w2.prompts[0]
    assert verify_mother_report(problem.mother_task(), report)
