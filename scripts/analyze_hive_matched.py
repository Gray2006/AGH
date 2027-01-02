"""Paired bootstrap screening intervals from replayable model traces."""

from __future__ import annotations

import argparse
import gzip
import json
from dataclasses import asdict
from pathlib import Path

from agh.evalstats import paired_bootstrap_ci

PAIRS = (
    ("fixed_hive", "fixed_union"),
    ("adaptive", "single"),
    ("adaptive", "same_view_vote"),
    ("adaptive", "fixed_hive"),
)


def intervals(rows):
    result = {}
    paired = [{r["arm"]: r for r in item["rows"]} for item in rows]
    for left, right in PAIRS:
        pairs = [(pair[left], pair[right]) for pair in paired]
        if any(a["case_id"] != b["case_id"] for a, b in pairs):
            raise ValueError("unpaired case")
        quality = [a["shape_f1"] - b["shape_f1"] for a, b in pairs]
        costs = [a["known_tokens"] - b["known_tokens"] for a, b in pairs]
        observed_cost = all(a["accounting_valid"] and b["accounting_valid"] for a, b in pairs)
        result[f"{left}_vs_{right}"] = {
            "paired_f1_delta_95pct": asdict(paired_bootstrap_ci(quality, resamples=10000, seed=516)),
            "paired_token_delta_95pct": asdict(paired_bootstrap_ci(costs, resamples=10000, seed=516))
            if observed_cost
            else None,
        }
    return result


def main() -> None:
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--trace", type=Path, required=True)
    p.add_argument("--output", type=Path)
    args = p.parse_args()
    if args.trace.suffix == ".gz":
        with gzip.open(args.trace, "rt", encoding="utf-8") as f:
            rows = [json.loads(line) for line in f if line.strip()]
    else:
        rows = [json.loads(line) for line in args.trace.read_text(encoding="utf-8").splitlines() if line]
    if not rows or len({r["rows"][0]["case_id"] for r in rows}) != len(rows):
        raise ValueError("missing or duplicate cases")
    report = {
        "scope": "exploratory paired case bootstrap; no multiple-comparison significance claim",
        "cases": len(rows),
        "overall": intervals(rows),
        "families": {
            family: intervals([r for r in rows if r["rows"][0]["family"] == family])
            for family in sorted({r["rows"][0]["family"] for r in rows})
        },
    }
    text = json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False)
    if args.output:
        args.output.write_text(text + "\n", encoding="utf-8")
    else:
        print(text)


if __name__ == "__main__":
    main()
