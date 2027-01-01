"""Durable, hash-only evidence receipts and opt-in strategy promotion.

The host owns the trust boundary: its callbacks must independently validate
the source bytes, the claim/key, or the raw replay, and must not be agents
grading their own predictions. IDs identify roles; they do not authenticate
an actor. A digest identifies content, not its truth. Raw claims, source
references, reasons, examples and model outputs are never stored here.
Hashes are fingerprints, not encryption/anonymization of guessable values.
Keep the dedicated SQLite database under host-only write permission.
"""

from __future__ import annotations

import hashlib
import json
import math
import sqlite3
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

_MAX_TEXT = 100_000
_MAX_CASES = 10_000
_MAX_REVIEW_BATCH = 16_384


def content_digest(data: str | bytes) -> str:
    """Hash exact UTF-8 text or bytes; no normalization or source inference."""
    if isinstance(data, str):
        data = data.encode("utf-8")
    if not isinstance(data, bytes):
        raise TypeError("digest input must be str or bytes")
    return hashlib.sha256(data).hexdigest()


def _digest(domain: str, *parts: object) -> str:
    return content_digest(json.dumps([domain, *parts], ensure_ascii=True, separators=(",", ":"), allow_nan=False))


def _text(value: object) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > _MAX_TEXT:
        raise ValueError("nonempty bounded text required")
    return value


def _sha(value: object) -> str:
    if not isinstance(value, str) or len(value) != 64 or any(c not in "0123456789abcdef" for c in value):
        raise ValueError("lowercase SHA-256 digest required")
    return value


def _digests(values: tuple[str, ...]) -> tuple[str, ...]:
    if not isinstance(values, tuple) or len(values) > _MAX_CASES:
        raise ValueError("bounded tuple of digests required")
    normalized = tuple(sorted(_sha(value) for value in values))
    if len(set(normalized)) != len(normalized):
        raise ValueError("duplicate identifiers")
    return normalized


@dataclass(frozen=True)
class EvidenceInput:
    claim_key: str
    value: str
    source_id: str
    source_version: str
    source_digest: str
    evidence_digest: str
    producer_id: str

    def __post_init__(self) -> None:
        for field in ("claim_key", "value", "source_id", "source_version", "producer_id"):
            _text(getattr(self, field))
        _sha(self.source_digest)
        _sha(self.evidence_digest)

    def _metadata(self) -> tuple[str, ...]:
        return (
            _digest("claim-key", self.claim_key),
            _digest("claim-value", self.value),
            _digest("source-id", self.source_id),
            _digest("source-version", self.source_version),
            self.source_digest,
            self.evidence_digest,
            _digest("actor", self.producer_id),
        )

    @property
    def evidence_id(self) -> str:
        return _digest("agh.decision.evidence/1", *self._metadata())


class _BatchIdentityCache:
    """Operation-local canonical memoization for explicit isolated experiments.

    No alternative serializer/hash, no persisted state, no verifier result
    caching. Exact built-in strings only; subclasses follow the old path.
    Capacity and per-component limits bound transient retained references.
    """

    def __init__(self) -> None:
        self._digests: dict[tuple[str, ...], str] = {}

    def digest(self, domain: str, *parts: str) -> str:
        if type(domain) is not str or any(type(part) is not str or len(part) > 512 for part in parts):
            return _digest(domain, *parts)
        key = (domain, *parts)
        prior = self._digests.get(key)
        if prior is not None:
            return prior
        result = _digest(domain, *parts)
        if len(self._digests) < 8192:
            self._digests[key] = result
        return result

    @staticmethod
    def supports(candidate: EvidenceInput) -> bool:
        return type(candidate) is EvidenceInput and all(
            type(getattr(candidate, field)) is str
            for field in (
                "claim_key", "value", "source_id", "source_version",
                "source_digest", "evidence_digest", "producer_id",
            )
        )

    def identity(self, candidate: EvidenceInput) -> tuple[tuple[str, ...], str]:
        # Read the current frozen fields each time. Do not reuse an object's
        # identity snapshot across callbacks; external callbacks stay intact.
        if not self.supports(candidate):
            return candidate._metadata(), candidate.evidence_id
        meta = (
            self.digest("claim-key", candidate.claim_key),
            self.digest("claim-value", candidate.value),
            self.digest("source-id", candidate.source_id),
            self.digest("source-version", candidate.source_version),
            candidate.source_digest,
            candidate.evidence_digest,
            self.digest("actor", candidate.producer_id),
        )
        return meta, self.digest("agh.decision.evidence/1", *meta)

    def clear(self) -> None:
        self._digests.clear()


@dataclass(frozen=True)
class ReviewVerdict:
    status: Literal["accept", "reject", "unresolved"]
    reason: str
    candidate_id: str

    def __post_init__(self) -> None:
        if self.status not in ("accept", "reject", "unresolved"):
            raise ValueError("unknown review status")
        _text(self.reason)
        _sha(self.candidate_id)


@dataclass(frozen=True)
class EvidenceReceipt:
    evidence_id: str
    key_digest: str
    value_digest: str
    source_id_digest: str
    source_version_digest: str
    source_digest: str
    evidence_digest: str
    producer_digest: str
    reviewer_digest: str
    review_digest: str
    status: Literal["accepted", "rejected", "unresolved", "quarantined", "revoked"]

    def matches(self, candidate: EvidenceInput) -> bool:
        """Bind a receipt to caller-provided material; not a freshness check."""
        return self.evidence_id == candidate.evidence_id and (
            self.key_digest, self.value_digest, self.source_id_digest, self.source_version_digest,
            self.source_digest, self.evidence_digest, self.producer_digest,
        ) == candidate._metadata()


@dataclass(frozen=True)
class StrategyCandidate:
    scope: str
    artifact_digest: str
    producer_id: str
    training_cases: tuple[str, ...] = ()
    training_groups: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        _text(self.scope)
        _sha(self.artifact_digest)
        _text(self.producer_id)
        _digests(self.training_cases)
        _digests(self.training_groups)
        if bool(self.training_cases) != bool(self.training_groups):
            raise ValueError("declare both training case and source-group identifiers")

    @property
    def candidate_id(self) -> str:
        return _digest(
            "agh.decision.strategy/1", self.scope, self.artifact_digest, self.producer_id,
            _digests(self.training_cases), _digests(self.training_groups),
        )


@dataclass(frozen=True)
class ReplayCase:
    case_digest: str
    group_digest: str
    baseline_score: float
    candidate_score: float
    baseline_tokens: int
    candidate_tokens: int

    def __post_init__(self) -> None:
        _sha(self.case_digest)
        _sha(self.group_digest)
        for value in (self.baseline_score, self.candidate_score):
            if type(value) not in (int, float) or not 0 <= value <= 1 or not math.isfinite(value):
                raise ValueError("scores must be finite numbers within [0,1]")
        for tokens in (self.baseline_tokens, self.candidate_tokens):
            if type(tokens) is not int or not 0 <= tokens <= 10**12:
                raise ValueError("token counts must be nonnegative known integers")


@dataclass(frozen=True)
class ReplayVerdict:
    candidate_id: str
    baseline_digest: str
    replay_digest: str
    cases: tuple[ReplayCase, ...]

    def __post_init__(self) -> None:
        for value in (self.candidate_id, self.baseline_digest, self.replay_digest):
            _sha(value)
        if not isinstance(self.cases, tuple) or len(self.cases) > _MAX_CASES:
            raise ValueError("bounded tuple of replay cases required")
        if any(not isinstance(case, ReplayCase) for case in self.cases):
            raise ValueError("invalid replay case")
        _digests(tuple(case.case_digest for case in self.cases))

    @property
    def receipt_digest(self) -> str:
        rows = [
            (r.case_digest, r.group_digest, r.baseline_score, r.candidate_score, r.baseline_tokens, r.candidate_tokens)
            for r in sorted(self.cases, key=lambda r: r.case_digest)
        ]
        return _digest("agh.decision.replay/1", self.candidate_id, self.baseline_digest, self.replay_digest, rows)


@dataclass(frozen=True)
class PromotionResult:
    status: Literal["promoted", "rejected", "stale"]
    candidate_id: str
    artifact_digest: str
    receipt_digest: str
    reason: str


class DecisionMemory:
    """One file-backed store. Each operation uses a fresh SQLite connection.

    Mutations serialize across threads/processes and roll back atomically.
    Lookup is hash-only; reattach the exact candidate from the authorized
    source and recheck live status before using its value. There is no
    automatic newest-version rule: changed facts or inconsistent bytes
    quarantine conflicting receipts until explicit revocation and re-review.
    """

    def __init__(self, path: str | Path):
        if str(path) == ":memory:":
            raise ValueError("file-backed storage required")
        self.path = Path(path)
        with self._transaction(write=True) as db:
            db.execute("CREATE TABLE IF NOT EXISTS dm_meta (version INTEGER PRIMARY KEY CHECK(version=1))")
            db.execute("INSERT OR IGNORE INTO dm_meta VALUES (1)")
            if [row[0] for row in db.execute("SELECT version FROM dm_meta")] != [1]:
                raise ValueError("unsupported decision memory version")
            db.execute("""
                CREATE TABLE IF NOT EXISTS dm_receipts (
                    evidence_id TEXT PRIMARY KEY, key_digest TEXT NOT NULL, value_digest TEXT NOT NULL,
                    source_id_digest TEXT NOT NULL, source_version_digest TEXT NOT NULL,
                    source_digest TEXT NOT NULL, evidence_digest TEXT NOT NULL, producer_digest TEXT NOT NULL,
                    reviewer_digest TEXT NOT NULL, review_digest TEXT NOT NULL, status TEXT NOT NULL
                )
            """)
            db.execute("CREATE INDEX IF NOT EXISTS dm_key ON dm_receipts (key_digest, status)")
            db.execute(
                "CREATE INDEX IF NOT EXISTS dm_source ON dm_receipts (source_id_digest, source_version_digest, status)"
            )
            db.execute("""
                CREATE TABLE IF NOT EXISTS dm_events (
                    seq INTEGER PRIMARY KEY, kind TEXT NOT NULL, subject TEXT NOT NULL, detail TEXT NOT NULL,
                    previous TEXT NOT NULL, digest TEXT NOT NULL
                )
            """)
            db.execute("""
                CREATE TABLE IF NOT EXISTS dm_strategy (
                    scope TEXT NOT NULL, artifact TEXT NOT NULL, parent TEXT,
                    candidate TEXT NOT NULL, receipt TEXT NOT NULL, status TEXT NOT NULL,
                    PRIMARY KEY(scope, artifact)
                )
            """)
            db.execute("""
                CREATE TABLE IF NOT EXISTS dm_active (
                    scope TEXT PRIMARY KEY, artifact TEXT NOT NULL, generation INTEGER NOT NULL
                )
            """)
            db.execute("""
                CREATE TABLE IF NOT EXISTS dm_holdout (
                    kind TEXT NOT NULL, digest TEXT NOT NULL, candidate TEXT NOT NULL,
                    PRIMARY KEY(kind, digest)
                )
            """)

    @contextmanager
    def _transaction(self, *, write: bool = False) -> Iterator[sqlite3.Connection]:
        db = sqlite3.connect(self.path, timeout=15, isolation_level=None)
        db.row_factory = sqlite3.Row
        try:
            db.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    @staticmethod
    def _event(db: sqlite3.Connection, kind: str, subject: str, detail: str) -> None:
        last = db.execute("SELECT seq, digest FROM dm_events ORDER BY seq DESC LIMIT 1").fetchone()
        seq, previous = (last[0] + 1, last[1]) if last else (1, "0" * 64)
        digest = _digest("agh.decision.audit/1", seq, kind, subject, detail, previous)
        db.execute("INSERT INTO dm_events VALUES (?,?,?,?,?,?)", (seq, kind, subject, detail, previous, digest))

    def checkpoint(self, expected: tuple[int, str] | None = None) -> tuple[int, str]:
        """Verify event hashes and optionally an externally retained head.

        This verifies the event journal, not arbitrary direct edits to
        materialized receipt/strategy tables; only the host should write DB.
        """
        count, previous = 0, "0" * 64
        with self._transaction() as db:
            for row in db.execute("SELECT * FROM dm_events ORDER BY seq"):
                count += 1
                digest = _digest("agh.decision.audit/1", count, row["kind"], row["subject"], row["detail"], previous)
                if (row["seq"], row["previous"], row["digest"]) != (count, previous, digest):
                    raise ValueError("decision memory journal tampered")
                previous = digest
        if expected is not None and expected != (count, previous):
            raise ValueError("decision memory checkpoint mismatch")
        return count, previous

    @staticmethod
    def _receipt(row: sqlite3.Row) -> EvidenceReceipt:
        receipt = EvidenceReceipt(**dict(row))
        if _digest(
            "agh.decision.evidence/1", receipt.key_digest, receipt.value_digest, receipt.source_id_digest,
            receipt.source_version_digest, receipt.source_digest, receipt.evidence_digest, receipt.producer_digest,
        ) != receipt.evidence_id:
            raise ValueError("decision receipt identity mismatch")
        if receipt.status not in ("accepted", "rejected", "unresolved", "quarantined", "revoked"):
            raise ValueError("invalid decision receipt status")
        return receipt

    def get(self, evidence_id: str) -> EvidenceReceipt | None:
        with self._transaction() as db:
            row = db.execute("SELECT * FROM dm_receipts WHERE evidence_id=?", (_sha(evidence_id),)).fetchone()
            return self._receipt(row) if row else None

    def lookup(self, claim_key: str) -> tuple[EvidenceReceipt, ...]:
        """Stable identity-sorted fresh receipts; no guesses about recency."""
        key = _digest("claim-key", _text(claim_key))
        with self._transaction() as db:
            rows = db.execute(
                "SELECT * FROM dm_receipts WHERE key_digest=? AND status='accepted' ORDER BY evidence_id", (key,)
            )
            return tuple(self._receipt(row) for row in rows)

    @staticmethod
    def _prepare_review(
        candidate: EvidenceInput, reviewer_id: str, verifier: Callable[[EvidenceInput], ReviewVerdict],
        *, _identity_cache: _BatchIdentityCache | None = None,
    ) -> tuple[str, tuple[str, ...], str, str, str]:
        if not isinstance(candidate, EvidenceInput):
            raise TypeError("EvidenceInput required")
        if _identity_cache is None or not _identity_cache.supports(candidate):
            reviewer = _digest("actor", _text(reviewer_id))
            metadata = candidate._metadata()
            if reviewer == metadata[-1] or reviewer_id.strip() == candidate.producer_id.strip():
                raise ValueError("producer cannot review own evidence")
            eid = candidate.evidence_id
        else:
            reviewer = _identity_cache.digest("actor", _text(reviewer_id))
            metadata, eid = _identity_cache.identity(candidate)
            if reviewer == metadata[-1] or reviewer_id.strip() == candidate.producer_id.strip():
                raise ValueError("producer cannot review own evidence")
        # Run potentially expensive callbacks with no SQLite write lock held.
        verdict = verifier(candidate)
        if not isinstance(verdict, ReviewVerdict) or verdict.candidate_id != eid:
            raise ValueError("review must bind exact candidate")
        review_digest = _digest("agh.decision.review/1", eid, reviewer, verdict.status, verdict.reason)
        statuses = {"accept": "accepted", "reject": "rejected", "unresolved": "unresolved"}
        return eid, metadata, reviewer, review_digest, statuses[verdict.status]

    def _write_review(
        self, db: sqlite3.Connection, prepared: tuple[str, tuple[str, ...], str, str, str],
    ) -> EvidenceReceipt:
        eid, metadata, reviewer, review_digest, status = prepared
        prior = db.execute("SELECT * FROM dm_receipts WHERE evidence_id=?", (eid,)).fetchone()
        if prior is not None:
            current = self._receipt(prior)
            # Terminal revocation/rejection cannot be overwritten. New
            # verified acceptance may revive unresolved/quarantined only
            # if the conflicts have explicitly been revoked.
            if current.status in ("revoked", "rejected"):
                return current
            if current.status == "accepted" and status == "accepted":
                return current
            if current.status == "quarantined" and status != "accepted":
                # Rejecting or abstaining on a conflicted claim is not an
                # explicit revocation of an earlier accepted attestation.
                return current
        if status == "accepted":
            conflicts = db.execute(
                """SELECT evidence_id FROM dm_receipts
                   WHERE status IN ('accepted','quarantined') AND evidence_id != ?
                   AND ((key_digest=? AND value_digest!=?) OR
                        (source_id_digest=? AND source_version_digest=? AND source_digest!=?))
                   ORDER BY evidence_id""",
                (eid, *metadata[:5]),
            ).fetchall()
            if conflicts:
                status = "quarantined"
                for conflict in conflicts:
                    db.execute("UPDATE dm_receipts SET status='quarantined' WHERE evidence_id=?", (conflict[0],))
                    self._event(db, "evidence.quarantine", conflict[0], eid)
        db.execute(
            """INSERT INTO dm_receipts VALUES (?,?,?,?,?,?,?,?,?,?,?)
               ON CONFLICT(evidence_id) DO UPDATE SET
               reviewer_digest=excluded.reviewer_digest, review_digest=excluded.review_digest,
               status=excluded.status""",
            (eid, *metadata, reviewer, review_digest, status),
        )
        self._event(db, "evidence." + status, eid, review_digest)
        return self._receipt(db.execute("SELECT * FROM dm_receipts WHERE evidence_id=?", (eid,)).fetchone())

    def review(
        self, candidate: EvidenceInput, *, reviewer_id: str, verifier: Callable[[EvidenceInput], ReviewVerdict],
    ) -> EvidenceReceipt:
        prepared = self._prepare_review(candidate, reviewer_id, verifier)
        with self._transaction(write=True) as db:
            return self._write_review(db, prepared)

    def review_verified_batch(
        self, candidates: tuple[EvidenceInput, ...], *,
        reviewer_id: str, verifier: Callable[[EvidenceInput], ReviewVerdict],
        experimental_cached_identity: bool = False,
    ) -> tuple[EvidenceReceipt, ...]:
        """Recheck an entire affirmative evidence set, then commit it atomically.

        A rejected/unknown binding or callback failure makes no batch writes.
        This is for already verified coverage, not an API for
        recording negative verdicts; use review() for those. Existing terminal
        revocation and conflict quarantine rules still apply. Callbacks run
        before the transaction; the host must provide a stable source snapshot
        and is responsible for any side effects of its callbacks.

        experimental_cached_identity is an opt-in, bounded experiment on
        canonical identity derivation; defaults to the original implementation.
        """
        if not isinstance(candidates, tuple) or len(candidates) > _MAX_REVIEW_BATCH:
            raise ValueError("bounded evidence batch required")
        if any(not isinstance(c, EvidenceInput) for c in candidates):
            raise TypeError("EvidenceInput required")
        if type(experimental_cached_identity) is not bool:
            raise TypeError("experimental_cached_identity must be bool")
        # Nonstandard subclasses intentionally use the unchanged path. Do
        # not allow a custom value's hashing/equality or overridden identity
        # property to change the callback contract through memoization.
        cache = _BatchIdentityCache() if (
            experimental_cached_identity
            and type(reviewer_id) is str
            and all(_BatchIdentityCache.supports(c) for c in candidates)
        ) else None
        try:
            ids = tuple(c.evidence_id for c in candidates) if cache is None else tuple(
                cache.identity(c)[1] for c in candidates
            )
            if len(set(ids)) != len(ids):
                raise ValueError("duplicate evidence in batch")
            _text(reviewer_id)
            prepared = []
            for candidate in candidates:
                item = self._prepare_review(candidate, reviewer_id, verifier) if cache is None else (
                    self._prepare_review(candidate, reviewer_id, verifier, _identity_cache=cache)
                )
                if item[-1] != "accepted":
                    raise ValueError("batch relation recheck did not confirm prior evidence")
                prepared.append(item)
        finally:
            if cache is not None:
                cache.clear()  # No transient raw strings retained during writes.
        if not prepared:
            return ()
        with self._transaction(write=True) as db:
            for item in prepared:
                self._write_review(db, item)
            # Later conflicts may quarantine earlier rows in the same batch.
            # Return all statuses from this one transaction, not separate lookups.
            return tuple(self._receipt(db.execute(
                "SELECT * FROM dm_receipts WHERE evidence_id=?", (eid,),
            ).fetchone()) for eid in ids)

    def revoke(self, evidence_id: str, *, reason: str) -> bool:
        eid, why = _sha(evidence_id), _digest("reason", _text(reason))
        with self._transaction(write=True) as db:
            row = db.execute("SELECT status FROM dm_receipts WHERE evidence_id=?", (eid,)).fetchone()
            if row is None:
                raise KeyError("unknown evidence receipt")
            if row[0] == "revoked":
                return False
            db.execute("UPDATE dm_receipts SET status='revoked' WHERE evidence_id=?", (eid,))
            self._event(db, "evidence.revoked", eid, why)
            return True

    def initialize_strategy(self, scope: str, artifact_digest: str, *, authority_id: str) -> None:
        """Explicit host baseline. Never changes an existing active pointer."""
        scope_id = _digest("scope", _text(scope))
        artifact = _sha(artifact_digest)
        authority = _digest("actor", _text(authority_id))
        with self._transaction(write=True) as db:
            row = db.execute("SELECT artifact FROM dm_active WHERE scope=?", (scope_id,)).fetchone()
            if row:
                if row[0] != artifact:
                    raise ValueError("scope already has an initialized strategy")
                return
            db.execute(
                "INSERT INTO dm_strategy VALUES (?,?,?,?,?,?)",
                (scope_id, artifact, None, artifact, authority, "baseline"),
            )
            db.execute("INSERT INTO dm_active VALUES (?,?,1)", (scope_id, artifact))
            self._event(db, "strategy.initialized", scope_id, _digest("baseline", artifact, authority))

    def active_strategy(self, scope: str) -> str | None:
        with self._transaction() as db:
            row = db.execute(
                "SELECT artifact FROM dm_active WHERE scope=?", (_digest("scope", _text(scope)),)
            ).fetchone()
            return row[0] if row else None

    def promote(
        self, candidate: StrategyCandidate, *, reviewer_id: str,
        evaluate: Callable[[StrategyCandidate, str], ReplayVerdict],
    ) -> PromotionResult:
        """Gate an opaque strategy reference; never writes policies or code.

        At least four cases across two held-out source groups, all scores
        nondegrading, plus a quality gain or fewer total tokens. This is a
        conservative local guard, not a statistical major-version benchmark.
        Valid evaluated holdouts are consumed even for rejected attempts.
        """
        if not isinstance(candidate, StrategyCandidate):
            raise TypeError("StrategyCandidate required")
        reviewer = _digest("actor", _text(reviewer_id))
        if reviewer_id.strip() == candidate.producer_id.strip():
            raise ValueError("strategy producer cannot evaluate own replay")
        scope = _digest("scope", candidate.scope)
        with self._transaction() as db:
            active = db.execute("SELECT artifact, generation FROM dm_active WHERE scope=?", (scope,)).fetchone()
            if active is None:
                raise ValueError("initialize trusted baseline first")
            baseline, generation = active
            if db.execute(
                "SELECT 1 FROM dm_strategy WHERE scope=? AND artifact=?", (scope, candidate.artifact_digest),
            ).fetchone():
                raise ValueError("strategy artifact already recorded")
        report = evaluate(candidate, baseline)
        if not isinstance(report, ReplayVerdict) or (
            report.candidate_id, report.baseline_digest
        ) != (candidate.candidate_id, baseline):
            raise ValueError("replay must bind exact candidate and baseline")
        cases = {case.case_digest for case in report.cases}
        groups = {case.group_digest for case in report.cases}
        if cases & set(candidate.training_cases) or groups & set(candidate.training_groups):
            raise ValueError("replay overlaps training cases or source groups")
        if len(cases) < 4 or len(groups) < 2:
            raise ValueError("insufficient independent holdout coverage")
        receipt = _digest("agh.decision.promotion/1", reviewer, report.receipt_digest)
        gain = any(case.candidate_score > case.baseline_score for case in report.cases)
        cheaper = sum(case.candidate_tokens for case in report.cases) < sum(
            case.baseline_tokens for case in report.cases
        )
        good = all(case.candidate_score >= case.baseline_score for case in report.cases) and (gain or cheaper)
        outcome: Literal["promoted", "rejected", "stale"] = "promoted" if good else "rejected"
        with self._transaction(write=True) as db:
            already_recorded = db.execute(
                "SELECT 1 FROM dm_strategy WHERE scope=? AND artifact=?", (scope, candidate.artifact_digest),
            ).fetchone() is not None
            for kind, digests in (("case", cases), ("group", groups), ("replay", {report.replay_digest})):
                for digest in sorted(digests):
                    if db.execute("SELECT 1 FROM dm_holdout WHERE kind=? AND digest=?", (kind, digest)).fetchone():
                        raise ValueError("held-out case, group or replay already consumed")
                    db.execute("INSERT INTO dm_holdout VALUES (?,?,?)", (kind, digest, candidate.candidate_id))
            current = db.execute("SELECT artifact, generation FROM dm_active WHERE scope=?", (scope,)).fetchone()
            if already_recorded or current is None or tuple(current) != (baseline, generation):
                outcome = "stale"
            if not already_recorded:
                db.execute(
                    "INSERT INTO dm_strategy VALUES (?,?,?,?,?,?)",
                    (scope, candidate.artifact_digest, baseline, candidate.candidate_id, receipt, outcome),
                )
            if outcome == "promoted":
                db.execute(
                    "UPDATE dm_active SET artifact=?, generation=generation+1 WHERE scope=?",
                    (candidate.artifact_digest, scope),
                )
            self._event(db, "strategy." + outcome, candidate.candidate_id, receipt)
        reason = {"promoted": "independent replay passed", "rejected": "quality or cost gate failed",
                  "stale": "baseline changed during evaluation"}[outcome]
        return PromotionResult(outcome, candidate.candidate_id, candidate.artifact_digest, receipt, reason)

    def rollback(self, scope: str, *, reason: str) -> str:
        """Restore previous opaque artifact, never generate or execute it."""
        scope_id, why = _digest("scope", _text(scope)), _digest("reason", _text(reason))
        with self._transaction(write=True) as db:
            current = db.execute("SELECT artifact FROM dm_active WHERE scope=?", (scope_id,)).fetchone()
            if not current:
                raise ValueError("scope not initialized")
            artifact = current[0]
            previous = db.execute(
                "SELECT parent FROM dm_strategy WHERE scope=? AND artifact=?", (scope_id, artifact)
            ).fetchone()
            if previous is None or previous[0] is None:
                raise ValueError("no prior strategy")
            db.execute("UPDATE dm_strategy SET status='rolled_back' WHERE scope=? AND artifact=?", (scope_id, artifact))
            db.execute(
                "UPDATE dm_active SET artifact=?, generation=generation+1 WHERE scope=?", (previous[0], scope_id)
            )
            self._event(db, "strategy.rollback", scope_id, _digest("rollback", artifact, previous[0], why))
            return previous[0]


__all__ = [
    "DecisionMemory",
    "EvidenceInput",
    "EvidenceReceipt",
    "PromotionResult",
    "ReplayCase",
    "ReplayVerdict",
    "ReviewVerdict",
    "StrategyCandidate",
    "content_digest",
]
