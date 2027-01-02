"""Offline replay of a recorded fully-accounted evaluation; no model calls."""

from __future__ import annotations

import argparse
import gzip
import hashlib
import json
import math
from pathlib import Path

from scripts.run_hive_matched import load_cases

from agh.hive_matched import summarize_matched, verify_matched_case


def same_values(expected, actual):
    """Numerical summaries tolerate only machine-rounding differences across Python versions."""
    if type(expected) is not type(actual):
        return False
    if isinstance(expected, float):
        return math.isclose(expected, actual, rel_tol=1e-12, abs_tol=1e-12)
    if isinstance(expected, dict):
        return expected.keys() == actual.keys() and all(same_values(expected[k], actual[k]) for k in expected)
    if isinstance(expected, list):
        return len(expected) == len(actual) and all(same_values(a, b) for a, b in zip(expected, actual, strict=True))
    return expected == actual


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--cases", type=Path, default=Path("data/evaluation/hive_516_holdout.jsonl"))
    parser.add_argument("--summary", type=Path, required=True)
    parser.add_argument("--trace", type=Path, nargs="+", required=True)
    args = parser.parse_args()
    summary = json.loads(args.summary.read_text(encoding="utf-8"))
    if hashlib.sha256(args.cases.read_bytes()).hexdigest() != summary["corpus_sha256"]:
        raise SystemExit("Corpus differs")
    cases = load_cases(args.cases)
    index = {c.case.case_id: (i, c) for i, c in enumerate(cases)}
    rows = []
    for path in args.trace:
        if path.suffix == ".gz":
            with gzip.open(path, "rt", encoding="utf-8") as stream:
                text = stream.read()
        else:
            text = path.read_text(encoding="utf-8")
        rows.extend(json.loads(line) for line in text.splitlines() if line)
    ids = [r["rows"][0]["case_id"] for r in rows]
    if ids != summary.get("case_ids", [c.case.case_id for c in cases]) or len(set(ids)) != len(ids):
        raise SystemExit("Trace case order or identities differ")
    for row in rows:
        n, case = index[row["rows"][0]["case_id"]]
        if not verify_matched_case(
            case,
            row,
            token_ceiling=summary["token_ceiling_per_arm"],
            output_ceiling=summary["max_completion_tokens_per_dispatch"],
            max_reads=summary["max_reads_per_arm"],
            seed=17 + 1009 * n,
        ):
            raise SystemExit(f"Replay failed: {case.case.case_id}")
    computed = summarize_matched(rows)
    if any(not same_values(summary.get(key), value) for key, value in computed.items()):
        raise SystemExit("Summary differs")
    families = {
        family: summarize_matched([r for r in rows if r["rows"][0]["family"] == family])
        for family in sorted({r["rows"][0]["family"] for r in rows})
    }
    if not same_values(summary.get("families"), families):
        raise SystemExit("Family summary differs")
    print(
        json.dumps({"verified_cases": len(rows), "model_calls": 0, "scope": "raw_output_replay_not_server_attestation"})
    )


if __name__ == "__main__":
    main()
