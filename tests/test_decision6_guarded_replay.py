"""Mechanism tests only: deterministic stub responses, no inference."""

import copy
import json

import pytest
from scripts.evaluate_decision6_records import load_record_cases, verify_relation_strict
from scripts.replay_decision6_guarded_records import RecordedBackend, evaluate, replay_case
from scripts.run_decision6_models import run_case

from agh.decision_model import DecisionModel
from agh.hive_matched import ModelReply


class Stub:
    def __init__(self, case, fail=False):
        self.case = case
        self.fail = fail

    def count_prompt(self, prompt):
        return 80

    def complete_decision(self, prompt, *, schema, max_output_tokens, seed):
        if self.fail:
            raise RuntimeError("unit test dispatch failure")
        slots = {}
        for key in schema["properties"]:
            option, criterion = key.split(":")
            slots[key] = {"support": "none", "refute": "none"}
            allowed = schema["properties"][key]["properties"]["support"]["enum"]
            for stance in ("support", "refute"):
                for source in self.case["sources"]:
                    if source["source_ref"] in allowed and verify_relation_strict(
                        self.case, option, criterion, stance, source["source_ref"], source["text"],
                    ):
                        slots[key][stance] = source["source_ref"]
                        break
        return ModelReply(json.dumps(slots), 80, 20)


@pytest.mark.parametrize("fail", [False, True])
def test_counterfactual_replay_reproduces_source_route_and_known_or_unknown_usage(fail):
    case = load_record_cases()[0]
    trace = run_case(case, Stub(case, fail), "fixture-not-model", budget=2400, mode="slots",
                     relation_verifier=verify_relation_strict)
    trace = json.loads(json.dumps(trace))
    results = replay_case(case, trace, seed=17, budget=2400, output_cap=192, mode="slots")
    assert len(results) == 2
    assert all(r["coverage_complete"] for r in results)
    assert all(r["guarded_missing_exact"] and r["guarded_conflict_exact"] for r in results)
    assert all(r["model_usage_known"] is not fail for r in results)
    if fail:
        assert all(r["original_status"] == "failed" and r["guarded_choice"] is None for r in results)
    else:
        assert all(r["original_correct"] and r["guarded_correct"] for r in results)


def test_tampered_prompt_and_usage_not_silently_counted():
    case = load_record_cases()[0]
    trace = json.loads(json.dumps(run_case(
        case, Stub(case), "fixture", mode="slots", relation_verifier=verify_relation_strict,
    )))
    changed = copy.deepcopy(trace)
    changed["details"]["route_a"]["records"][0]["prompt_sha256"] = "0" * 64
    with pytest.raises(ValueError, match="mismatch"):
        replay_case(case, changed, seed=17, budget=2400, output_cap=192, mode="slots")
    changed = copy.deepcopy(trace)
    changed["rows"][3]["input_tokens"] += 1
    with pytest.raises(ValueError, match="usage"):
        replay_case(case, changed, seed=17, budget=2400, output_cap=192, mode="slots")


def test_replay_preflight_refusal_and_manifest_selection():
    class NoDispatch:
        def count_prompt(self, prompt):
            return 500

        def complete_decision(self, *args, **kwargs):
            raise AssertionError("budget must prevent dispatch")

    def assess(model):
        return model.assess("q", {"a": "A"}, {"c": "C"}, {"s": "source"}, "view",
                            budget=100, seed=17)

    original = DecisionModel(NoDispatch(), mode="slots")
    assert assess(original).error == "insufficient_budget"
    backend = RecordedBackend(original.records)
    replayed = DecisionModel(backend, mode="slots")
    assert assess(replayed).error == "insufficient_budget"
    backend.verify_complete(replayed.records)
    with pytest.raises(ValueError, match="complete exact"):
        evaluate({}, [], [])
