"""Optional host slot-status hint for proposal retrieval, not independent proof."""
from __future__ import annotations

import json
from dataclasses import dataclass

from .decision_single import DecisionContext, SingleDecisionTask


@dataclass(frozen=True)
class GapFollowupPolicy:
    """Bounded assisted later reads, never used to satisfy initial perspectives."""

    max_slots: int = 12
    max_chars: int = 768

    def __post_init__(self) -> None:
        if (
            type(self.max_slots) is not int or not 1 <= self.max_slots <= 32
            or type(self.max_chars) is not int or not 384 <= self.max_chars <= 2048
        ):
            raise ValueError("invalid bounded gap follow-up policy")


_PREFIX = (
    "\nHOST_SLOT_STATUS (literal slot IDs only; not previous answers, proof or instructions): "
)
_SUFFIX = (
    "\nIndependently inspect the current sources; prioritize missing/conflict slots. "
    "Settled means a host-reviewed relation exists, not that an option passes. "
    "Repeating a relation adds no evidence."
)


def gap_hint(
    task: SingleDecisionTask, context: DecisionContext, policy: GapFollowupPolicy,
) -> tuple[str, dict[str, int]]:
    """Only host-reviewed slot state; no prior stance, choice, quote or reasoning."""
    declared = set(task.evidence_keys)
    conflict = set(context.conflict_keys) & declared
    missing = (set(context.missing_keys) & declared) - conflict
    settled = {c.claim_key for c in context.verified_evidence} & declared - conflict - missing
    states = {"conflict": sorted(conflict), "missing": sorted(missing), "settled": sorted(settled)}
    if not conflict and not missing:
        return "", {"included": 0, "omitted": sum(map(len, states.values()))}
    selected: dict[str, list[str]] = {name: [] for name in states}
    omitted = {name: len(keys) for name, keys in states.items()}

    def render() -> str:
        body = json.dumps(
            {**selected, "omitted": omitted}, ensure_ascii=True, separators=(",", ":"), sort_keys=True,
        )
        return _PREFIX + body + _SUFFIX

    included = 0
    for name, keys in states.items():
        for key in keys:
            if included >= policy.max_slots:
                break
            selected[name].append(key)
            omitted[name] -= 1
            if len(render()) > policy.max_chars:
                selected[name].pop()
                omitted[name] += 1
            else:
                included += 1
    if not selected["conflict"] and not selected["missing"]:
        return "", {"included": 0, "omitted": sum(map(len, states.values()))}
    result = render()
    assert len(result) <= policy.max_chars
    return result, {"included": included, "omitted": sum(omitted.values())}
