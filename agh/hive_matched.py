"""Cost-accounted, paired evaluation of single, repeated, fixed and adaptive reads.

Union/vote/merge share the same fixed read trace; aggregation never sees gold
labels. Shared maximum budgets are not assumed to be equal observed cost.
"""

from __future__ import annotations

import hashlib
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol

from .hive import FRAMES, Frame, GestaltReading, merge_readings
from .hive_adaptive import AdaptiveHiveConfig, run_adaptive_hive
from .hive_experiment import HiveCase, score_reading
from .hive_llm import LlmHiveWorker


@dataclass(frozen=True)
class ModelReply:
    text: str
    prompt_tokens: int | None
    completion_tokens: int | None
    complete: bool = True


class CountedModel(Protocol):
    """Exactly one dispatch, with no hidden retries; count the full model prompt."""

    def count_prompt(self, prompt: str) -> int: ...

    def complete(self, prompt: str, *, max_output_tokens: int, seed: int) -> ModelReply:
        raise NotImplementedError(f"backend must implement output cap {max_output_tokens}")


@dataclass(frozen=True)
class MatchedCase:
    case: HiveCase
    family: str
    incomplete: bool = False


@dataclass
class _Meter:
    model: CountedModel
    token_ceiling: int
    output_ceiling: int
    seed: int
    records: list[dict[str, Any]] = field(default_factory=list)
    name: str = "evaluation"

    def fork(self) -> _Meter:
        # Prior records belong to both hypothetical arms; the dispatch happened once.
        return _Meter(self.model, self.token_ceiling, self.output_ceiling, self.seed, list(self.records), self.name)

    @property
    def known_tokens(self) -> int:
        return sum(r["total_tokens"] or 0 for r in self.records)

    @property
    def unknown_dispatches(self) -> int:
        return sum(r["dispatched"] and r["total_tokens"] is None for r in self.records)

    @property
    def dispatched(self) -> int:
        return sum(r["dispatched"] for r in self.records)

    @property
    def over_ceiling(self) -> bool:
        return self.known_tokens > self.token_ceiling

    def read(self, material: str, frame: Frame) -> GestaltReading:
        row: dict[str, Any] = {
            "frame": frame.name,
            "seed": self.seed + len(self.records),
            "dispatched": False,
            "prompt_tokens": None,
            "completion_tokens": None,
            "total_tokens": None,
            "raw": None,
            "reading": None,
            "error": None,
        }
        self.records.append(row)

        def complete(prompt: str) -> str:
            if self.unknown_dispatches or self.over_ceiling:
                raise RuntimeError("previous dispatch usage unknown or exceeded cap")
            prompt_n = self.model.count_prompt(prompt)
            if type(prompt_n) is not int or prompt_n < 1:
                raise RuntimeError("invalid prompt-token count")
            row["prompt_sha256"] = hashlib.sha256(prompt.encode("utf-8")).hexdigest()
            row["preflight_prompt_tokens"] = prompt_n
            remaining = self.token_ceiling - self.known_tokens - prompt_n
            if remaining < 1:
                raise RuntimeError("token ceiling prevents another dispatch")
            limit = min(self.output_ceiling, remaining)
            row["reserved_prompt_tokens"] = prompt_n
            row["reserved_output_tokens"] = limit
            row["dispatched"] = True
            reply = self.model.complete(prompt, max_output_tokens=limit, seed=row["seed"])
            row["raw"] = reply.text
            row["provider_complete"] = reply.complete
            row["prompt_tokens"] = reply.prompt_tokens
            row["completion_tokens"] = reply.completion_tokens
            counts = (reply.prompt_tokens, reply.completion_tokens)
            if any(type(n) is not int or n < 0 for n in counts):
                raise RuntimeError("model did not report complete usage")
            row["total_tokens"] = sum(counts)
            if reply.prompt_tokens != prompt_n or reply.completion_tokens > limit:
                # A broken tokenizer/provider contract invalidates the budget, even
                # when this particular completion happens to fit the shared ceiling.
                row["accounting_mismatch"] = True
                raise RuntimeError("model violated preflight token accounting")
            if not reply.complete:
                raise RuntimeError("model output unfinished or truncated")
            return reply.text

        try:
            if any(r.get("accounting_mismatch") for r in self.records[:-1]):
                raise RuntimeError("previous dispatch violated accounting")
            reading = LlmHiveWorker(self.name, complete).read(material, frame)
        except Exception as exc:
            row["error"] = f"{type(exc).__name__}: {exc}"[:500]
            raise
        row["reading"] = reading.as_dict()
        return reading


def _try_read(meter: _Meter, material: str, frame: Frame) -> GestaltReading | None:
    try:
        return meter.read(material, frame)
    except Exception:
        return None


def _union(readings: Sequence[GestaltReading], field: str) -> tuple[str, ...]:
    return tuple(dict.fromkeys(item for reading in readings for item in getattr(reading, field)))


def _majority(readings: Sequence[GestaltReading], field: str, planned: int) -> tuple[str, ...]:
    # Failed views cannot reduce the denominator and masquerade as consensus.
    votes = Counter(item for reading in readings for item in set(getattr(reading, field)))
    return tuple(sorted(item for item, count in votes.items() if count * 2 > planned))


def _row(
    case: MatchedCase,
    name: str,
    meter: _Meter,
    figure: Sequence[str],
    gaps: Sequence[str],
    *,
    success: int,
    planned: int,
    policy: dict[str, Any] | None = None,
) -> dict[str, Any]:
    score = score_reading(figure, gaps, case.case)
    missing = set(case.case.open_gaps) - set(gaps)
    return {
        "case_id": case.case.case_id,
        "family": case.family,
        "incomplete": case.incomplete,
        "arm": name,
        "figure": list(figure),
        "gaps": list(gaps),
        "shape_f1": score.score,
        "exact_items": bool(success) and set(figure) == set(case.case.key_items),
        "required_gap_recall": 1 - len(missing) / len(case.case.open_gaps) if case.case.open_gaps else None,
        "missed_required_gap": bool(missing) if case.incomplete else None,
        "planned_reads": planned,
        "attempted_reads": len(meter.records),
        "dispatched": meter.dispatched,
        "successful_reads": success,
        "known_tokens": meter.known_tokens,
        "unknown_dispatches": meter.unknown_dispatches,
        "accounting_valid": not (
            meter.over_ceiling or meter.unknown_dispatches or any(r.get("accounting_mismatch") for r in meter.records)
        ),
        "trace": meter.records,
        "adaptive": policy,
    }


def run_matched_case(
    case: MatchedCase,
    model: CountedModel,
    *,
    token_ceiling: int = 2400,
    output_ceiling: int = 192,
    views: Sequence[Frame] = (FRAMES[4], FRAMES[2], FRAMES[3]),
    max_reads: int = 3,
    seed: int = 17,
) -> dict[str, Any]:
    """Score the same input, fixed read ceiling and local preflight-token budget.

    The first static sample is shared. Fixed union and fixed merge reuse all
    identical readings, including failures. Adaptive routing runs independently,
    with the same initial view, seed, and ceiling. Labels only reach the scorer.
    """
    if (
        type(max_reads) is not int
        or max_reads < 1
        or max_reads > len(views)
        or type(token_ceiling) is not int
        or token_ceiling < 1
        or type(output_ceiling) is not int
        or output_ceiling < 1
        or len({v.mode for v in views[:max_reads]}) != max_reads
    ):
        raise ValueError("invalid budget or insufficient distinct views")
    frames = tuple(views[:max_reads])
    material = case.case.material
    single = _Meter(model, token_ceiling, output_ceiling, seed)
    initial = _try_read(single, material, frames[0])
    initial_readings = [initial] if initial else []
    repeated = single.fork()
    fixed = single.fork()
    repeated_reads = list(initial_readings)
    fixed_reads = list(initial_readings)
    for frame in frames[1:]:
        sample = _try_read(repeated, material, frames[0])
        if sample:
            repeated_reads.append(sample)
        sample = _try_read(fixed, material, frame)
        if sample:
            fixed_reads.append(sample)

    merged = merge_readings(fixed_reads) if fixed_reads else None
    adaptive = _Meter(model, token_ceiling, output_ceiling, seed)
    adaptive_report = run_adaptive_hive(
        material,
        adaptive,
        frames=frames,
        adaptive=AdaptiveHiveConfig(max_reads=max_reads, max_rounds=max_reads),
    )
    rows = [
        _row(
            case,
            "single",
            single,
            _union(initial_readings, "figure"),
            _union(initial_readings, "gaps"),
            success=len(initial_readings),
            planned=1,
        ),
        _row(
            case,
            "same_view_vote",
            repeated,
            _majority(repeated_reads, "figure", max_reads),
            _majority(repeated_reads, "gaps", max_reads),
            success=len(repeated_reads),
            planned=max_reads,
        ),
        _row(
            case,
            "fixed_union",
            fixed,
            _union(fixed_reads, "figure"),
            _union(fixed_reads, "gaps"),
            success=len(fixed_reads),
            planned=max_reads,
        ),
        _row(
            case,
            "fixed_hive",
            fixed,
            merged.foreground if merged else (),
            merged.open_gaps if merged else (),
            success=len(fixed_reads),
            planned=max_reads,
        ),
        _row(
            case,
            "adaptive",
            adaptive,
            adaptive_report.final.foreground,
            adaptive_report.final.open_gaps,
            success=adaptive_report.successful_reads,
            planned=max_reads,
            policy=adaptive_report.as_dict(),
        ),
    ]
    return {
        "rows": rows,
        "physical_dispatches": repeated.dispatched + fixed.dispatched - single.dispatched + adaptive.dispatched,
        "physical_known_tokens": repeated.known_tokens
        + fixed.known_tokens
        - single.known_tokens
        + adaptive.known_tokens,
        "physical_unknown_dispatches": (
            repeated.unknown_dispatches
            + fixed.unknown_dispatches
            - single.unknown_dispatches
            + adaptive.unknown_dispatches
        ),
    }


def summarize_matched(results: Sequence[dict[str, Any]]) -> dict[str, Any]:
    """Preserve failures, observed costs and paired wins/ties/losses; no invented exact matching."""
    if not results:
        raise ValueError("empty evaluation")
    rows = [r for result in results for r in result["rows"]]
    groups = {arm: [r for r in rows if r["arm"] == arm] for arm in dict.fromkeys(r["arm"] for r in rows)}
    summaries = {}
    for arm, subset in groups.items():
        n = len(subset)
        gap_cases = [r for r in subset if r["incomplete"]]
        summaries[arm] = {
            "cases": n,
            "mean_f1": sum(r["shape_f1"] for r in subset) / n,
            "exact_items": sum(r["exact_items"] for r in subset),
            "mean_known_tokens": sum(r["known_tokens"] for r in subset) / n,
            "dispatches": sum(r["dispatched"] for r in subset),
            "unknown_dispatches": sum(r["unknown_dispatches"] for r in subset),
            "accounting_valid_cases": sum(r["accounting_valid"] for r in subset),
            "cases_with_success": sum(r["successful_reads"] > 0 for r in subset),
            "missed_required_gap": sum(r["missed_required_gap"] is True for r in gap_cases),
            "incomplete_cases": len(gap_cases),
            "escalated_cases": sum(r["attempted_reads"] > 1 for r in subset),
        }
    pairs = {}
    for left, right in (
        ("fixed_hive", "fixed_union"),
        ("adaptive", "single"),
        ("adaptive", "same_view_vote"),
        ("adaptive", "fixed_hive"),
    ):
        a, b = groups[left], groups[right]
        if [r["case_id"] for r in a] != [r["case_id"] for r in b]:
            raise ValueError("unpaired evaluation")
        deltas = [x["shape_f1"] - y["shape_f1"] for x, y in zip(a, b, strict=True)]
        pairs[f"{left}_vs_{right}"] = {
            "mean_delta": sum(deltas) / len(deltas),
            "wins": sum(d > 1e-9 for d in deltas),
            "ties": sum(abs(d) <= 1e-9 for d in deltas),
            "losses": sum(d < -1e-9 for d in deltas),
            "mean_observed_token_delta": summaries[left]["mean_known_tokens"] - summaries[right]["mean_known_tokens"]
            if all(r["accounting_valid"] for r in a + b)
            else None,
        }
    return {
        "cases": len(results),
        "arms": summaries,
        "paired": pairs,
        "physical_dispatches": sum(r["physical_dispatches"] for r in results),
        "physical_known_tokens": sum(r["physical_known_tokens"] for r in results),
        "physical_unknown_dispatches": sum(r["physical_unknown_dispatches"] for r in results),
        "scope": "shared token ceiling, observed cost frontier; not exact equal consumption",
    }


class _ReplayBackend:
    """Replay successful transport responses (including rejected/truncated model text)."""

    def __init__(self, records: Sequence[dict[str, Any]]) -> None:
        self.records = list(records)
        self.index = 0

    def count_prompt(self, prompt: str) -> int:
        row = self.records[self.index]
        if "prompt_sha256" in row and row["prompt_sha256"] != hashlib.sha256(prompt.encode()).hexdigest():
            raise ValueError("prompt hash mismatch")
        return row["reserved_prompt_tokens"]

    def complete(self, prompt: str, *, max_output_tokens: int, seed: int) -> ModelReply:
        row = self.records[self.index]
        if row["seed"] != seed or row["reserved_output_tokens"] != max_output_tokens:
            raise ValueError("recorded seed or output cap mismatch")
        self.index += 1
        finished = row.get("provider_complete", row["error"] != "RuntimeError: model output unfinished or truncated")
        return ModelReply(row["raw"], row["prompt_tokens"], row["completion_tokens"], finished)


def verify_matched_case(
    case: MatchedCase,
    recorded: dict[str, Any],
    *,
    token_ceiling: int = 2400,
    output_ceiling: int = 192,
    views: Sequence[Frame] = (FRAMES[4], FRAMES[2], FRAMES[3]),
    max_reads: int = 3,
    seed: int = 17,
) -> bool:
    """Reparse raw outputs and recompute routing, aggregation, scoring and metering offline.

    A trace with unknown/failed transport cannot be replayed as a successful
    provider answer, so this verifier returns False rather than inventing one.
    It checks result reproducibility, not independent attestation of the
    recorded server's token counts.
    """
    try:
        by_arm = {row["arm"]: row["trace"] for row in recorded["rows"]}
        first, repeat, fixed, adaptive = (
            by_arm[name] for name in ("single", "same_view_vote", "fixed_union", "adaptive")
        )
        if (
            len(first) != 1
            or repeat[:1] != first
            or fixed[:1] != first
            or by_arm["fixed_hive"] != fixed
            or len(repeat) != max_reads
            or len(fixed) != max_reads
        ):
            return False
        physical = first + [row for pair in zip(repeat[1:], fixed[1:], strict=True) for row in pair] + adaptive
        if any(
            not r["dispatched"]
            or r["total_tokens"] is None
            or r.get("accounting_mismatch")
            or not isinstance(r["raw"], str)
            for r in physical
        ):
            return False
        backend = _ReplayBackend(physical)
        candidate = run_matched_case(
            case,
            backend,
            token_ceiling=token_ceiling,
            output_ceiling=output_ceiling,
            views=views,
            max_reads=max_reads,
            seed=seed,
        )
        if backend.index != len(physical):
            return False
        # The initial 5.16 pilot predates explicit prompt hashes/provider stop
        # markers. Validate every field it actually recorded, and verify these
        # additional fields too whenever the original trace contains them.
        for old, new in zip(recorded["rows"], candidate["rows"], strict=True):
            for old_read, new_read in zip(old["trace"], new["trace"], strict=True):
                for optional in ("prompt_sha256", "preflight_prompt_tokens", "provider_complete"):
                    if optional not in old_read:
                        new_read.pop(optional, None)
        return recorded == candidate
    except (ValueError, TypeError, KeyError, IndexError, AttributeError):
        return False
