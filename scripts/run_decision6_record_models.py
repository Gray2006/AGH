"""Run the executable-record round independently of the first frozen model run.

The shared run_case helper must accept the explicit optional relation_verifier
callback described in the record-suite protocol. No monkeypatching or
annotation-table conversion is used during inference.
"""

from __future__ import annotations

import argparse
import hashlib
import inspect
import json
from pathlib import Path

from scripts import evaluate_decision6_records as records
from scripts import run_decision6_models as driver


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--model-id", required=True)
    parser.add_argument("--url", default="http://127.0.0.1:18462")
    parser.add_argument("--budget", type=int, default=2400)
    parser.add_argument("--output-cap", type=int, default=192)
    parser.add_argument("--mode", choices=("claims", "slots"), default="slots")
    parser.add_argument("--case-ids")
    parser.add_argument("--resume", action="store_true")
    args = parser.parse_args()
    if "relation_verifier" not in inspect.signature(driver.run_case).parameters:
        raise RuntimeError("shared run_case must expose explicit relation_verifier callback; see protocol")
    cases = records.load_record_cases()
    indices = {case["case_id"]: i for i, case in enumerate(cases)}
    if args.case_ids:
        selected = set(args.case_ids.split(","))
        if not selected or not selected <= set(indices):
            raise ValueError("unknown case IDs")
        cases = [case for case in cases if case["case_id"] in selected]
    modules = [
        Path(__file__), Path(records.__file__), Path(driver.__file__), Path("agh/decision.py"),
        Path("agh/decision_model.py"), Path("agh/decision_single.py"), Path("agh/decision_mother.py"),
    ]
    meta = {
        "corpus_sha256": records.FROZEN_SHA256,
        "model_id": args.model_id, "budget": args.budget, "output_cap": args.output_cap, "mode": args.mode,
        "verifier": "executed-structured-record/1",
        "case_ids": [case["case_id"] for case in cases], "temperature": 0,
        "seed": "17 + 1009 * corpus_index",
        "arm_order": ["greedy", "verified_one", "fixed", "route_a", "route_b"],
        "implementation_sha256": {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in modules},
    }
    manifest = args.output / "manifest.json"
    trace = args.output / "trace.jsonl"
    done = set()
    if args.resume:
        if json.loads(manifest.read_text(encoding="utf-8")) != meta:
            raise ValueError("resume manifest mismatch; never mix modified implementation or dataset")
        if trace.exists():
            for line in trace.read_text(encoding="utf-8").splitlines():
                entry = json.loads(line)
                if entry["case_id"] in done or entry["case_id"] not in meta["case_ids"]:
                    raise ValueError("duplicate/foreign trace case")
                done.add(entry["case_id"])
    else:
        args.output.mkdir(parents=True, exist_ok=False)
        manifest.write_text(json.dumps(meta, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    backend = driver.LocalDecisionQwen(args.url)
    with trace.open("a", encoding="utf-8") as file:
        for case in cases:
            if case["case_id"] in done:
                continue
            result = driver.run_case(
                case, backend, args.model_id, budget=args.budget, output_cap=args.output_cap,
                seed=17 + 1009 * indices[case["case_id"]], mode=args.mode,
                relation_verifier=records.verify_relation_strict,
            )
            file.write(json.dumps(result, ensure_ascii=False, allow_nan=False) + "\n")
            file.flush()
            print(case["case_id"], result["physical_calls"], result["physical_known_tokens"], flush=True)
    with (args.output / "records.jsonl").open("w", encoding="utf-8") as file:
        for line in trace.read_text(encoding="utf-8").splitlines():
            for item in json.loads(line)["rows"]:
                file.write(json.dumps(item, ensure_ascii=False, allow_nan=False) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
