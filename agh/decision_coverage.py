"""Optional bounded independent source coverage review.

Unlike agreement between model perspectives, this scans the declared source
set with a host-owned verifier. A False verdict must mean the specific
source does not entail the asserted relation; None means the verifier cannot
determine it. Missing means absent from this declared source set, not from
the world. This can be cheap for structured records, but semantic verifier
costs are host-owned and must be metered separately if a model is used.
"""

from __future__ import annotations

from dataclasses import dataclass
from itertools import islice, product

from .decision import DecisionProblem, RelationVerifier, _verdict


@dataclass(frozen=True)
class CoverageEvidence:
    option: str
    criterion: str
    stance: str
    source_ref: str


@dataclass(frozen=True)
class CoverageReview:
    decision: str | None
    complete: bool
    missing: tuple[str, ...]
    conflicts: tuple[str, ...]
    unresolved: tuple[str, ...]
    evidence: tuple[CoverageEvidence, ...]
    attempted_probes: int
    required_probes: int

    def confirms(self, option_id: str | None) -> bool:
        return self.complete and option_id is not None and option_id == self.decision


def audit_source_coverage(
    problem: DecisionProblem, verifier: RelationVerifier, *, max_probes: int = 256,
) -> CoverageReview:
    """Exhaustively check only declared source/option/criterion/stance tuples.

    Stop at a known probe budget. No model-supplied confidence or vote can
    count as a verified source. An incomplete scan never confirms a decision.
    """
    if type(max_probes) is not int or max_probes < 0 or not callable(verifier):
        raise ValueError("invalid coverage budget or verifier")
    keys = tuple(f"{option}:{criterion}" for option, _ in problem.options for criterion, _ in problem.criteria)
    values: dict[str, set[str]] = {key: set() for key in keys}
    unresolved: set[str] = set()
    accepted: list[CoverageEvidence] = []
    required = len(keys) * len(problem.sources) * 2
    attempted = min(required, max_probes)
    # Only enumerate funded probes. All arguments here come directly from
    # the validated problem; untrusted citations still go through _verdict.
    probes = product(problem.options, problem.criteria, problem.sources, ("support", "refute"))
    for ((option, _), (criterion, _), (ref, source), stance) in islice(probes, attempted):
        key = f"{option}:{criterion}"
        try:
            result = verifier(option, criterion, stance, ref, source)
        except Exception:
            result = None
        if result is True:
            values[key].add(stance)
            accepted.append(CoverageEvidence(option, criterion, stance, ref))
        elif result is not False:
            unresolved.add(key)
    # A partially scanned key can already have contradictory evidence,
    # but cannot be declared missing or used to authorize a decision.
    full_keys = attempted // (2 * len(problem.sources))
    unresolved.update(keys[full_keys:])
    missing = tuple(key for key in keys if key not in unresolved and not values[key])
    conflicts = tuple(key for key in keys if len(values[key]) == 2)
    complete = attempted == required and not unresolved
    candidates, eliminated = [], []
    for option, _ in problem.options:
        stances = [values[f"{option}:{c}"] for c, _ in problem.criteria]
        if all(v == {"support"} for v in stances):
            candidates.append(option)
        if any(v == {"refute"} for v in stances):
            eliminated.append(option)
    choice = (
        candidates[0]
        if complete and not conflicts and len(candidates) == 1 and len(eliminated) == len(problem.options) - 1
        else None
    )
    return CoverageReview(choice, complete, missing, conflicts, tuple(sorted(unresolved)),
                          tuple(accepted), attempted, required)


def remember_coverage(
    problem: DecisionProblem, review: CoverageReview, memory, verifier: RelationVerifier,
    *, scope: str, source_versions: dict[str, str], producer_id: str, reviewer_id: str,
    max_probes: int = 256,
):
    """Persist verified coverage as independently re-reviewed hash receipts.

    The host names a stable task scope and supplies current source versions.
    Do not treat an old receipt as current truth without matching source
    material and checking revocation. Independently rescan the entire current
    declared source set before writing any receipt. The host supplies the
    rescan limit; every stored positive relation is separately rechecked
    (at most one extra recheck per accepted probe). A stale/forged coverage
    object may otherwise hide a newly contradictory source. A failed,
    revoked or quarantined receipt cannot silently become accepted.
    """
    from .decision_memory import DecisionMemory, EvidenceInput, ReviewVerdict, content_digest

    if not isinstance(memory, DecisionMemory) or not review.complete or review.unresolved:
        raise ValueError("only complete, independently reviewed coverage can be persisted")
    if not isinstance(scope, str) or not scope.strip() or set(source_versions) != set(dict(problem.sources)):
        raise ValueError("stable scope and exact source versions required")
    if any(not isinstance(v, str) or not v.strip() for v in source_versions.values()):
        raise ValueError("invalid source version")
    current = audit_source_coverage(problem, verifier, max_probes=max_probes)
    if not current.complete or current != review:
        raise ValueError("coverage changed or could not be independently reproduced")
    sources = dict(problem.sources)
    candidates = []
    relations = {}
    for record in review.evidence:
        if record.source_ref not in sources:
            raise ValueError("coverage source is not present")
        source = sources[record.source_ref]
        candidate = EvidenceInput(
            claim_key=f"{scope}:{record.option}:{record.criterion}",
            value=record.stance, source_id=f"{scope}:{record.source_ref}",
            source_version=source_versions[record.source_ref],
            source_digest=content_digest(source), evidence_digest=content_digest(source),
            producer_id=producer_id,
        )

        candidates.append(candidate)
        relations[candidate.evidence_id] = record

    def recheck(c):
        record = relations[c.evidence_id]
        value = _verdict(problem, verifier, record.option, record.criterion, record.stance,
                         record.source_ref, sources[record.source_ref])
        return ReviewVerdict(
            "accept" if value is True else "reject" if value is False else "unresolved",
            "independent relation re-review", c.evidence_id,
        )

    # No subset of a coverage learning operation can become newly accepted
    # if a later positive recheck or SQLite write fails.
    return memory.review_verified_batch(tuple(candidates), reviewer_id=reviewer_id, verifier=recheck)
