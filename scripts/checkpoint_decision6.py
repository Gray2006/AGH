"""Audit and archive immutable evaluation checkpoints without running a model.

A receipt binds the manifest and original trace bytes. It is not a signature,
proof of model execution, or a recovery of lost bytes. Partial final lines
are retained in archives but are never accepted as resumable checkpoints.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import tempfile
import zipfile
from pathlib import Path
from typing import Any


def _digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _strict_json(data: bytes) -> Any:
    def pairs(items):
        result = {}
        for key, value in items:
            if key in result:
                raise ValueError("duplicate JSON key")
            result[key] = value
        return result

    def invalid(value):
        raise ValueError(f"invalid JSON constant: {value}")

    return json.loads(data.decode("utf-8"), object_pairs_hook=pairs, parse_constant=invalid)


def audit(manifest: bytes, trace: bytes, previous: dict[str, Any] | None = None) -> dict[str, Any]:
    """Check completed rows are a strict ordered prefix and match prior bytes."""
    meta = _strict_json(manifest)
    if not isinstance(meta, dict):
        raise ValueError("invalid manifest object")
    cases = meta.get("case_ids")
    arms = meta.get("arm_order")
    model = meta.get("model_id")
    if (not isinstance(cases, list) or not cases or any(type(c) is not str or not c for c in cases)
            or len(set(cases)) != len(cases)
            or arms != ["greedy", "verified_one", "fixed", "route_a", "route_b"]
            or not isinstance(model, str) or not model):
        raise ValueError("invalid manifest case/arm/model fields")
    # Split on newline bytes, not Unicode line separators inside JSON strings.
    offset = trace.rfind(b"\n") + 1
    prefix, tail = trace[:offset], trace[offset:]
    lines = prefix.split(b"\n")[:-1]
    if len(lines) > len(cases):
        raise ValueError("trace exceeds manifest")
    unknown = known = calls = 0
    for case, line in zip(cases, lines, strict=False):
        entry = _strict_json(line)
        if not isinstance(entry, dict) or entry.get("case_id") != case:
            raise ValueError("trace is not the ordered manifest prefix")
        rows = entry.get("rows")
        if (not isinstance(rows, list) or len(rows) != len(arms)
                or any(not isinstance(row, dict) or row.get("case_id") != case
                       or row.get("model_id") != model or row.get("arm") != arm
                       for arm, row in zip(arms, rows, strict=True))):
            raise ValueError("trace row/arm/model mismatch")
        counts = [entry.get(key) for key in ("physical_calls", "physical_known_tokens", "physical_unknown_calls")]
        if any(type(n) is not int or n < 0 for n in counts) or counts[2] > counts[0]:
            raise ValueError("invalid physical usage counters")
        calls += counts[0]
        known += counts[1]
        unknown += counts[2]
    if previous is not None:
        size = previous.get("prefix_bytes")
        rows = previous.get("completed_cases")
        if (previous.get("schema") != "agh.decision6-checkpoint/1"
                or previous.get("manifest_sha256") != _digest(manifest)
                or type(size) is not int or not 0 <= size <= offset
                or type(rows) is not int or not 0 <= rows <= len(lines)
                or trace[:size].count(b"\n") != rows or (size and trace[size - 1:size] != b"\n")
                or previous.get("prefix_sha256") != _digest(trace[:size])):
            raise ValueError("prior checkpoint prefix was modified or lost")
    return {
        "schema": "agh.decision6-checkpoint/1", "manifest_sha256": _digest(manifest),
        "trace_sha256": _digest(trace), "trace_bytes": len(trace),
        "prefix_sha256": _digest(prefix), "prefix_bytes": len(prefix),
        "completed_cases": len(lines), "total_cases": len(cases),
        "tail_bytes": len(tail), "resume_safe": not tail,
        "complete": len(lines) == len(cases) and not tail,
        "physical_calls": calls, "physical_known_tokens": known, "physical_unknown_calls": unknown,
    }


def archive(manifest: bytes, trace: bytes, destination: Path, previous: dict[str, Any] | None = None):
    """Create a no-overwrite atomic archive, retaining even an incomplete tail."""
    receipt = audit(manifest, trace, previous)
    destination = Path(destination)
    with tempfile.NamedTemporaryFile(dir=destination.parent, prefix=".checkpoint-", delete=False) as temp:
        temporary = Path(temp.name)
    try:
        with zipfile.ZipFile(temporary, "w", compression=zipfile.ZIP_DEFLATED) as bundle:
            bundle.writestr("manifest.json", manifest)
            bundle.writestr("trace.jsonl", trace)
            bundle.writestr("receipt.json", json.dumps(receipt, sort_keys=True) + "\n")
        with temporary.open("rb+") as file:
            os.fsync(file.fileno())
        # Publish only a finished file; existing archives are never overwritten.
        os.link(temporary, destination)
    finally:
        temporary.unlink(missing_ok=True)
    return receipt


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--manifest", required=True, type=Path)
    parser.add_argument("--trace", required=True, type=Path)
    parser.add_argument("--previous-receipt", type=Path)
    parser.add_argument("--archive", type=Path)
    args = parser.parse_args()
    manifest, trace = args.manifest.read_bytes(), args.trace.read_bytes()
    previous = _strict_json(args.previous_receipt.read_bytes()) if args.previous_receipt else None
    result = archive(manifest, trace, args.archive, previous) if args.archive else audit(manifest, trace, previous)
    print(json.dumps(result, indent=2, sort_keys=True))
    return 0 if result["resume_safe"] else 2


if __name__ == "__main__":
    raise SystemExit(main())
