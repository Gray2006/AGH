"""Explicit opt-in local backend routing research (not loaded by AGH by default).

A pure deterministic evaluator is eligible only for an explicitly prewarmed
large immutable task. Small/cold/unavailable work returns None so the original
entry computes exactly its normal Python stage. No model or database routing.
"""

from __future__ import annotations

import hashlib
import os
from collections import Counter
from pathlib import Path
from threading import RLock
from typing import Literal

from ._experimental_decision_wire import ProjectionUnavailable
from ._experimental_decision_worker import PreparedWorker, TransportUnavailable, reference_projection
from .decision_single import ClaimRequirement, DecisionOption, SingleDecisionTask

Mode = Literal["python", "auto", "shadow"]
MIN_OPTIONS = 2048
MAX_OPTIONS = 4096
MIN_RULES = 24_576
MAX_RULES = 65_536
MAX_ACCEPTED = 1024
_MAX_BINARY_BYTES = 64 * 1024 * 1024

# Frozen thresholds based on Phase 2's measured warm/cold shapes. Wider
# bounds are research eligibility, not proof of a speedup or production SLA.
# No history-based/LLM-generated threshold learning is allowed.


def _pinned_sha(path: Path) -> str:
    if not path.is_file() or path.stat().st_size > _MAX_BINARY_BYTES:
        raise ValueError("unavailable or oversized local binary")
    sha = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(65536), b""):
            sha.update(block)
    return sha.hexdigest()


def _shape_safe(task: SingleDecisionTask) -> bool:
    if (
        type(task) is not SingleDecisionTask
        or type(task.options) is not tuple
        or type(task.required_claim_keys) is not tuple
        or not MIN_OPTIONS <= len(task.options) <= MAX_OPTIONS
        or len(task.required_claim_keys) > MAX_RULES
        or any(type(k) is not str for k in task.required_claim_keys)
    ):
        return False
    rules = 0
    for option in task.options:
        if (
            type(option) is not DecisionOption
            or type(option.option_id) is not str
            or type(option.requirements) is not tuple
        ):
            return False
        rules += len(option.requirements)
        if rules > MAX_RULES:
            return False
        if any(
            type(rule) is not ClaimRequirement or type(rule.claim_key) is not str or type(rule.text) is not str
            for rule in option.requirements
        ):
            return False
    return rules >= MIN_RULES


class DecisionBackendRouter:
    """One explicitly pinned worker, one warmed task, observable bounded routing.

    `auto` returns a native projection for an eligible warmed task; audit=True
    (the default) independently recomputes the complete Python projection and
    suppresses mismatches. Audit=False is controlled benchmark-only research.
    `shadow` always audits and returns None. `python` never touches a worker.
    Expected faults open a permanent circuit for this instance. Recovery needs
    a new explicit router, not automatic retries or threshold changes.
    """

    def __init__(
        self,
        *,
        mode: Mode = "python",
        binary: Path | None = None,
        expected_sha256: str | None = None,
        audit: bool = True,
        timeout: float = 2.0,
    ) -> None:
        if type(mode) is not str or mode not in {"python", "auto", "shadow"}:
            raise ValueError("invalid experimental backend mode")
        if type(audit) is not bool:
            raise ValueError("audit must be bool")
        if type(timeout) not in (int, float) or not 0.01 <= timeout <= 30:
            raise ValueError("timeout outside experimental envelope")
        if expected_sha256 is not None and (
            type(expected_sha256) is not str
            or len(expected_sha256) != 64
            or any(c not in "0123456789abcdef" for c in expected_sha256)
        ):
            raise ValueError("expected binary SHA must be lowercase SHA256")
        self._mode = mode
        self._binary = Path(binary) if binary is not None else None
        self._expected = expected_sha256
        self._audit = audit or mode == "shadow"
        self._timeout = float(timeout)
        self._lock = RLock()
        self._counts: Counter[str] = Counter()
        self._last_backend = "none"
        self._last_reason = "not_started"
        self._worker: PreparedWorker | None = None
        self._task: SingleDecisionTask | None = None
        self._option_tuple = None
        self._required_tuple = None
        self._open = False
        self._closed = False

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    @property
    def mode(self) -> Mode:
        return self._mode

    def _record(self, backend: str, reason: str) -> None:
        self._counts[reason] += 1  # fixed internal reason codes only
        self._last_backend, self._last_reason = backend, reason

    def status(self) -> dict:
        with self._lock:
            return {
                "mode": self._mode,
                "audit": self._audit,
                "last_backend": self._last_backend,
                "last_reason": self._last_reason,
                "counts": dict(self._counts),
                "prepared": self._task is not None,
                "circuit_open": self._open,
                "closed": self._closed,
            }

    def _drop(self) -> None:
        worker, self._worker = self._worker, None
        self._task = self._option_tuple = self._required_tuple = None
        if worker is not None:
            try:
                worker.__exit__(None, None, None)
            except Exception:
                # Process disposal cannot trigger a replay or native result.
                self._counts["worker_close_error"] += 1

    def close(self) -> None:
        with self._lock:
            self._closed = True
            self._drop()

    def _disable(self, reason: str) -> None:
        self._open = True
        self._drop()
        self._record("python", reason)

    def _is_warm(self, task: SingleDecisionTask) -> bool:
        # Exact frozen host objects only. Replacing top-level tuples is
        # detected even if the trusted host bypasses dataclass freezing.
        # Arbitrary mutation of nested private fields is unsupported.
        return (
            self._task is task
            and self._option_tuple is task.options
            and self._required_tuple is task.required_claim_keys
        )

    def prewarm(self, task: SingleDecisionTask) -> bool:
        """Explicit optional cold expense; never initiated by __call__."""
        with self._lock:
            if self._mode == "python":
                self._record("python", "prewarm_python_mode")
                return False
            if self._closed or self._open:
                self._record("python", "prewarm_circuit_or_closed")
                return False
            if not _shape_safe(task):
                self._record("python", "prewarm_shape_ineligible")
                return False
            if self._binary is None or self._expected is None or os.name not in {"posix", "nt"}:
                self._record("python", "prewarm_backend_unavailable")
                return False
            if self._is_warm(task):
                self._record("rust", "prewarm_reused")
                return True
            try:
                if self._worker is None:
                    binary = self._binary.resolve(strict=True)
                    if _pinned_sha(binary) != self._expected:
                        self._disable("binary_identity_mismatch")
                        return False
                    self._worker = PreparedWorker(binary, timeout=self._timeout)
                    if self._worker.binary_sha256 != self._expected:
                        self._disable("binary_identity_mismatch")
                        return False
                # Worker _prepare compares identity; refuse an explicit
                # same-object request with changed tuples rather than reuse.
                if self._task is task and not self._is_warm(task):
                    self._disable("prepared_identity_changed")
                    return False
                self._task = self._option_tuple = self._required_tuple = None
                self._worker.prepare_explicit(task)
                self._task = task
                self._option_tuple = task.options
                self._required_tuple = task.required_claim_keys
                self._record("rust", "prewarm_completed")
                return True
            except Exception:
                self._disable("prewarm_failed")
                return False

    def __call__(self, task, accepted):
        """Return projection or None (original Python stage, no extra work)."""
        with self._lock:
            if self._mode == "python":
                self._record("python", "mode_python")
                return None
            if self._closed or self._open:
                self._record("python", "circuit_or_closed")
                return None
            if (
                type(task) is not SingleDecisionTask
                or type(task.options) is not tuple
                or not MIN_OPTIONS <= len(task.options) <= MAX_OPTIONS
            ):
                self._record("python", "shape_ineligible")
                return None
            if self._binary is None or self._expected is None or os.name not in {"posix", "nt"}:
                self._record("python", "backend_unavailable")
                return None
            # No expensive rule walk, serialization, process startup, or
            # prepare on this path, even if a cold task would be large enough.
            if not self._is_warm(task) or self._worker is None:
                if self._task is task:
                    self._disable("prepared_identity_changed")
                else:
                    self._record("python", "cold_task")
                return None
            if type(accepted) is not dict or len(accepted) > MAX_ACCEPTED:
                self._record("python", "accepted_envelope_ineligible")
                return None
            try:
                result, _ = self._worker.evaluate_warm(task, accepted)
                if self._audit and result != reference_projection(task, accepted):
                    self._disable("native_reference_mismatch")
                    return None
                if self._mode == "shadow":
                    self._record("python", "shadow_native_match")
                    return None
                self._record("rust", "native_warm")
                return result
            except TransportUnavailable:
                self._disable("transport_failure")
                return None
            except ProjectionUnavailable:
                # Domain/encoding incompatibility is not a fatal worker
                # failure; original Python handles the unsupported input.
                self._record("python", "projection_rejected")
                return None
            except Exception:
                self._disable("backend_failure")
                return None


class MemoryBackendRouter:
    """Optional Phase 3 cache admission; no new serializer, SQL or replay.

    Conservative admitted shape is precisely the measured repeated-value
    1024-row case, not an extrapolated threshold. An attempted transaction
    is never retried: verifier callbacks may have external side effects.
    """

    def __init__(self, *, mode: Literal["python", "auto"] = "python"):
        if type(mode) is not str or mode not in {"python", "auto"}:
            raise ValueError("invalid experimental memory backend mode")
        self._mode = mode
        self._lock = RLock()
        self._counts: Counter[str] = Counter()
        self._last_reason = "not_started"

    def _record(self, reason):
        with self._lock:
            self._last_reason = reason
            self._counts[reason] += 1

    def status(self):
        with self._lock:
            return {"mode": self._mode, "last_reason": self._last_reason, "counts": dict(self._counts)}

    @staticmethod
    def _admit(memory, candidates, reviewer_id):
        from .decision_memory import DecisionMemory, _BatchIdentityCache

        if (
            type(memory) is not DecisionMemory
            or type(candidates) is not tuple
            or len(candidates) != 1024
            or type(reviewer_id) is not str
        ):
            return False
        values = set()
        for candidate in candidates:
            if not _BatchIdentityCache.supports(candidate) or len(candidate.value) > 512:
                return False
            values.add(candidate.value)
            if len(values) > 8:
                return False
        return True

    def review(self, memory, candidates, *, reviewer_id, verifier):
        admitted = self._mode == "auto" and self._admit(memory, candidates, reviewer_id)
        self._record("canonical_cache" if admitted else "mode_python" if self._mode == "python" else "python_shape")
        try:
            if admitted:
                return memory.review_verified_batch(
                    candidates, reviewer_id=reviewer_id, verifier=verifier, experimental_cached_identity=True
                )
            return memory.review_verified_batch(candidates, reviewer_id=reviewer_id, verifier=verifier)
        except Exception:
            self._record("failed_no_retry")
            raise
