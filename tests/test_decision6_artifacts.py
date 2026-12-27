import gzip
import json
from pathlib import Path

import pytest
from scripts.evaluate_decision6 import evaluate_records, frozen_cases

ROOT = Path(__file__).resolve().parents[1] / "docs" / "evaluation"


@pytest.mark.parametrize("mode,expected", [("slots", (1.0, 1.0, 415.0)), ("claims", (0.75, 0.5, 544.5))])
def test_calibration_trace_reproduces_core_metrics(mode, expected):
    stem = ROOT / f"decision6-cal15-{mode}"
    with gzip.open(str(stem) + "-trace.jsonl.gz", "rt", encoding="utf-8") as f:
        traces = [json.loads(line) for line in f]
    manifest = json.loads(Path(str(stem) + "-manifest.json").read_text(encoding="utf-8"))
    assert manifest["case_ids"] == [trace["case_id"] for trace in traces]
    assert len(traces) == 4 and sum(t["physical_calls"] for t in traces) == 24
    assert all(t["physical_unknown_calls"] == 0 for t in traces)
    rows = [row for t in traces for row in t["rows"]]
    summary = evaluate_records(frozen_cases("calibration"), rows, resamples=100)
    stored = json.loads(Path(str(stem) + "-summary.json").read_text(encoding="utf-8"))
    actual = next(iter(summary["models"].values()))["arms"]
    original = next(iter(stored["models"].values()))["arms"]
    for arm in actual:
        assert actual[arm] == original[arm]
    assert (actual["route_a"]["accuracy"], actual["route_b"]["accuracy"],
            actual["route_b"]["mean_actual_tokens"]) == expected
    assert actual["route_b"]["missing_detection_exact"] == 0
    assert not summary["major_release_gate_complete"]
