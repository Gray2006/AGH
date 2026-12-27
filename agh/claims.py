"""跨组织声明与透明日志（SCITT 方向的最小实现）。

- Statement：签发方对某主体的一条声明，带 payload 哈希与签名；
- TransparencyLog：Merkle 树，append 后给出包含证明，树头可签名；
- 验证：声明签名 + 包含证明 + 树头签名，三方对上才算成立。

不实现 SCITT 的 CBOR/COSE 编码，也不做跨日志一致性证明；接口留在这里，
需要时把编码层换掉即可。
"""

from __future__ import annotations

import hashlib
import time
from collections.abc import Callable
from dataclasses import dataclass
from threading import RLock
from typing import Any

from .crypto import Key, canonical_bytes, sha256_hex, sign_with, verify_with


def _leaf_hash(value: str) -> str:
    return hashlib.sha256(("leaf:" + value).encode("utf-8")).hexdigest()


def _node_hash(left: str, right: str) -> str:
    return hashlib.sha256(("node:" + left + right).encode("utf-8")).hexdigest()


def merkle_root(leaves: list[str]) -> str:
    if not leaves:
        return hashlib.sha256(b"empty").hexdigest()
    level = [_leaf_hash(x) for x in leaves]
    while len(level) > 1:
        if len(level) % 2 == 1:
            level.append(level[-1])
        level = [_node_hash(level[i], level[i + 1]) for i in range(0, len(level), 2)]
    return level[0]


def inclusion_proof(leaves: list[str], index: int) -> list[dict[str, str]]:
    if not 0 <= index < len(leaves):
        raise IndexError("index 越界")
    level = [_leaf_hash(x) for x in leaves]
    idx = index
    proof: list[dict[str, str]] = []
    while len(level) > 1:
        if len(level) % 2 == 1:
            level.append(level[-1])
        sibling = idx ^ 1
        proof.append({"side": "left" if sibling < idx else "right", "hash": level[sibling]})
        level = [_node_hash(level[i], level[i + 1]) for i in range(0, len(level), 2)]
        idx //= 2
    return proof


def _digest(value: Any) -> bool:
    return isinstance(value, str) and len(value) == 64 and all(c in "0123456789abcdef" for c in value)


def verify_inclusion(
    leaf: str, proof: list[dict[str, str]], root: str, *, index: int | None = None, size: int | None = None
) -> bool:
    """Verify membership; pass both index and size to verify the exact position and tree shape."""
    if not isinstance(leaf, str) or not isinstance(proof, list) or not _digest(root):
        return False
    if (index is None) != (size is None):
        return False
    if size is not None and (type(index) is not int or type(size) is not int or not 0 <= index < size):
        return False
    try:
        current = _leaf_hash(leaf)
    except UnicodeError:
        return False
    for step in proof:
        if not isinstance(step, dict) or step.get("side") not in ("left", "right") or not _digest(step.get("hash")):
            return False
        side, sibling = step["side"], step["hash"]
        if size is not None:
            if size <= 1 or side != ("left" if index % 2 else "right"):
                return False
            if index == size - 1 and size % 2 and sibling != current:
                return False
            index //= 2
            size = (size + 1) // 2
        current = _node_hash(sibling, current) if side == "left" else _node_hash(current, sibling)
    return current == root and (size is None or size == 1)


@dataclass(frozen=True)
class Statement:
    statement_id: str
    issuer: str
    subject: str
    claim: str
    payload_sha256: str
    issued_at_ms: int
    kid: str
    sig: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "statement_id": self.statement_id,
            "issuer": self.issuer,
            "subject": self.subject,
            "claim": self.claim,
            "payload_sha256": self.payload_sha256,
            "issued_at_ms": self.issued_at_ms,
            "kid": self.kid,
            "sig": self.sig,
        }


def _statement_message(s: Statement) -> str:
    return "|".join([s.statement_id, s.issuer, s.subject, s.claim, s.payload_sha256, str(s.issued_at_ms), s.kid])


def _statement_fields(s: Statement) -> list[str]:
    return [s.statement_id, s.issuer, s.subject, s.claim, s.kid]


def _utf8(value: Any) -> bool:
    if not isinstance(value, str):
        return False
    try:
        value.encode("utf-8")
    except UnicodeError:
        return False
    return True


def _valid_statement(s: Statement) -> bool:
    return (
        isinstance(s, Statement)
        and all(_utf8(v) for v in _statement_fields(s))
        and type(s.issued_at_ms) is int
        and s.issued_at_ms >= 0
        and _digest(s.payload_sha256)
        and isinstance(s.sig, str)
    )


def _statement_v2(s: Statement) -> str:
    fields = {k: v for k, v in s.as_dict().items() if k != "sig"}
    return canonical_bytes({"domain": "agh-statement-v2", **fields}).decode()


def _valid_key_at(key: Key, kid: str, issued_at: int) -> bool:
    return key.kid == kid and not key.revoked and (key.not_after_ms is None or issued_at <= key.not_after_ms)


def sign_statement(
    key: Key,
    *,
    statement_id: str,
    issuer: str,
    subject: str,
    claim: str,
    payload: Any,
    issued_at_ms: int | None = None,
) -> Statement:
    base = Statement(
        statement_id=statement_id,
        issuer=issuer,
        subject=subject,
        claim=claim,
        payload_sha256=sha256_hex(payload),
        issued_at_ms=issued_at_ms if issued_at_ms is not None else int(time.time() * 1000),
        kid=key.kid,
        sig="",
    )
    if not _valid_statement(base) or not _valid_key_at(key, base.kid, base.issued_at_ms):
        raise ValueError("invalid statement or signing key")
    # Preserve existing unambiguous signatures. Free-form fields with separators
    # require an explicitly versioned, canonical encoding.
    sig = (
        "v2:" + sign_with(key, _statement_v2(base))
        if any("|" in field for field in _statement_fields(base))
        else sign_with(key, _statement_message(base))
    )
    return Statement(**{**base.as_dict(), "sig": sig})


def _verify_signature(key: Key, message: str, sig: str) -> bool:
    length = 128 if key.kind == "ed25519" else 64
    return len(sig) == length and all(c in "0123456789abcdef" for c in sig) and verify_with(key, message, sig)


def verify_statement(key: Key, statement: Statement) -> bool:
    if not _valid_statement(statement) or not _valid_key_at(key, statement.kid, statement.issued_at_ms):
        return False
    if statement.sig.startswith("v2:"):
        return _verify_signature(key, _statement_v2(statement), statement.sig[3:])
    if any("|" in field for field in _statement_fields(statement)):
        return False  # ambiguous legacy tuple cannot be authenticated
    return _verify_signature(key, _statement_message(statement), statement.sig)


def _head_message(head: dict[str, Any]) -> str:
    if head.get("scheme") == "agh-head-v2":
        return canonical_bytes(
            {
                "scheme": head["scheme"],
                "root": head["root"],
                "size": head["size"],
                "issued_at_ms": head["issued_at_ms"],
                "kid": head["kid"],
            }
        ).decode()
    return f"{head['root']}|{head['size']}|{head['issued_at_ms']}"


def _verify_head(key: Key, head: dict[str, Any]) -> bool:
    if (
        not isinstance(head, dict)
        or not _digest(head.get("root"))
        or type(head.get("size")) is not int
        or head["size"] < 0
        or type(head.get("issued_at_ms")) is not int
        or head["issued_at_ms"] < 0
        or not _utf8(head.get("kid"))
        or not isinstance(head.get("sig"), str)
        or head.get("scheme") not in (None, "agh-head-v2")
        or not _valid_key_at(key, head["kid"], head["issued_at_ms"])
    ):
        return False
    return _verify_signature(key, _head_message(head), head["sig"])


def verify_receipt(
    statement: Statement, payload: Any, receipt: dict[str, Any], *, issuer_key: Key, log_key: Key
) -> bool:
    """Offline verification of payload, issuer signature, signed tree size and indexed membership.

    Keys must be obtained independently of the receipt. This attests inclusion, not claim truth
    or freshness/consistency with a later tree head.
    """
    if not isinstance(receipt, dict) or not verify_statement(issuer_key, statement):
        return False
    head = receipt.get("head")
    if not _verify_head(log_key, head) or head.get("scheme") != "agh-head-v2":
        return False
    try:
        if sha256_hex(payload) != statement.payload_sha256:
            return False
    except (TypeError, ValueError):
        return False
    return verify_inclusion(
        canonical_bytes(statement.as_dict()).decode(),
        receipt.get("proof"),
        head["root"],
        index=receipt.get("index"),
        size=head["size"],
    )


class TransparencyLog:
    """只追加的 Merkle 日志；树头可签名。"""

    def __init__(self, key: Key, clock: Callable[[], int] | None = None) -> None:
        self.key = key
        self._clock = clock or (lambda: int(time.time() * 1000))
        # Levels contain actual nodes only, not duplicated padding nodes.
        self._levels: list[list[str]] = [[]]
        self._lock = RLock()

    @property
    def size(self) -> int:
        with self._lock:
            return len(self._levels[0])

    def append(self, statement: Statement) -> int:
        leaf = _leaf_hash(canonical_bytes(statement.as_dict()).decode("utf-8"))
        with self._lock:
            index = len(self._levels[0])
            self._levels[0].append(leaf)
            level, idx = 0, index
            while len(self._levels[level]) > 1:
                nodes = self._levels[level]
                left = idx - idx % 2
                parent = _node_hash(nodes[left], nodes[min(left + 1, len(nodes) - 1)])
                idx //= 2
                level += 1
                if level == len(self._levels):
                    self._levels.append([])
                parents = self._levels[level]
                if idx == len(parents):
                    parents.append(parent)
                else:
                    parents[idx] = parent
            return index

    def root(self) -> str:
        with self._lock:
            return self._levels[-1][0] if self._levels[0] else merkle_root([])

    def prove(self, index: int) -> list[dict[str, str]]:
        with self._lock:
            if type(index) is not int or not 0 <= index < self.size:
                raise IndexError("index 越界")
            proof = []
            for nodes in self._levels[:-1]:
                sibling = index ^ 1
                proof.append(
                    {"side": "left" if sibling < index else "right", "hash": nodes[min(sibling, len(nodes) - 1)]}
                )
                index //= 2
            return proof

    def verify_entry(self, statement: Statement, index: int) -> bool:
        leaf = canonical_bytes(statement.as_dict()).decode("utf-8")
        with self._lock:
            return verify_inclusion(leaf, self.prove(index), self.root(), index=index, size=self.size)

    def _signed_head(self, *, versioned: bool) -> dict[str, Any]:
        head = {"root": self.root(), "size": self.size, "issued_at_ms": self._clock(), "kid": self.key.kid}
        if (
            type(head["issued_at_ms"]) is not int
            or head["issued_at_ms"] < 0
            or not _utf8(self.key.kid)
            or not _valid_key_at(self.key, self.key.kid, head["issued_at_ms"])
        ):
            raise ValueError("invalid signing key or clock")
        if versioned:
            head["scheme"] = "agh-head-v2"
        head["sig"] = sign_with(self.key, _head_message(head))
        return head

    def signed_head(self) -> dict[str, Any]:
        """Legacy head format retained; use receipt() for a key-bound signed head."""
        with self._lock:
            return self._signed_head(versioned=False)

    def verify_head(self, head: dict[str, Any]) -> bool:
        return _verify_head(self.key, head)

    def receipt(self, index: int) -> dict[str, Any]:
        """Generate a portable proof and signed head from one append-consistent snapshot."""
        with self._lock:
            return {"index": index, "proof": self.prove(index), "head": self._signed_head(versioned=True)}


__all__ = [
    "Statement",
    "TransparencyLog",
    "inclusion_proof",
    "merkle_root",
    "sign_statement",
    "verify_inclusion",
    "verify_receipt",
    "verify_statement",
]
