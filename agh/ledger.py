"""预算账本（D7）。

三维预算向量；有效预留带 TTL，重复操作严格绑定同一个租约和参数。
回收的只是未占用预算；迟到的实际成本仍需如实结算。进程内原子更新。
"""

from __future__ import annotations

import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from threading import RLock
from typing import Any

from .contracts import BudgetVector


class BudgetExceeded(Exception):
    def __init__(self, needed: BudgetVector, available: BudgetVector) -> None:
        super().__init__(f"预算不足：需要 {needed.model_dump()}，可用 {available.model_dump()}")
        self.needed = needed
        self.available = available


class IdempotencyConflict(ValueError):
    """同一幂等标识或已结算租约被用于不同的交易参数。"""


@dataclass(frozen=True)
class Lease:
    lease_id: str
    owner: str
    reserved: BudgetVector
    max_tokens: int
    created_ms: int
    ttl_ms: int
    settled: bool = False

    # The lifecycle flag is updated by the ledger in place for existing
    # consumers holding the Lease reference (including AGH-CGK).
    __hash__ = None  # type: ignore[assignment]

    @property
    def expires_ms(self) -> int:
        return self.created_ms + self.ttl_ms


@dataclass
class LedgerSnapshot:
    committed: BudgetVector
    outstanding: BudgetVector
    available: BudgetVector
    active_leases: int
    violations: int


@dataclass
class LedgerViolation:
    kind: str
    owner: str
    detail: dict[str, Any] = field(default_factory=dict)


def _valid_vector(value: BudgetVector) -> BudgetVector:
    # Also reject invalid values constructed through Pydantic's bypass APIs.
    if not isinstance(value, BudgetVector):
        raise TypeError("预算必须是 BudgetVector")
    return BudgetVector.model_validate(value.model_dump())


def _positive_integer(value: int, name: str) -> None:
    if type(value) is not int or value <= 0:
        raise ValueError(f"{name} 必须是正整数")


class Ledger:
    def __init__(
        self,
        budget: BudgetVector,
        clock: Callable[[], int] | None = None,
        default_ttl_ms: int = 60_000,
    ) -> None:
        _positive_integer(default_ttl_ms, "default_ttl_ms")
        self.budget = _valid_vector(budget)
        self._clock = clock or (lambda: int(time.time() * 1000))
        self.default_ttl_ms = default_ttl_ms
        self._committed = BudgetVector()
        self._leases: dict[str, Lease] = {}
        self._active: dict[str, Lease] = {}
        self._by_key: dict[str, str] = {}
        self._settled: dict[str, BudgetVector] = {}  # lease id namespace only
        self._settlement_keys: dict[str, str] = {}  # idempotency key -> lease id
        self._settlement_refs: dict[str, str] = {}  # stable first external reference
        self._reference_owners: dict[str, str] = {}
        self._closed_reason: dict[str, str] = {}
        self.violations: list[LedgerViolation] = []
        self._lock = RLock()

    # ------------------------------------------------------------ 内部
    def _outstanding(self) -> BudgetVector:
        total = BudgetVector()
        for lease in self._active.values():
            total = total + lease.reserved
        return total

    def _available(self, outstanding: BudgetVector | None = None) -> BudgetVector:
        out = self._outstanding() if outstanding is None else outstanding
        return BudgetVector(
            compute_units=max(0.0, self.budget.compute_units - self._committed.compute_units - out.compute_units),
            wall_ms=max(0, self.budget.wall_ms - self._committed.wall_ms - out.wall_ms),
            usd=max(0.0, self.budget.usd - self._committed.usd - out.usd),
        )

    def _close(self, lease: Lease, reason: str) -> None:
        self._active.pop(lease.lease_id, None)
        self._closed_reason[lease.lease_id] = reason
        object.__setattr__(lease, "settled", True)

    def snapshot(self) -> LedgerSnapshot:
        with self._lock:
            outstanding = self._outstanding()
            return LedgerSnapshot(
                committed=self._committed,
                outstanding=outstanding,
                available=self._available(outstanding),
                active_leases=len(self._active),
                violations=len(self.violations),
            )

    # ------------------------------------------------------------ 预留
    def reserve(
        self,
        *,
        owner: str,
        reserved: BudgetVector,
        max_tokens: int,
        key: str | None = None,
        ttl_ms: int | None = None,
    ) -> Lease:
        _positive_integer(max_tokens, "max_tokens")
        ttl = self.default_ttl_ms if ttl_ms is None else ttl_ms
        _positive_integer(ttl, "ttl_ms")
        reserved = _valid_vector(reserved)
        with self._lock:
            if key is not None and key in self._by_key:
                lease = self._leases[self._by_key[key]]
                if (lease.owner, lease.reserved, lease.max_tokens, lease.ttl_ms) != (owner, reserved, max_tokens, ttl):
                    raise IdempotencyConflict("预留标识已绑定不同参数")
                return lease
            available = self._available()
            if not reserved.le(available):
                raise BudgetExceeded(reserved, available)
            lease_id = f"lease-{uuid.uuid4().hex}"
            while lease_id in self._leases:
                lease_id = f"lease-{uuid.uuid4().hex}"
            lease = Lease(
                lease_id=lease_id,
                owner=owner,
                reserved=reserved,
                max_tokens=max_tokens,
                created_ms=self._clock(),
                ttl_ms=ttl,
            )
            self._leases[lease.lease_id] = lease
            self._active[lease.lease_id] = lease
            if key is not None:
                self._by_key[key] = lease.lease_id
            return lease

    # ------------------------------------------------------------ 结算
    def settle(self, lease_id: str, actual: BudgetVector, key: str | None = None) -> BudgetVector:
        actual = _valid_vector(actual)
        with self._lock:
            lease = self._leases.get(lease_id)
            if lease is None:
                raise KeyError(f"未知租约: {lease_id}")
            if key is not None and key in self._settlement_keys and self._settlement_keys[key] != lease_id:
                raise IdempotencyConflict("结算标识已绑定不同租约")
            if lease_id in self._settled:
                previous = self._settled[lease_id]
                if actual != previous:
                    raise IdempotencyConflict("已结算租约的实际成本与原结算不符")
                if key is not None:
                    self._settlement_keys[key] = lease_id
                return previous

            # Reclaiming or releasing a lease removes its hold, not the
            # external cost of a call that actually completed afterwards.
            committed = self._committed + actual
            previous_reason = self._closed_reason.get(lease_id)
            if previous_reason in ("released", "expired"):
                self.violations.append(
                    LedgerViolation(
                        kind="late_settlement",
                        owner=lease.owner,
                        detail={"reason": previous_reason, "actual": actual.model_dump()},
                    )
                )
            if not actual.le(lease.reserved):
                self.violations.append(
                    LedgerViolation(
                        kind="over_reserved",
                        owner=lease.owner,
                        detail={
                            "reserved": lease.reserved.model_dump(),
                            "actual": actual.model_dump(),
                        },
                    )
                )
            self._committed = committed
            self._close(lease, "settled")
            self._settled[lease_id] = actual
            self._settlement_refs[lease_id] = key or lease_id
            if key is not None:
                self._settlement_keys[key] = lease_id
            if not self._committed.le(self.budget):
                self.violations.append(
                    LedgerViolation(
                        kind="over_budget",
                        owner=lease.owner,
                        detail={"committed": self._committed.model_dump()},
                    )
                )
            return actual

    def settlement_reference(self, lease_id: str) -> str:
        """First settlement reference; aliases on retry never change it."""
        with self._lock:
            ref = self._settlement_refs[lease_id]
            owner = self._reference_owners.get(ref)
            if owner is not None and owner != lease_id:
                raise IdempotencyConflict("外部计费 reference 已绑定不同租约")
            self._reference_owners[ref] = lease_id
            return ref

    def release(self, lease_id: str) -> None:
        with self._lock:
            lease = self._leases.get(lease_id)
            if lease is None:
                raise KeyError(f"未知租约: {lease_id}")
            if lease_id in self._active:
                self._close(lease, "released")

    # ------------------------------------------------------------ 回收
    def reconcile(self, now_ms: int | None = None) -> list[str]:
        """回收超时租约，幂等：重复调用不会重复计数。"""
        with self._lock:
            now = now_ms if now_ms is not None else self._clock()
            reclaimed = [lease.lease_id for lease in self._active.values() if lease.expires_ms <= now]
            for lease_id in reclaimed:
                self._close(self._leases[lease_id], "expired")
            return reclaimed


__all__ = [
    "BudgetExceeded",
    "BudgetVector",
    "IdempotencyConflict",
    "Lease",
    "Ledger",
    "LedgerSnapshot",
    "LedgerViolation",
]
