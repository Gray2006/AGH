"""The committed real-model results must reproduce without any model endpoint."""

from __future__ import annotations

import gzip
import hashlib
import json
from pathlib import Path

import pytest
from scripts.analyze_hive_matched import intervals
from scripts.run_hive_matched import load_cases
from scripts.verify_hive_matched import same_values

from agh.hive_matched import summarize_matched, verify_matched_case

ROOT = Path(__file__).resolve().parent.parent
CORPUS = ROOT / "data/evaluation/hive_516_holdout.jsonl"


@pytest.mark.parametrize("name", ["qwen05b", "qwen15b"])
def test_real_model_evidence_replays_and_summary_matches(name):
    prefix = ROOT / f"docs/evaluation/hive-516-{name}"
    summary = json.loads(Path(f"{prefix}-summary.json").read_text(encoding="utf-8"))
    assert summary["corpus_sha256"] == hashlib.sha256(CORPUS.read_bytes()).hexdigest()
    with gzip.open(f"{prefix}-trace.jsonl.gz", "rt", encoding="utf-8") as f:
        records = [json.loads(line) for line in f if line.strip()]
    cases = load_cases(CORPUS)
    index = {case.case.case_id: (i, case) for i, case in enumerate(cases)}
    assert [r["rows"][0]["case_id"] for r in records] == summary.get("case_ids", list(index))
    for record in records:
        i, case = index[record["rows"][0]["case_id"]]
        assert verify_matched_case(
            case,
            record,
            token_ceiling=summary["token_ceiling_per_arm"],
            output_ceiling=summary["max_completion_tokens_per_dispatch"],
            max_reads=summary["max_reads_per_arm"],
            seed=17 + 1009 * i,
        )
    calculated = summarize_matched(records)
    assert all(same_values(summary[key], value) for key, value in calculated.items())
    for family, expected in summary["families"].items():
        assert same_values(expected, summarize_matched([r for r in records if r["rows"][0]["family"] == family]))
    # Also replay the paired, descriptive uncertainty calculation.
    ci = json.loads(Path(f"{prefix}-intervals.json").read_text(encoding="utf-8"))
    assert same_values(ci["overall"], intervals(records))
    for family, expected in ci["families"].items():
        assert same_values(expected, intervals([r for r in records if r["rows"][0]["family"] == family]))
