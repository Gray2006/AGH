"""Offline portability, edge cases and strict signed evidence checks."""

from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from dataclasses import replace
from random import Random

import pytest

from agh.claims import (
    TransparencyLog,
    inclusion_proof,
    merkle_root,
    sign_statement,
    verify_inclusion,
    verify_receipt,
    verify_statement,
)
from agh.crypto import Key, KeyRing, canonical_bytes, sign_with


def keys():
    return Key("issuer", b"issuer-secret"), Key("log", b"log-secret")


def issue(key, n=1, **kwargs):
    return sign_statement(
        key,
        **{
            "statement_id": str(n),
            "issuer": "org",
            "subject": "object",
            "claim": "c",
            "payload": {"n": n},
            "issued_at_ms": 100,
            **kwargs,
        },
    )


def test_incremental_tree_matches_reference_at_every_size():
    issuer, log_key = keys()
    log = TransparencyLog(log_key, clock=lambda: 200)
    leaves = []
    rng = Random(83)
    assert log.root() == merkle_root([])
    for n in range(1, 130):
        statement = issue(issuer, rng.randrange(8))
        leaves.append(canonical_bytes(statement.as_dict()).decode())
        assert log.append(statement) == n - 1
        assert log.root() == merkle_root(leaves)
        for index in {0, n - 1, rng.randrange(n)}:
            proof = log.prove(index)
            assert proof == inclusion_proof(leaves, index)
            assert verify_inclusion(leaves[index], proof, log.root(), index=index, size=n)


@pytest.mark.parametrize("asymmetric", [False, True])
def test_portable_receipt_without_log_and_old_snapshot(asymmetric):
    issuer, log_key = keys()
    if asymmetric:
        issuer = KeyRing.with_ed25519("issuer", b"a" * 32).get("issuer")
        log_key = KeyRing.with_ed25519("log", b"b" * 32).get("log")
    log = TransparencyLog(log_key, clock=lambda: 200)
    statement = issue(issuer)
    for n in range(3):
        log.append(statement if n == 1 else issue(issuer, n))
    receipt = log.receipt(1)
    log.append(issue(issuer, 4))
    assert receipt["head"]["size"] == 3
    assert verify_receipt(
        statement,
        {"n": 1},
        receipt,
        issuer_key=replace(issuer, private_bytes=None),
        log_key=replace(log_key, private_bytes=None),
    )
    assert not verify_receipt(statement, {"n": 2}, receipt, issuer_key=issuer, log_key=log_key)


@pytest.mark.parametrize(
    "field,value",
    [
        ("index", -1),
        ("index", True),
        ("index", 3),
        ("index", 0),
        ("index", None),
        ("proof", []),
        ("proof", None),
        ("proof", [{"side": "other", "hash": "0" * 64}]),
        ("head", None),
        ("head", {"root": "0" * 64}),
    ],
)
def test_invalid_receipt_is_false_not_exception(field, value):
    issuer, log_key = keys()
    log = TransparencyLog(log_key, clock=lambda: 200)
    statements = [issue(issuer, n) for n in range(3)]
    for statement in statements:
        log.append(statement)
    receipt = log.receipt(1)
    receipt[field] = value
    assert not verify_receipt(statements[1], {"n": 1}, receipt, issuer_key=issuer, log_key=log_key)


@pytest.mark.parametrize(
    "field,value",
    [
        ("size", 4),
        ("size", True),
        ("kid", "alias"),
        ("issued_at_ms", 201),
        ("sig", "雪"),
        ("root", "0" * 64),
        ("scheme", None),
    ],
)
def test_reject_modified_signed_head(field, value):
    issuer, log_key = keys()
    log = TransparencyLog(log_key, clock=lambda: 200)
    statement = issue(issuer)
    log.append(statement)
    receipt = log.receipt(0)
    receipt["head"][field] = value
    assert not verify_receipt(statement, {"n": 1}, receipt, issuer_key=issuer, log_key=log_key)


def test_odd_padding_not_a_phantom_leaf():
    leaves = ["a", "b", "c"]
    proof = inclusion_proof(leaves, 2)
    root = merkle_root(leaves)
    assert verify_inclusion("c", proof, root, index=2, size=3)
    bad = deepcopy(proof)
    bad[0]["side"] = "left"
    assert not verify_inclusion("c", bad, root, index=3, size=3)
    assert not verify_inclusion("c", bad, root, index=2, size=3)
    assert not verify_inclusion("c", proof + proof, root, index=2, size=3)


def test_statement_separator_collision_and_legacy_compatibility():
    issuer, _ = keys()
    statement = issue(issuer, issuer="org|a", subject="b")
    assert verify_statement(issuer, statement)
    assert not verify_statement(issuer, replace(statement, issuer="org", subject="a|b"))
    legacy = issue(issuer)
    assert not legacy.sig.startswith("v2:")
    signed = sign_with(
        issuer,
        "|".join(
            [legacy.statement_id, "org", "object", "c", legacy.payload_sha256, str(legacy.issued_at_ms), legacy.kid]
        ),
    )
    assert verify_statement(issuer, replace(legacy, sig=signed))
    ambiguous = replace(legacy, issuer="org|a", subject="b")
    signed_ambiguous = sign_with(
        issuer,
        "|".join([legacy.statement_id, "org|a", "b", "c", legacy.payload_sha256, str(legacy.issued_at_ms), legacy.kid]),
    )
    assert not verify_statement(issuer, replace(ambiguous, sig=signed_ambiguous))


def test_wrong_kid_revoked_and_expired_key():
    issuer, log_key = keys()
    statement = issue(issuer)
    assert not verify_statement(replace(issuer, kid="alias"), statement)
    assert not verify_statement(replace(issuer, revoked=True), statement)
    assert not verify_statement(replace(issuer, not_after_ms=99), statement)
    assert not verify_statement(issuer, replace(statement, sig="雪"))
    log = TransparencyLog(log_key, clock=lambda: 200)
    log.append(statement)
    receipt = log.receipt(0)
    assert not verify_receipt(statement, {"n": 1}, receipt, issuer_key=issuer, log_key=replace(log_key, revoked=True))
    assert not verify_receipt(
        statement, {"n": 1}, receipt, issuer_key=issuer, log_key=replace(log_key, not_after_ms=199)
    )
    assert not verify_receipt(statement, {"n": 1}, receipt, issuer_key=issuer, log_key=replace(log_key, kid="alias"))


def test_concurrent_receipts_have_consistent_head_and_proof():
    issuer, log_key = keys()
    log = TransparencyLog(log_key, clock=lambda: 200)

    def work(n):
        statement = issue(issuer, n)
        index = log.append(statement)
        receipt = log.receipt(index)
        assert verify_receipt(statement, {"n": n}, receipt, issuer_key=issuer, log_key=log_key)
        return index, statement

    with ThreadPoolExecutor(max_workers=8) as executor:
        results = list(executor.map(work, range(100)))
    leaves = [canonical_bytes(s.as_dict()).decode() for _, s in sorted(results)]
    assert log.root() == merkle_root(leaves)
    assert log.size == 100


def test_key_alias_cannot_relabel_versioned_head():
    issuer, key = keys()
    log = TransparencyLog(key, clock=lambda: 200)
    statement = issue(issuer)
    log.append(statement)
    receipt = log.receipt(0)
    receipt["head"]["kid"] = "alias"
    assert not verify_receipt(statement, {"n": 1}, receipt, issuer_key=issuer, log_key=replace(key, kid="alias"))


def test_unpaired_unicode_is_a_rejected_receipt_not_an_exception():
    issuer, _ = keys()
    statement = issue(issuer)
    assert not verify_statement(issuer, replace(statement, claim="\ud800"))
    assert not verify_inclusion("\ud800", [], "0" * 64)
