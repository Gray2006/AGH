"""Security and structure regressions reproduced on the 5.15 candidate.

Legacy strings are assembled independently of the signers under test to verify
migration compatibility, not merely roundtrips.
"""
from __future__ import annotations

import math

import pytest
from pydantic import ValidationError

from agh.contracts import (
    AbstractSignature,
    GestaltReconstruction,
    SettlementMessage,
    SignedEnvelope,
    Skeleton,
    SkeletonMove,
    TrustLevel,
)
from agh.crypto import (
    EnvelopeVerifier,
    KeyRing,
    ProvenanceError,
    ProvenanceGateway,
    SettlementVerifier,
    sign_settlement,
    sign_with,
)
from agh.verifier import StructuralVerifier

KID = "gw-demo"
JUDGE = "a" * 64
FIXED_NOW = 1234


def _ring(kind: str = "hmac") -> KeyRing:
    if kind == "ed25519":
        return KeyRing.with_ed25519(KID, b"\x01" * 32)
    return KeyRing.with_secret(KID, b"test-crypto-regression")


def _envelope(ring: KeyRing, parent: str | None = None, producer: str = "source") -> SignedEnvelope:
    gateway = ProvenanceGateway(
        ring, KID, clock=lambda: FIXED_NOW, nonce_source=lambda: "nonce-test"
    )
    return gateway.issue(
        payload={"fact": "verified"}, producer_id=producer, producer_kind="child",
        parent_contract_id=parent, trust=TrustLevel.LOCAL, event_id="event-test",
    )


def _verify(ring: KeyRing, envelope: SignedEnvelope):
    return EnvelopeVerifier(ring, clock=lambda: FIXED_NOW).verify(envelope)


def _replace_wire(envelope: SignedEnvelope, **changes: object) -> SignedEnvelope:
    data = envelope.model_dump(mode="json")
    data["provenance"].update(changes)
    return SignedEnvelope.model_validate(data)


def _legacy_envelope(ring: KeyRing, parent: str | None, producer: str = "source") -> SignedEnvelope:
    envelope = _envelope(ring, parent, producer)
    p = envelope.provenance
    body = "|".join([
        p.kid, p.event_id, p.producer_id, p.producer_kind, p.parent_contract_id or "-",
        str(p.trust), str(p.issued_at_ms), str(p.seq), p.nonce, p.payload_sha256,
    ])
    return _replace_wire(envelope, sig=sign_with(ring.get(KID), body))


@pytest.mark.parametrize("kind", ["hmac", "ed25519"])
@pytest.mark.parametrize("parent", [None, "", "-", "parent|child"])
def test_v2_binds_parent_distinctly(kind: str, parent: str | None) -> None:
    ring = _ring(kind)
    envelope = _envelope(ring, parent)
    assert envelope.provenance.sig.startswith("v2:")
    assert _verify(ring, envelope).parent_contract_id == parent
    for other in (None, "", "-", "parent|child"):
        if other == parent:
            continue
        with pytest.raises(ProvenanceError, match="bad_sig"):
            _verify(ring, _replace_wire(envelope, parent_contract_id=other))


@pytest.mark.parametrize("kind", ["hmac", "ed25519"])
def test_unambiguous_historical_provenance_survives(kind: str) -> None:
    ring = _ring(kind)
    envelope = _legacy_envelope(ring, "historical-parent")
    assert not envelope.provenance.sig.startswith("v2:")
    assert _verify(ring, envelope).parent_contract_id == "historical-parent"


@pytest.mark.parametrize("parent", [None, "", "-", "parent|child"])
def test_ambiguous_historical_provenance_requires_reissue(parent: str | None) -> None:
    ring = _ring()
    with pytest.raises(ProvenanceError, match="bad_sig"):
        _verify(ring, _legacy_envelope(ring, parent))


def test_historical_provenance_with_ambiguous_separator_rejected() -> None:
    ring = _ring()
    with pytest.raises(ProvenanceError, match="bad_sig"):
        _verify(ring, _legacy_envelope(ring, "safe-parent", "source|child"))
    envelope = _envelope(ring, "safe-parent", "source|child")
    assert _verify(ring, envelope).producer_id == "source|child"


@pytest.mark.parametrize("kind", ["hmac", "ed25519"])
def test_v2_sig_prefix_cannot_be_stripped_or_relabelled(kind: str) -> None:
    ring = _ring(kind)
    envelope = _envelope(ring, "safe-parent")
    for sig in (envelope.provenance.sig[3:], "v9:" + envelope.provenance.sig[3:], "坏" * 32):
        with pytest.raises(ProvenanceError, match="bad_sig"):
            _verify(ring, _replace_wire(envelope, sig=sig))


def _settlement(ring: KeyRing, amount: float) -> SettlementMessage:
    return sign_settlement(
        keyring=ring, kid=KID, settlement_id="run-1", epoch=1, seq=2,
        judge_version_hash=JUDGE, amount_usd=amount, nonce="nonce-settlement",
    )


def _legacy_settlement(ring: KeyRing, amount: float) -> SettlementMessage:
    msg = _settlement(ring, amount)
    body = "|".join([
        msg.kid, msg.settlement_id, str(msg.epoch), str(msg.seq), msg.nonce,
        msg.judge_version_hash, f"{msg.amount_usd:.6f}",
    ])
    return msg.model_copy(update={"sig": sign_with(ring.get(KID), body)})


@pytest.mark.parametrize("kind", ["hmac", "ed25519"])
def test_settlement_precise_amount_bound_across_serialization(kind: str) -> None:
    ring = _ring(kind)
    msg = _settlement(ring, 1.0000001)
    assert msg.sig.startswith("v2:")
    SettlementVerifier(ring, JUDGE).verify(SettlementMessage.model_validate_json(msg.model_dump_json()))
    for new_value in (1.0000002, 1.0, math.nextafter(msg.amount_usd, math.inf)):
        changed = msg.model_copy(update={"amount_usd": new_value})
        with pytest.raises(ProvenanceError, match="bad_settlement_sig"):
            SettlementVerifier(ring, JUDGE).verify(changed)


@pytest.mark.parametrize("amount", [0.0, 0.5, 1.0000001])
def test_ambiguous_legacy_rounded_money_requires_reissue(amount: float) -> None:
    ring = _ring()
    with pytest.raises(ProvenanceError, match="bad_settlement_sig"):
        SettlementVerifier(ring, JUDGE).verify(_legacy_settlement(ring, amount))


def test_nonambiguous_legacy_settlement_amount_can_still_verify() -> None:
    # At this large finite magnitude, positive adjacent floats are separated
    # by more than a micro-dollar, so the original six-place string is unique.
    # This is a compatibility test, not a payment recommendation.
    ring = _ring()
    msg = _legacy_settlement(ring, 1e12)
    SettlementVerifier(ring, JUDGE).verify(msg)
    with pytest.raises(ProvenanceError, match="bad_settlement_sig"):
        SettlementVerifier(ring, JUDGE).verify(
            msg.model_copy(update={"amount_usd": math.nextafter(msg.amount_usd, math.inf)})
        )


@pytest.mark.parametrize("amount", [math.nan, math.inf, -math.inf])
def test_nonfinite_settlement_rejected_at_wire_boundary(amount: float) -> None:
    ring = _ring()
    with pytest.raises(ValidationError):
        _settlement(ring, amount)


def _skeleton(*, nodes=None, edges=None, target="C") -> Skeleton:
    return Skeleton(
        skeleton_id="s", nodes=nodes or ["M", "P", "C", "Q"],
        edges=edges or [("M", "P"), ("P", "C")], moves=[SkeletonMove(node=target, vertical=True)],
    )


def _candidate(*, parts=None, edges=None, features=(), skeleton_id="s") -> GestaltReconstruction:
    return GestaltReconstruction(
        child_id="c", contract_id="ct", skeleton_id=skeleton_id,
        parts=parts or ["M", "P", "C"], signature=AbstractSignature(signature_id="sig", features=list(features)),
        self_confidence=1.0, content={"edges": edges or []},
    )


@pytest.mark.parametrize("edges,features", [
    ([["Q", "C"]], ()),
    ([["C", "P"]], ()),
    ([["unknown", "C"]], ()),
    ([], ("Q-C",)),
    ([], ("unknown-C",)),
    (42, ()),
])
def test_structural_verifier_rejects_unrelated_reversed_and_malformed_edges(edges, features) -> None:
    assert StructuralVerifier().score(_candidate(edges=edges, features=features), _skeleton()) == 0.0


def test_structural_verifier_accepts_contextual_parent_edge_and_rejects_wrong_skeleton() -> None:
    # P can be a referenced parent, rather than a covered part; that is the
    # existing vertical-support definition validated by the calibration fixture.
    s = _skeleton()
    c = _candidate(parts=["C"], edges=[["P", "C"]])
    assert StructuralVerifier().score(c, s) == 1.0
    assert StructuralVerifier().score(c.model_copy(update={"skeleton_id": "wrong"}), s) == 0.0


def test_hyphenated_features_only_count_with_unambiguous_node_split() -> None:
    s = _skeleton(nodes=["p-x", "c"], edges=[("p-x", "c")], target="c")
    c = _candidate(parts=["c"], features=["p-x-c"])
    assert StructuralVerifier().score(c, s) == 1.0
    ambiguous = _skeleton(nodes=["p-x", "c", "p", "x-c"], edges=[("p-x", "c")], target="c")
    assert StructuralVerifier().score(c, ambiguous) == 0.0
    assert StructuralVerifier().score(_candidate(parts=["c"], edges=[["p-x", "c"]]), ambiguous) == 1.0
