import gzip
import json
import zipfile
from pathlib import Path

import pytest
from scripts.checkpoint_decision6 import archive, audit

ROOT = Path(__file__).resolve().parents[1] / "docs" / "evaluation"
STEM = ROOT / "decision6-holdout-qwen15b"


@pytest.fixture(scope="module")
def real_run():
    return (Path(str(STEM) + "-manifest.json").read_bytes(),
            gzip.decompress(Path(str(STEM) + "-trace.jsonl.gz").read_bytes()))


def test_original_archive_and_progressive_prefix_preserve_unknown_usage(real_run, tmp_path):
    manifest, trace = real_run
    prefix = b"".join(trace.splitlines(keepends=True)[:79])
    earlier = audit(manifest, prefix)
    result = archive(manifest, trace, tmp_path / "run.zip", earlier)
    assert result["complete"] and result["completed_cases"] == 100
    assert result["physical_calls"] == 599 and result["physical_unknown_calls"] == 1
    with zipfile.ZipFile(tmp_path / "run.zip") as bundle:
        assert bundle.read("manifest.json") == manifest
        assert bundle.read("trace.jsonl") == trace
        assert json.loads(bundle.read("receipt.json")) == result
    with pytest.raises(FileExistsError):
        archive(manifest, prefix, tmp_path / "run.zip")


def test_partial_tail_preserved_but_not_resumable(real_run, tmp_path):
    manifest, trace = real_run
    end = trace.index(b"\n") + 1
    partial = trace[:end + 17]
    result = archive(manifest, partial, tmp_path / "partial.zip")
    assert result["tail_bytes"] == 17 and result["completed_cases"] == 1
    assert not result["resume_safe"] and not result["complete"]
    with zipfile.ZipFile(tmp_path / "partial.zip") as bundle:
        assert bundle.read("trace.jsonl") == partial


@pytest.mark.parametrize("kind", ["duplicate", "foreign", "reorder", "row", "unknown", "extra", "duplicate-key"])
def test_rejects_malformed_trace(real_run, kind):
    manifest, trace = real_run
    lines = trace.split(b"\n")[:-1]
    row = json.loads(lines[0])
    if kind == "duplicate":
        bad = lines[0] + b"\n" + lines[0] + b"\n"
    elif kind == "reorder":
        bad = lines[1] + b"\n"
    elif kind == "extra":
        bad = trace + lines[0] + b"\n"
    elif kind == "duplicate-key":
        bad = b'{"case_id":"D6H-001",' + lines[0][1:] + b"\n"
    else:
        if kind == "foreign":
            row["case_id"] = "foreign"
        elif kind == "row":
            row["rows"][0]["model_id"] = "different"
        else:
            row["physical_unknown_calls"] = row["physical_calls"] + 1
        bad = json.dumps(row).encode() + b"\n"
    with pytest.raises(ValueError):
        audit(manifest, bad)


def test_rejects_history_rewrite_truncation_or_changed_manifest(real_run):
    manifest, trace = real_run
    prefix = b"".join(trace.splitlines(keepends=True)[:2])
    receipt = audit(manifest, prefix)
    altered = trace.replace(b'"physical_known_tokens":', b'"physical_known_tokens" :', 1)
    assert altered != trace
    for m, t in [(manifest, altered), (manifest, b""), (manifest + b"\n", trace)]:
        with pytest.raises(ValueError, match="prior checkpoint"):
            audit(m, t, receipt)
