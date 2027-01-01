import json
from pathlib import Path

from scripts.run_decision6_tool_records import run


def test_both_routes_reproduce_independent_executed_source_summary():
    current = run()
    path = Path(__file__).resolve().parents[1] / "docs/evaluation/decision6-tool-records-result.json"
    stored = json.loads(path.read_text(encoding="utf-8"))
    assert current == stored
    for route, results in current["summary"].items():
        assert results["correct"] == results["missing_exact"] == results["conflict_exact"] == 32
        assert results["model_tokens"] == 0 and results["verifier_probes"] == 344
        if route == "mother":
            assert results["mother_replay"] == 32
