"""Run both AGH tool-verifier routes against actually executed structured records.

No model calls are made. Model integration is measured separately. Ground
truth is derived from preserved probe stdout and declared typed predicates,
not a model judgment or a preannotated relation table.
"""

from __future__ import annotations

import argparse
import json
from dataclasses import asdict
from pathlib import Path

from scripts.evaluate_decision6_records import FROZEN_SHA256, derive_gold, load_record_cases, verify_relation_strict

from agh.decision import DecisionProblem
from agh.decision_mother import MotherReport, verify_mother_report
from agh.decision_tools import run_verified_tool_decision


def run() -> dict:
    cases = load_record_cases()
    rows = []
    for case in cases:
        problem = DecisionProblem(
            case["question"], tuple((o["option_id"], o["label"]) for o in case["options"]),
            tuple((c["criterion_id"], c["description"]) for c in case["criteria"]),
            tuple((r["source_ref"], r["text"]) for r in case["sources"]),
        )

        def verify(o, c, stance, ref, quote, case=case):
            return verify_relation_strict(case, o, c, stance, ref, quote)

        gold = derive_gold(case)
        for route in ("single", "mother"):
            result = run_verified_tool_decision(problem, verify, route=route)
            report = result.decision
            model_tokens = report.spent_tokens if isinstance(report, MotherReport) else report.known_tokens
            replay = None
            if isinstance(report, MotherReport):
                replay = verify_mother_report(
                    problem.mother_task(), report,
                    verifier=lambda _, claim: verify(claim.option, claim.criterion, claim.stance,
                                                      claim.source_id, claim.quote),
                )
            rows.append({
                "case_id": case["case_id"], "route": route, "domain": case["domain"],
                "decision": result.option_id, "expected_decision": gold["option_id"],
                "correct": result.option_id == gold["option_id"],
                "missing": list(result.missing_keys), "expected_missing": gold["missing"],
                "conflicts": list(result.conflict_keys), "expected_conflicts": gold["conflicts"],
                "coverage_complete": result.coverage_complete, "probes": result.probe_calls,
                "rechecks": result.independent_rechecks, "unresolved": list(result.unresolved_keys),
                "model_tokens": model_tokens, "mother_replay": replay,
            })
            # Retain the typed result to exercise deterministic serialization.
            json.dumps(asdict(result), ensure_ascii=False, allow_nan=False)
    summary = {}
    for route in ("single", "mother"):
        group = [r for r in rows if r["route"] == route]
        summary[route] = {
            "cases": len(group), "correct": sum(r["correct"] for r in group),
            "missing_exact": sum(r["missing"] == r["expected_missing"] for r in group),
            "conflict_exact": sum(r["conflicts"] == r["expected_conflicts"] for r in group),
            "complete_scans": sum(r["coverage_complete"] for r in group),
            "model_tokens": sum(r["model_tokens"] for r in group),
            "verifier_probes": sum(r["probes"] for r in group),
            "independent_rechecks": sum(r["rechecks"] for r in group),
            "mother_replay": sum(r["mother_replay"] is True for r in group),
        }
    return {"schema": "agh.decision6-tool-records/1", "corpus_sha256": FROZEN_SHA256,
            "kind": "actual_local_execution_capture_with_deterministic_verifier_not_model_quality",
            "summary": summary, "rows": rows}


if __name__ == "__main__":
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--output", type=Path)
    args = p.parse_args()
    data = json.dumps(run(), ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    if args.output:
        args.output.write_text(data, encoding="utf-8")
    else:
        print(data, end="")
