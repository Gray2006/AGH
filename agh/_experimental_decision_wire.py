"""Experimental host adapter; not imported by AGH.

Only project already independently accepted claims to the independent evaluator.
The caller must not consume an unaudited worker's output as a final decision.
No fallback/truncation is automatic: the unchanged Python path remains authoritative.
"""

from __future__ import annotations

import struct

from agh.decision_single import SingleDecisionTask, VerifiedClaim

MAX_FRAME = 8 * 1024 * 1024
MAX_TEXT = 262_144
REASONS = (
    "verified evidence conflict",
    "required evidence missing",
    "all options contradicted by verified evidence",
    "multiple options compatible with verified evidence",
    "option not fully supported by verified evidence",
    "chosen option has no declared evidence obligation",
    "unique independently verified option",
)


class ProjectionUnavailable(ValueError):
    """Out-of-envelope/malformed projection; preserve original Python path."""


def _number(n: int) -> bytes:
    if type(n) is not int or not 0 <= n < 2**32:
        raise ProjectionUnavailable("out of range length")
    return struct.pack(">I", n)


def encode(task: SingleDecisionTask, accepted: dict[str, VerifiedClaim], repeat: int = 1) -> bytes:
    if not isinstance(task, SingleDecisionTask) or not isinstance(accepted, dict):
        raise ProjectionUnavailable("unsupported projection")
    if not 1 <= repeat <= 2048 or type(repeat) is not int:
        raise ProjectionUnavailable("out of range repeat")
    if len(task.options) > 4096 or len(task.required_claim_keys) > 65536 or len(accepted) > 16384:
        raise ProjectionUnavailable("outside prototype envelope")
    if sum(len(o.requirements) for o in task.options) > 65536:
        raise ProjectionUnavailable("too many rules")
    parts = [b"AGH1", _number(repeat)]
    size = 8

    def append(part: bytes) -> None:
        nonlocal size
        size += len(part)
        if size > MAX_FRAME:
            raise ProjectionUnavailable("outside frame envelope")
        parts.append(part)

    def text(s: str) -> None:
        if not isinstance(s, str):
            raise ProjectionUnavailable("not a string")
        try:
            raw = s.encode("utf-8")
        except UnicodeEncodeError as exc:
            raise ProjectionUnavailable("non-scalar string; use Python reference") from exc
        if len(raw) > MAX_TEXT:
            raise ProjectionUnavailable("outside text envelope")
        append(_number(len(raw)))
        append(raw)

    append(_number(len(task.required_claim_keys)))
    for key in task.required_claim_keys:
        text(key)
    append(_number(len(task.options)))
    for op in task.options:
        text(op.option_id)
        append(_number(len(op.requirements)))
        for rule in op.requirements:
            text(rule.claim_key)
            text(rule.text)
    append(_number(len(accepted)))
    for fact in accepted.values():
        if not isinstance(fact, VerifiedClaim) or fact.verdict.status != "accept":
            raise ProjectionUnavailable("only independently accepted claims")
        text(fact.candidate.claim_key)
        text(fact.candidate.text)
    if size * repeat > 128 * 1024 * 1024:
        raise ProjectionUnavailable("outside benchmark workload envelope")
    return b"".join(parts)


class _Decoder:
    def __init__(self, raw: bytes):
        self.raw = raw
        self.pos = 0

    def take(self, n: int) -> bytes:
        end = self.pos + n
        if end > len(self.raw):
            raise ProjectionUnavailable("truncated output")
        raw = self.raw[self.pos : end]
        self.pos = end
        return raw

    def byte(self) -> int:
        return self.take(1)[0]

    def count(self, limit: int) -> int:
        n = struct.unpack(">I", self.take(4))[0]
        if n > limit:
            raise ProjectionUnavailable("oversized output")
        return n

    def string(self) -> str:
        try:
            return self.take(self.count(MAX_TEXT)).decode("utf-8")
        except UnicodeDecodeError as exc:
            raise ProjectionUnavailable("invalid output text") from exc

    def strings(self, maximum: int) -> list[str]:
        return [self.string() for _ in range(self.count(maximum))]


def decode(raw: bytes):
    d = _Decoder(raw)
    status = d.byte()
    if status == 1 and len(raw) == 2:
        raise ProjectionUnavailable(f"worker rejected projection code={d.byte()}")
    if status != 0:
        raise ProjectionUnavailable("unknown worker status")
    nanos = struct.unpack(">Q", d.take(8))[0]
    reason = d.byte()
    if reason >= len(REASONS):
        raise ProjectionUnavailable("unknown reason code")
    chosen_marker = d.byte()
    if chosen_marker not in (0, 1):
        raise ProjectionUnavailable("invalid chosen marker")
    chosen = d.string() if chosen_marker == 1 else None
    pairs = [(d.string(), d.string()) for _ in range(d.count(16384))]
    result = {
        "decision": (chosen, REASONS[reason]),
        "values": dict(pairs),
        "conflicts": tuple(d.strings(16384)),
        "missing": tuple(d.strings(131072)),
        "possible": tuple(d.strings(4096)),
        "supported": tuple(d.strings(4096)),
    }
    if d.pos != len(raw) or len(result["values"]) != len(pairs):
        raise ProjectionUnavailable("malformed result")
    return result, nanos
