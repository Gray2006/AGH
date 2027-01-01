"""Optional evidence contracts for the learning loop.

A retrieval result is not a verified fact. The source supplies candidate text
and its claimed provenance; a separate, caller-supplied verifier decides
whether to admit it. A digest binds the recorded content, not its truth.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal, Protocol


@dataclass(frozen=True)
class EvidenceCandidate:
    """A claim and the source material offered as support.

    `claim_key` is an optional caller/source-defined equivalence key (for
    example, "device.maximum-temperature"). Different accepted texts for one
    key are treated conservatively as a conflict, not silently resolved.
    Only a verifier that independently checks the claim, reference and key
    should return an accepting verdict.
    """

    text: str
    source_ref: str = ""
    evidence_text: str = ""
    claim_key: str = ""

    def __post_init__(self) -> None:
        if any(
            not isinstance(value, str) for value in (self.text, self.source_ref, self.evidence_text, self.claim_key)
        ):
            raise TypeError("evidence fields must be strings")

    @property
    def digest(self) -> str:
        payload = json.dumps(
            [self.text, self.source_ref, self.evidence_text, self.claim_key],
            ensure_ascii=True,
            separators=(",", ":"),
        )
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class EvidenceVerdict:
    """An explicit verifier decision, not automatic proof of world truth."""

    status: Literal["accept", "reject", "unresolved"]
    reason: str
    verifier_id: str = ""

    def __post_init__(self) -> None:
        if self.status not in ("accept", "reject", "unresolved"):
            raise ValueError("unknown evidence verdict")
        if not isinstance(self.reason, str) or not self.reason.strip():
            raise ValueError("evidence verdict must have an explanation")
        if not isinstance(self.verifier_id, str):
            raise TypeError("verifier_id must be a string")


EvidenceVerifier = Callable[[EvidenceCandidate], EvidenceVerdict]


class EvidenceSource(Protocol):
    @property
    def name(self) -> str: ...

    def query_evidence(self, question: str, *, limit: int = 3) -> tuple[EvidenceCandidate, ...]: ...


@dataclass(frozen=True)
class EvidenceRecord:
    candidate: EvidenceCandidate
    source: str
    query: str
    round_index: int
    status: Literal["unverified", "accepted", "rejected", "unresolved", "conflict", "duplicate", "budget"]
    reason: str
    applied: bool = False
    verdict: EvidenceVerdict | None = None

    @property
    def evidence_id(self) -> str:
        # Bind the receiving adapter as well as the claimed source reference.
        return hashlib.sha256(
            json.dumps([self.source, self.candidate.digest], ensure_ascii=True).encode("utf-8")
        ).hexdigest()


@dataclass(frozen=True)
class EvidenceCorrection:
    """An explicit invalidation of previously applied evidence."""

    evidence_id: str
    reason: str
    round_index: int | None = None


__all__ = [
    "EvidenceCandidate",
    "EvidenceCorrection",
    "EvidenceRecord",
    "EvidenceSource",
    "EvidenceVerdict",
    "EvidenceVerifier",
]
