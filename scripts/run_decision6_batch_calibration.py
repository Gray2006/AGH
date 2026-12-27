"""Measure the optional two-view packet only on declared calibration cases.

Never tune on the frozen holdout. This compares raw actual measured cost of
the packet with the existing oneshot/fixed/separate-view routes using the same
model, same evidence verifier, and the same per-case ceiling.
"""

from __future__ import annotations

import argparse
import json
from dataclasses import asdict
from pathlib import Path

from scripts.evaluate_decision6 import frozen_cases, verify_relation
from scripts.run_decision6_models import LocalDecisionQwen, run_case

from agh.decision import DecisionProblem
from agh.decision_batch import run_batched_single_model_decision
from agh.decision_model import DecisionModel
from agh.decision_single import SingleDecisionConfig


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--url", default="http://127.0.0.1:18462")
    p.add_argument("--model-id", required=True)
    p.add_argument("--output", type=Path, required=True)
    args = p.parse_args()
    # Fixed calibration subset: one case for each source family.
    selected = {"D6C-001", "D6C-007", "D6C-012", "D6C-014"}
    backend = LocalDecisionQwen(args.url)
    with args.output.open("x", encoding="utf-8") as f:
        for i, case in enumerate(frozen_cases("calibration")):
            if case["case_id"] not in selected:
                continue
            problem = DecisionProblem(
                case["question"], tuple((o["option_id"], o["label"]) for o in case["options"]),
                tuple((c["criterion_id"], c["description"]) for c in case["criteria"]),
                tuple((s["source_ref"], s["text"]) for s in case["sources"]),
            )

            def verify(o, c, stance, ref, quote, case=case):
                return verify_relation(case, o, c, stance, ref, quote)

            base = run_case(case, backend, args.model_id, seed=17 + 1009 * i, budget=2400, output_cap=192, mode="slots")
            model = DecisionModel(backend, max_output_tokens=192, mode="slots")
            report = run_batched_single_model_decision(
                problem, model, verify, seed=17 + 1009 * i,
                config=SingleDecisionConfig(max_tokens=2400, followup_on_untrusted_signals=False),
            )
            f.write(json.dumps({
                "case_id": case["case_id"], "model_id": args.model_id,
                "baseline": base, "packet": asdict(report), "physical_dispatches": report.physical_dispatches,
                "gold": case["gold"],
            }, ensure_ascii=False, allow_nan=False) + "\n")
            f.flush()
            print(case["case_id"], report.decision.status, report.decision.known_tokens, flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
