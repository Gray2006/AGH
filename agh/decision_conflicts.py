"""Diagnostic source-isolated reads. Silence is never evidence of consistency."""

from dataclasses import dataclass

from .decision import DecisionProblem, RelationVerifier, _verdict
from .decision_model import DecisionModel, ProposedRelation


@dataclass(frozen=True)
class ConflictScan:
    verified: tuple[ProposedRelation, ...]
    rejected: tuple[ProposedRelation, ...]
    unresolved: tuple[ProposedRelation, ...]
    conflicts: tuple[str, ...]
    unread: tuple[str, ...]
    calls: int
    tokens: int | None
    stop_reason: str | None


def scan_source_conflicts(
    problem: DecisionProblem, model: DecisionModel, verifier: RelationVerifier, *,
    max_tokens: int, max_calls: int, seed: int = 17,
) -> ConflictScan:
    """Read each source separately and validate proposed references against the host.

    This optional diagnostic cannot authorize a choice. Even with no unread
    sources, omitted relations remain possible. Use independent coverage for
    decisions. The caller must allocate this scan out of its remaining budget.
    """
    if model.mode != "slots" or not callable(verifier) or type(seed) is not int:
        raise ValueError("expected a slots model, verifier and integer seed")
    if any(type(x) is not int or x < 0 for x in (max_calls, max_tokens)):
        raise ValueError("invalid scan budget")
    options, criteria = dict(problem.options), dict(problem.criteria)
    sources = dict(problem.sources)
    if "none" in sources or 2 * len(options) * len(criteria) > model.max_claims:
        raise ValueError("problem incompatible with slot schema")
    verified, rejected, unresolved = [], [], []
    stances: dict[str, set[str]] = {}
    calls = read = 0
    spent: int | None = 0
    reason = None
    for ref, text in problem.sources:
        if calls >= max_calls or spent is None or spent >= max_tokens:
            reason = "budget_exhausted"
            break
        response = model.assess(
            problem.question, options, criteria, {ref: text},
            "Check this source in isolation for explicit evidence on either side of each proposition.",
            budget=max_tokens - spent, seed=seed + calls,
        )
        calls += int(response.dispatched)
        used = response.tokens
        spent = None if used is None else spent + used
        if response.error or spent is None or spent > max_tokens:
            reason = response.error or "usage_invalid"
            break
        read += 1
        for claim in response.relations:
            value = _verdict(problem, verifier, claim.option, claim.criterion, claim.stance, ref, text)
            if value is True:
                verified.append(claim)
                key = f"{claim.option}:{claim.criterion}"
                stances.setdefault(key, set()).add(claim.stance)
            elif value is False:
                rejected.append(claim)
            else:
                unresolved.append(claim)
    return ConflictScan(
        tuple(verified), tuple(rejected), tuple(unresolved),
        tuple(sorted(k for k, values in stances.items() if len(values) == 2)),
        tuple(sources)[read:], calls, spent, reason,
    )
