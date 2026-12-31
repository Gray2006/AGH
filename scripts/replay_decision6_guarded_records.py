"""Postprocess a complete second-round model trace with the guarded routes.

This is counterfactual, deterministic replay, NOT new inference, not a second
holdout, and not a major release gate. It runs exactly the recorded per-arm
response sequence and separately scans the trusted executed record sources.
No provider is contacted. If the original model route cannot be reproduced,
the entire comparison fails instead of dropping a row.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
from typing import Any

from scripts.evaluate_decision6_records import (
    FROZEN_SHA256,
    derive_gold,
    load_record_cases,
    verify_relation_strict,
)

from agh.decision import DecisionProblem
from agh.decision_guarded import run_guarded_mother_decision, run_guarded_single_decision
from agh.decision_model import DecisionModel
from agh.decision_mother import MotherConfig
from agh.decision_single import SingleDecisionConfig
from agh.hive_matched import ModelReply

ORIGINAL_IMPLEMENTATION = {
    "run_decision6_record_models.py": "bc681bced6aae235854411398f58962120a5b60800dfe4a9ca46d7e09c74c298",
    "evaluate_decision6_records.py": "f25cdc4e71d5e0d7e6a61e701546440e3481bec61037b760440e1b3dfc79dc2c",
    "run_decision6_models.py": "93af9e8aa3095ff593bb397eca352e34f3c8792e1842e38ee380117d7eac2587",
    "decision.py": "86f86420824ee10a666f338fbc2050cf3b832b3d03a0522d34053f5cc4f88ad4",
    "decision_model.py": "4d6cb48f3a46242cd9b07c21fb49167d82e6bb202cbd3f61c0f87965cc038c92",
    "decision_single.py": "46ba1ff8d70a48bb5cc226c88fae45620374b84dae895e6375588879c18706a7",
    "decision_mother.py": "9a6cd07c9744758b4d5fac391ff23a118855cc21ab25bd6b8ab00149c7a6d03d",
}


def _hash(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _normalized(value: Any):
    return json.loads(json.dumps(value, ensure_ascii=False, allow_nan=False))


class RecordedBackend:
    """Return original receipts only when prompt digest, seed and cap match.

    The original trace includes the prompt digest, preflight count and
    dispatch metadata, but not a schema digest. Schema is reconstructed by
    the current adapter from the same public task/mode. Final records and
    raw route report must match exactly, else reject the replay.
    """

    def __init__(self, records: list[dict]) -> None:
        self.records = records
        self.index = 0
        self.pending: dict | None = None
        self.mismatch = False

    def _require(self, condition: bool) -> None:
        if not condition:
            self.mismatch = True
            raise ValueError("recorded model request mismatch")

    def count_prompt(self, prompt: str) -> int:
        self._require(self.pending is None and self.index < len(self.records))
        record = self.records[self.index]
        self.index += 1
        self._require(record["prompt_sha256"] == _hash(prompt))
        if record["error"] == "preflight_failed":
            self._require(not record["dispatched"])
            raise RuntimeError("recorded preflight failure")
        count = record["preflight_prompt_tokens"]
        if record["dispatched"]:
            self.pending = record
        else:
            self._require(record["error"] == "insufficient_budget")
        return count

    def complete_decision(self, prompt: str, *, schema: dict, max_output_tokens: int, seed: int) -> ModelReply:
        record = self.pending
        self._require(record is not None)
        assert record is not None
        self.pending = None
        self._require(record["prompt_sha256"] == _hash(prompt)
                      and record["seed"] == seed and record["output_cap"] == max_output_tokens)
        if record["error"] == "dispatch_failed_unknown_usage":
            raise RuntimeError("recorded unknown-usage dispatch failure")
        # No model or remote API is called here.
        return ModelReply(record["raw"], record["prompt_tokens"], record["completion_tokens"],
                          record.get("complete", False))

    def verify_complete(self, replayed: list[dict]) -> None:
        self._require(not self.mismatch and self.pending is None and self.index == len(self.records))
        self._require(_normalized(replayed) == self.records)


def _problem(case: dict) -> DecisionProblem:
    return DecisionProblem(
        case["question"], tuple((x["option_id"], x["label"]) for x in case["options"]),
        tuple((x["criterion_id"], x["description"]) for x in case["criteria"]),
        tuple((x["source_ref"], x["text"]) for x in case["sources"]),
    )


def replay_case(case: dict, trace: dict, *, seed: int, budget: int, output_cap: int, mode: str) -> list[dict]:
    problem = _problem(case)
    gold = derive_gold(case)

    def verify(o, c, v, s, q):
        return verify_relation_strict(case, o, c, v, s, q)

    source_rows = {row["arm"]: row for row in trace["rows"]}
    output = []
    for arm in ("route_a", "route_b"):
        details = trace["details"][arm]
        original = source_rows[arm]
        backend = RecordedBackend(details["records"])
        def model(backend=backend):
            return DecisionModel(backend, max_output_tokens=output_cap, mode=mode)
        if arm == "route_a":
            adapter = model()
            result = run_guarded_single_decision(
                problem, adapter, verify, coverage_verifier=verify, seed=seed,
                config=SingleDecisionConfig(min_views=2, max_views=4, max_tokens=budget,
                                            followup_on_untrusted_signals=False),
            )
            backend.verify_complete(adapter.records)
        else:
            children = {name: model() for name in ("child-a", "child-b")}
            result = run_guarded_mother_decision(
                problem, children, verify, coverage_verifier=verify, seed=seed,
                config=MotherConfig(max_tokens=budget, max_calls=5, max_retries=0),
            )
            backend.verify_complete([r for child in children.values() for r in child.records])
        if _normalized(result.raw.as_dict()) != details["report"]:
            raise ValueError(f"{case['case_id']} {arm} raw route report mismatch")
        if arm == "route_a":
            failed = not result.raw.budget_valid
            original_option = result.raw.option_id
        else:
            failed = result.raw.spent_tokens is None or not details["offline_verified"]
            original_option = result.raw.decision.option
        expected_status = "failed" if failed else ("decided" if original_option else "abstain")
        if (original["status"] != expected_status
                or original["option_id"] != (None if failed else original_option)):
            raise ValueError("stored raw outcome does not match replayed report")
        calls = [r for r in details["records"] if r["dispatched"]]
        unknown = any(r["prompt_tokens"] is None or r["completion_tokens"] is None for r in calls)
        expected_in = None if unknown else sum(r["prompt_tokens"] for r in calls)
        expected_out = None if unknown else sum(r["completion_tokens"] for r in calls)
        if (original["input_tokens"], original["output_tokens"], original["attempts"]) != (
            expected_in, expected_out, len(calls),
        ):
            raise ValueError("stored usage does not match replayed physical records")
        if result.coverage is None:
            raise ValueError("unexpected human interruption in frozen no-human trace")
        normalized_missing, normalized_conflicts = sorted(result.coverage.missing), sorted(result.coverage.conflicts)
        known_usage = original["input_tokens"] is not None and original["output_tokens"] is not None
        old_choice, new_choice = original["option_id"], result.option_id
        output.append({
            "case_id": case["case_id"], "arm": arm, "model_id": original["model_id"],
            "original_choice": old_choice, "guarded_choice": new_choice,
            "original_correct": old_choice == gold["option_id"] and original["status"] != "failed",
            "guarded_correct": new_choice == gold["option_id"] and original["status"] != "failed",
            "original_false_closure": old_choice is not None and gold["option_id"] is None,
            "guarded_false_closure": new_choice is not None and gold["option_id"] is None,
            "guarded_missing_exact": result.coverage.complete and normalized_missing == gold["missing"],
            "guarded_conflict_exact": result.coverage.complete and normalized_conflicts == gold["conflicts"],
            "coverage_complete": result.coverage.complete, "coverage_probes": result.coverage.attempted_probes,
            "model_usage_known": known_usage, "original_input_tokens": original["input_tokens"],
            "original_output_tokens": original["output_tokens"], "original_status": original["status"],
            "guard_status": result.status, "guard_reason": result.reason,
        })
    return output


def evaluate(manifest: dict, traces: list[dict], cases: list[dict]) -> dict:
    case_ids = [case["case_id"] for case in cases]
    if (len(cases) != 32 or manifest.get("corpus_sha256") != FROZEN_SHA256
            or manifest.get("implementation_sha256") != ORIGINAL_IMPLEMENTATION
            or manifest.get("case_ids") != case_ids
            or [trace.get("case_id") for trace in traces] != case_ids
            or manifest.get("mode") != "slots" or manifest.get("budget") != 2400
            or manifest.get("output_cap") != 192 or manifest.get("temperature") != 0
            or manifest.get("seed") != "17 + 1009 * corpus_index"
            or manifest.get("verifier") != "executed-structured-record/1"):
        raise ValueError("not a complete exact frozen executed-record model run")
    all_rows = []
    for i, (case, trace) in enumerate(zip(cases, traces, strict=True)):
        if [row.get("arm") for row in trace["rows"]] != ["greedy", "verified_one", "fixed", "route_a", "route_b"]:
            raise ValueError("duplicate or missing original arms")
        if any(row.get("model_id") != manifest["model_id"] for row in trace["rows"]):
            raise ValueError("mixed model identity")
        all_rows.extend(replay_case(case, trace, seed=17 + 1009 * i, budget=2400, output_cap=192, mode="slots"))
    summary = {}
    for arm in ("route_a", "route_b"):
        rows = [r for r in all_rows if r["arm"] == arm]
        names = ("original_correct", "guarded_correct", "original_false_closure", "guarded_false_closure",
                 "guarded_missing_exact", "guarded_conflict_exact", "coverage_complete", "model_usage_known")
        summary[arm] = {
            "n": len(rows), **{name: sum(r[name] for r in rows) for name in names},
            "total_extra_coverage_probes": sum(r["coverage_probes"] for r in rows),
            "new_physical_model_calls": 0,
            "original_tokens_in_fully_measured_cases": sum(
                (r["original_input_tokens"] or 0) + (r["original_output_tokens"] or 0) for r in rows
            ),
        }
    return {
        "schema": "agh.decision6-guarded-counterfactual/1",
        "model_id": manifest["model_id"], "corpus_sha256": FROZEN_SHA256,
        "arms": summary, "rows": all_rows, "major_release_gate_complete": False,
        "limitations": [
            "Deterministic postprocessing of exact original responses; no new model inference.",
            "Only the new coverage filter is tested against trusted executed records; not general natural language.",
            "Original unknown usage and failed cases are preserved, not repaired by replay.",
        ],
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--trace", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    manifest = json.loads(args.manifest.read_text(encoding="utf-8"))
    traces = [json.loads(line) for line in args.trace.read_text(encoding="utf-8").splitlines()]
    result = evaluate(manifest, traces, load_record_cases())
    result["original_manifest_sha256"] = hashlib.sha256(args.manifest.read_bytes()).hexdigest()
    result["original_trace_sha256"] = hashlib.sha256(args.trace.read_bytes()).hexdigest()
    with args.out.open("x", encoding="utf-8") as file:
        json.dump(result, file, ensure_ascii=False, allow_nan=False, indent=2)
        file.write("\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
