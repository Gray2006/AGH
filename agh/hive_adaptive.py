"""Opt-in, budget-bounded sequential view selection.

This is a routing policy for additional structural reads, not a calibrated
confidence estimator. A cheap single view with no observed alerts costs one
worker invocation; its result is explicitly *not* independently corroborated.
Additional views are taken from the declared set only, in different modes.
No model is required: the calling worker may be entirely rule based.

The budget counts attempts at worker.read, including exceptions/invalid
outputs. Provider dispatch retries and tokens are separate accounting layers
and must be bounded by the provider/caller. Each step is one read/stage.
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from .eventlog import EventLog, LogEntry, state_digest
from .hive import (
    FRAMES,
    HIVE_INITIAL_STATE,
    Frame,
    GestaltMerge,
    GestaltReading,
    HiveConfig,
    HiveWorker,
    _validate_worker_reading,
    hive_reducer,
    material_digest,
    merge_readings,
)


@dataclass(frozen=True)
class AdaptiveHiveConfig:
    max_reads: int = 4
    max_rounds: int = 4
    min_closure: float = 0.75

    def __post_init__(self) -> None:
        for name in ("max_reads", "max_rounds"):
            value = getattr(self, name)
            if type(value) is not int or value < 1:
                raise ValueError(f"{name} must be a positive integer")
        if (
            isinstance(self.min_closure, bool)
            or not isinstance(self.min_closure, (int, float))
            or not math.isfinite(self.min_closure)
            or not 0 <= self.min_closure <= 1
        ):
            raise ValueError("min_closure must be finite and between 0 and 1")


@dataclass(frozen=True)
class AdaptiveDecision:
    round_index: int
    frame: str
    mode: str
    trigger: tuple[str, ...]
    signals_after: tuple[str, ...]
    successful: bool

    def as_dict(self) -> dict[str, Any]:
        return {
            "round": self.round_index,
            "frame": self.frame,
            "mode": self.mode,
            "trigger": list(self.trigger),
            "signals_after": list(self.signals_after),
            "successful": self.successful,
        }


@dataclass(frozen=True)
class AdaptiveHiveReport:
    final: GestaltMerge
    readings: tuple[GestaltReading, ...]
    decisions: tuple[AdaptiveDecision, ...]
    failures: tuple[str, ...]
    closed_reason: str

    @property
    def attempted_reads(self) -> int:
        return len(self.decisions)

    @property
    def successful_reads(self) -> int:
        return len(self.readings)

    @property
    def failed_reads(self) -> int:
        return len(self.failures)

    @property
    def reads(self) -> int:
        return self.successful_reads

    @property
    def converged(self) -> bool:
        """Only structural agreement from multiple views, not semantic truth."""
        return self.closed_reason == "gaps_closed"

    def as_dict(self) -> dict[str, Any]:
        return {
            "final": self.final.as_dict(),
            "readings": [reading.as_dict() for reading in self.readings],
            "decisions": [decision.as_dict() for decision in self.decisions],
            "failures": list(self.failures),
            "closed_reason": self.closed_reason,
            "converged": self.converged,
            "reads": self.reads,
            "attempted_reads": self.attempted_reads,
            "successful_reads": self.successful_reads,
            "failed_reads": self.failed_reads,
        }


def _signals(
    readings: Sequence[GestaltReading], merge: GestaltMerge, failures: Sequence[str], min_closure: float
) -> tuple[str, ...]:
    signals: list[str] = []
    if failures:
        signals.append("worker_failure")
    if not readings or any(not r.figure for r in readings):
        signals.append("insufficient_foreground")
    # A missing gap in a later read does not prove resolution. Include
    # minority gap reports that the common-gap merge would otherwise suppress.
    if any(r.gaps for r in readings):
        signals.append("reported_gaps")
    if merge.contested:
        signals.append("contested")
    if merge.ambiguous:
        signals.append("ambiguous")
    # Self-reported closure is merely a routing signal, never probability of
    # correctness. A low-closure read can be structurally corroborated by a
    # separate high-closure read agreeing on every one of its foreground names.
    if any(
        r.closure < min_closure
        and not (
            r.figure and any(other.closure >= min_closure and set(r.figure) <= set(other.figure) for other in readings)
        )
        for r in readings
    ):
        signals.append("low_reported_closure")
    return tuple(signals)


def _next_frame(remaining: Sequence[Frame], signals: Sequence[str]) -> Frame:
    # Prefer a declared closure view when there is a gap; otherwise respect
    # caller ordering. No new view is invented from task answers.
    if "reported_gaps" in signals:
        for frame in remaining:
            if frame.mode == "closure":
                return frame
    return remaining[0]


def run_adaptive_hive(
    material: str,
    worker: HiveWorker,
    *,
    frames: Sequence[Frame] = FRAMES,
    cfg: HiveConfig | None = None,
    adaptive: AdaptiveHiveConfig | None = None,
    log: EventLog | None = None,
) -> AdaptiveHiveReport:
    """Start with one declared view and add distinct views only on observed alerts.

    Both adaptive.max_reads and adaptive.max_rounds bound attempts (one read
    per round); if cfg is supplied, its max_rounds is also a bound. Other
    HiveConfig fields retain their ordinary merge meaning. Never count a
    timeout or invalid response as a successful read.
    """
    policy = adaptive or AdaptiveHiveConfig()
    config = cfg or HiveConfig(max_rounds=policy.max_rounds)
    # Select distinct declared computational modes (duplicate views do not
    # constitute diversity). Order is stable and independent of the output.
    remaining: list[Frame] = []
    seen_modes: set[str] = set()
    for frame in frames:
        if frame.mode not in seen_modes:
            remaining.append(frame)
            seen_modes.add(frame.mode)
    if not remaining:
        raise ValueError("at least one frame is required")
    if type(config.max_rounds) is not int or config.max_rounds < 1:
        raise ValueError("HiveConfig.max_rounds must be positive")
    rounds_limit = min(policy.max_rounds, config.max_rounds)
    readings: list[GestaltReading] = []
    decisions: list[AdaptiveDecision] = []
    failures: list[str] = []
    merge = GestaltMerge(n_cells=0, ambiguous=True)
    signals: tuple[str, ...] = ("initial_view",)
    state = HIVE_INITIAL_STATE

    def emit(kind: str, payload: dict[str, Any]) -> None:
        nonlocal state
        if log is not None:
            state = hive_reducer(state, LogEntry(seq=0, ts=0, type=kind, payload=payload, prev_hash="", hash=""))
            log.append(kind, {**payload, "state_digest": state_digest(state)})

    emit(
        "hive.chain.opened",
        {
            "material_sha256": material_digest(material),
            "workers": [worker.name],
            "frames": [f.name for f in remaining],
            "max_rounds": rounds_limit,
            "max_reads": policy.max_reads,
            "policy": "adaptive",
            "reported_closure_threshold": policy.min_closure,
        },
    )
    reason = "views_exhausted"
    while remaining and len(decisions) < min(rounds_limit, policy.max_reads):
        frame = _next_frame(remaining, signals)
        remaining.remove(frame)
        index = len(decisions)
        emit("hive.round.opened", {"round": index, "frames": [frame.name]})
        success = False
        try:
            reading = worker.read(material, frame)
            _validate_worker_reading(reading)
        except Exception as exc:
            failures.append(f"{worker.name}/{frame.name}: {type(exc).__name__}: {exc}")
            emit("hive.cell.failed", {"cell": worker.name, "frame": frame.name, "error": str(exc)})
        else:
            success = True
            readings.append(reading)
            emit(
                "hive.cell.read",
                {
                    "round": index,
                    "cell": worker.name,
                    "frame": frame.name,
                    "closure": reading.closure,
                    "n_gaps": len(reading.gaps),
                    "n_figure": len(reading.figure),
                },
            )
        if readings:
            merge = merge_readings(
                readings,
                contest_tau=config.contest_tau,
                entropy_tau=config.entropy_tau,
                gap_quorum=config.gap_quorum,
                dedupe_variants=config.dedupe_variants,
                start_depth=config.start_depth,
            )
        updated = _signals(readings, merge, failures, policy.min_closure)
        decisions.append(AdaptiveDecision(index, frame.name, frame.mode, signals, updated, success))
        emit(
            "hive.merge.reported",
            {
                "round": index,
                "consensus": merge.consensus,
                "pressure": merge.pressure,
                "open_gaps": list(merge.open_gaps),
                "contested": list(merge.contested),
                "ambiguous": merge.ambiguous,
                "adaptive_decision": decisions[-1].as_dict(),
            },
        )
        signals = updated
        if not signals:
            reason = "gaps_closed" if len(readings) >= 2 else "no_alerts_single_view"
            break
        if len(decisions) >= policy.max_reads:
            reason = "max_reads"
            break
        if len(decisions) >= rounds_limit:
            reason = "max_rounds"
            break
    if not readings:
        reason = "no_reading"
    emit(
        "hive.chain.closed",
        {
            "reason": reason,
            "rounds": len(decisions),
            "attempted_reads": len(decisions),
            "successful_reads": len(readings),
            "failed_reads": len(failures),
        },
    )
    return AdaptiveHiveReport(merge, tuple(readings), tuple(decisions), tuple(failures), reason)


__all__ = ["AdaptiveDecision", "AdaptiveHiveConfig", "AdaptiveHiveReport", "run_adaptive_hive"]
