import json

import pytest

from agh.decision import DecisionProblem, run_mother_model_decision
from agh.decision_model import DecisionModel
from agh.decision_mother import MotherConfig
from agh.decision_planner import ModelMotherPlanner
from agh.hive_matched import ModelReply

PROBLEM = DecisionProblem("Choose a storage service", (("a", "Service A"), ("b", "Service B")),
                          (("c", "passes recovery"),), (("s1", "A passed"), ("s2", "B failed")))
PERMS = {"w1": ("s1",), "w2": ("s2",)}
TASKS = [
    {"id": "t1", "agent": "w1", "options": ["a"], "criteria": ["c"], "sources": ["s1"], "depends_on": []},
    {"id": "t2", "agent": "w2", "options": ["b"], "criteria": ["c"], "sources": ["s2"], "depends_on": ["t1"]},
]


class PlannerBackend:
    def __init__(self, tasks=None, reply=None):
        self.tasks = TASKS if tasks is None else tasks
        self.reply = reply
        self.calls = 0
        self.prompt = ""

    def count_prompt(self, prompt):
        self.prompt = prompt
        return 80

    def complete_decision(self, prompt, *, schema, max_output_tokens, seed):
        self.calls += 1
        if isinstance(self.reply, Exception):
            raise self.reply
        return self.reply or ModelReply(json.dumps({"tasks": self.tasks}), 80, 60)


class ChildBackend:
    def count_prompt(self, prompt):
        return 20

    def complete_decision(self, prompt, *, schema, max_output_tokens, seed):
        answer = ({"a:c": {"support": "s1", "refute": "none"}} if "a:c" in schema["properties"]
                  else {"b:c": {"support": "none", "refute": "s2"}})
        return ModelReply(json.dumps(answer), 20, 20)


def verifier(o, c, v, ref, quote):
    return (o, c, v, ref, quote) in {
        ("a", "c", "support", "s1", "A passed"), ("b", "c", "refute", "s2", "B failed"),
    }


def run(planner):
    models = {worker: DecisionModel(ChildBackend(), mode="slots") for worker in PERMS}
    return run_mother_model_decision(PROBLEM, models, verifier, planner=planner, agent_source_ids=PERMS,
                                     config=MotherConfig(max_tokens=500))


def test_model_planner_real_dag_and_accounting():
    backend = PlannerBackend()
    planner = ModelMotherPlanner(PROBLEM, backend, PERMS)
    result = run(planner)
    assert result.decision.status == "decided" and result.decision.option == "a"
    assert result.plan.assignments[1].depends_on == ("t1",)
    assert result.spent_tokens == 220 and result.planner_usage == 140
    assert backend.calls == 1
    assert "A passed" not in backend.prompt and "B failed" not in backend.prompt


@pytest.mark.parametrize("mode", ["cycle", "scope", "same_worker", "duplicate_id", "unknown_dependency"])
def test_invalid_plan_fails_closed(mode):
    tasks = json.loads(json.dumps(TASKS))
    if mode == "cycle":
        tasks[0]["depends_on"] = ["t2"]
    elif mode == "scope":
        tasks[0]["sources"] = ["s2"]
    elif mode == "same_worker":
        tasks[1]["agent"] = "w1"
        tasks[1]["sources"] = ["s1"]
    elif mode == "duplicate_id":
        tasks[1]["id"] = "t1"
    else:
        tasks[0]["depends_on"] = ["t8"]
    result = run(ModelMotherPlanner(PROBLEM, PlannerBackend(tasks), PERMS))
    assert result.decision.status == "abstained"
    assert result.attempts == () and result.planner_usage == 140


@pytest.mark.parametrize("reply,usage", [
    (RuntimeError("dispatch"), None),
    (ModelReply("{}", None, 10), None),
    (ModelReply("{}", 81, 10), None),
    (ModelReply("{}", 80, 10, False), 90),
    (ModelReply('{"tasks":[]}', 80, 10), 90),
])
def test_invalid_or_unknown_planner_output(reply, usage):
    result = run(ModelMotherPlanner(PROBLEM, PlannerBackend(reply=reply), PERMS))
    assert result.decision.status == "abstained"
    assert result.attempts == () and result.planner_usage == usage


def test_no_dispatch_before_budget_and_permission_mismatch():
    backend = PlannerBackend()
    planner = ModelMotherPlanner(PROBLEM, backend, PERMS)
    assert planner(PROBLEM.mother_task(), ("w1", "w2"), 80).used_tokens == 0
    assert backend.calls == 0
    with pytest.raises(ValueError, match="authorized"):
        planner(PROBLEM.mother_task(), ("w1", "rogue"), 500)


def test_safe_fallback_preserves_actual_planner_usage():
    tasks = json.loads(json.dumps(TASKS))
    tasks[0]["depends_on"] = ["t2"]  # cycle
    p = ModelMotherPlanner(PROBLEM, PlannerBackend(tasks), PERMS, fallback_to_partition=True)
    r = run(p)
    assert r.decision.status == "decided" and r.spent_tokens == 220
    assert p.records[0]["fallback"] == "deterministic_partition"
    # Unknown usage cannot be silently erased by fallback.
    p = ModelMotherPlanner(PROBLEM, PlannerBackend(reply=RuntimeError("unknown")), PERMS,
                           fallback_to_partition=True)
    r = run(p)
    assert r.decision.status == "abstained" and r.spent_tokens is None
