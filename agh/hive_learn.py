"""主动学习回路：用缺口驱动外部知识获取，产生新疑问。

## AGH 的目标定位

AGH 不是要「一次读对一段材料」，是要做 **AGI 的思维链路层**：
靠主动学习外部知识，不断产生新疑问，推动下一轮。

现有的 `run_hive_chain` 已经有 reframe 循环——把共缺口写回下一轮视角重看。
但那个循环只读**同一份材料**，是纯自问自答：

    读 -> 找到缺口 -> 换个看法再读同一份材料 -> 缺口还在 -> 停

缺口永远补不上，因为答案不在这段材料里。

## 这个模块补的是那一步

    读 -> 找到缺口 -> **外部检索** -> 新知识并入材料
       -> **产生新疑问** -> 下一轮读新材料的完整版

三个部件：

- `KnowledgeSource`：协议。给定一个缺口（自然语言问句），返回若干条知识。
  故意做成协议而不是具体实现：现在没有 LLM 也没有检索 API，
  但机制可以先建起来、用确定性源验证，接真模型时只换实现。
- `LearningRound`：一轮的学习记录（缺口 -> 查了什么 -> 拿到什么 -> 新疑问）。
- `run_learning_chain`：把「读 -> 缺口 -> 查 -> 新疑问 -> 再读」串成多轮。

## 一个刻意的设计选择：新疑问必须来自新知识

如果「新疑问」只是重复原来的缺口，那循环会空转（查不到就再查一遍，直到轮数耗尽）。
所以 `LearningRound.new_questions` 只收**由检索到的知识引发的**疑问，
查不到东西就如实记「这轮没学到新东西」，然后停。

这是防止自己骗自己的地方：**空转不是学习。**
`stagnant` 为 True 的轮次会累积，一旦连续没有新知识就终止。

## 边界（必须写清楚）

- 现在**没有真实的外部知识源**。`DictSource` 是确定性的本地字典，
  用来验证回路能跑、缺口能被补上、新疑问能生成。
- 真实检索需要 API key 或本地模型，当前环境两者都没有。
- 这个模块证明的是**机制在跑**，不是**系统能学到真东西**。
  后者要等接上真源。
"""

from __future__ import annotations

import hashlib
import re
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from itertools import islice
from typing import Protocol

from .eventlog import EventLog
from .hive import GestaltMerge, HiveConfig, HiveWorker, run_hive_chain
from .hive_evidence import (
    EvidenceCandidate,
    EvidenceCorrection,
    EvidenceRecord,
    EvidenceSource,
    EvidenceVerdict,
    EvidenceVerifier,
)
from .hive_gap import filter_gaps

# --------------------------------------------------------------------------
# 知识源
# --------------------------------------------------------------------------


class KnowledgeSource(Protocol):
    """外部知识的入口。一个缺口进去，若干条知识出来。

    实现约定：
    - 查不到就返回空元组，**不要编**。
    - 返回的每条知识应当是陈述句，能被并进材料继续读。
    """

    @property
    def name(self) -> str: ...

    def query(self, question: str, *, limit: int = 3) -> tuple[str, ...]: ...


class DictSource:
    """确定性本地知识源。用于验证回路，不是真检索。

    匹配方式：问题里的任意关键词出现在条目里就算命中。
    故意做得简单——它的作用是「证明机制能跑通」，不是「证明能学到真东西」。
    """

    def __init__(self, entries: Sequence[str], *, name: str = "dict") -> None:
        self._entries = tuple(entries)
        self._name = name

    @property
    def name(self) -> str:
        return self._name

    def query(self, question: str, *, limit: int = 3) -> tuple[str, ...]:
        if type(limit) is not int or limit < 0:
            raise ValueError("limit 必须是非负整数")
        if limit == 0:
            return ()
        # 从问句里取长度 >= 2 的中文片段作为关键词
        keys = [k for k in re.split(r"[，。？、；：\s]+", question) if len(k) >= 2]
        out: list[str] = []
        for e in self._entries:
            if any(k in e for k in keys) and e not in out:
                out.append(e)
                if len(out) >= limit:
                    break
        return tuple(out)


class NullSource:
    """什么也查不到的源。用于确认「查不到时循环会停」。"""

    @property
    def name(self) -> str:
        return "null"

    def query(self, question: str, *, limit: int = 3) -> tuple[str, ...]:
        return ()


# --------------------------------------------------------------------------
# 学习轮
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class LearningRound:
    """一轮主动学习：读了什么、缺什么、查了什么、学到什么、想问什么。"""

    round_index: int
    gaps: tuple[str, ...]
    """这轮读出来的共缺口，是检索的输入。"""

    fetched: tuple[str, ...]
    """外部知识源返回的知识条目。空表示没查到——**如实记录，不要编。**"""

    new_questions: tuple[str, ...]
    """由新知识引发的疑问。

    只有 genuinely new 的知识才产生疑问；查不到就没有新疑问。
    这是「空转不是学习」的判据。
    """

    query: str = ""
    """这轮实际拿去检索的查询词。

    记录它是为了让「疑问驱动下一轮」可追溯——否则无法说明
    第二轮的查询是从哪来的。
    """

    followup: str = ""
    """这轮的**疑问**转成的下一轮查询词。

    空表示这轮没产生值得追问的疑问，下一轮退回用缺口检索。
    """

    applied: tuple[str, ...] = ()
    """Fresh material actually admitted; distinct from raw retrieved text."""

    evidence: tuple[EvidenceRecord, ...] = ()
    """Per-candidate records, including duplicates, rejection and uncertainty."""

    retrieval_error: str = ""

    @property
    def stagnant(self) -> bool:
        """No novel material was admitted, even if retrieval returned text."""
        return not self.applied


@dataclass
class LearningReport:
    """整条学习链的结果。"""

    rounds: list[LearningRound] = field(default_factory=list)
    material: str = ""
    """最终材料（原始 + 累积的外部知识）。"""

    final: GestaltMerge | None = None
    closed_reason: str = ""

    original_material: str = ""
    final_material: str | None = None
    """Exact input of the last successful read; never assume it equals material."""

    final_read_reason: str = ""
    corrections: list[EvidenceCorrection] = field(default_factory=list)
    retrieval_calls: int = 0
    read_passes: int = 0
    attempted_reads: int = 0
    successful_reads: int = 0
    failed_reads: int = 0
    extra_final_read: bool = False
    _read_evidence_ids: frozenset[str] = field(default_factory=frozenset, repr=False)

    @property
    def evidence(self) -> tuple[EvidenceRecord, ...]:
        return tuple(e for r in self.rounds for e in r.evidence)

    @property
    def active_evidence(self) -> tuple[EvidenceRecord, ...]:
        revoked = {c.evidence_id for c in self.corrections}
        return tuple(e for e in self.evidence if e.applied and e.evidence_id not in revoked)

    @property
    def learned(self) -> tuple[str, ...]:
        """Legacy alias: new context actually applied, including unverified text.

        Consumers requiring verified knowledge must use `verified` instead.
        Unresolved, rejected, duplicate, conflicting and retracted text is
        never counted as new applied context.
        """
        return tuple(e.candidate.text for e in self.active_evidence)

    @property
    def verified(self) -> tuple[str, ...]:
        """Applied context with an explicit accepting verifier verdict."""
        return tuple(e.candidate.text for e in self.active_evidence if e.status == "accepted")

    @property
    def pending(self) -> tuple[str, ...]:
        """Active additions not included in the last successful read."""
        return tuple(e.candidate.text for e in self.active_evidence if e.evidence_id not in self._read_evidence_ids)

    @property
    def final_is_current(self) -> bool:
        return self.final is not None and self.final_material == self.material

    def _rebuild_material(self) -> None:
        # Keep source paragraphs distinct, without markup that could be mistaken for facts.
        self.material = "\n".join((self.original_material, *self.learned)) if self.learned else self.original_material

    def retract(
        self, evidence_id: str, reason: str, *, round_index: int | None = None, log: EventLog | None = None
    ) -> None:
        """Record caller feedback (or a detected conflict) without overwriting history.

        Invalidation removes the item from active context/verified knowledge;
        the previous read remains explicitly associated with its old input.
        No automatic read or external query is performed. Pass the same
        optional hash-chain log to record later feedback without raw text.
        """
        if not isinstance(reason, str) or not reason.strip():
            raise ValueError("correction must have a reason")
        if not any(e.evidence_id == evidence_id for e in self.active_evidence):
            raise ValueError("unknown or already inactive evidence")
        if log is not None:
            log.append(
                "learning.correction",
                {
                    "evidence_id": evidence_id,
                    "reason_sha256": _digest(reason),
                    "round": round_index,
                },
            )
        self.corrections.append(EvidenceCorrection(evidence_id, reason, round_index))
        self._rebuild_material()
        if round_index is None and not self.final_is_current and "pending-reread" not in self.closed_reason:
            self.closed_reason += ": correction-pending-reread"

    @property
    def questions(self) -> tuple[str, ...]:
        """所有产生过的疑问，去重保序。"""
        out: list[str] = []
        for r in self.rounds:
            for q in r.new_questions:
                if q not in out:
                    out.append(q)
        return tuple(out)

    @property
    def gap_trace(self) -> list[int]:
        return [len(r.gaps) for r in self.rounds]


def _followup_from(questions: Sequence[str]) -> str:
    """把疑问转成下一轮的检索词。

    ## 为什么需要这一步

    在它之前，回路是这样的：

        读到缺口 -> 查 -> 产生疑问 -> （疑问只被记下来，没有下一次）

    疑问只是账本上的一行，不影响下一轮查什么。那不叫迭代，叫记录。
    有了这一步，下一轮的查询由**上一轮的好奇心**决定：

        读 -> 缺口 -> 查 -> 疑问 -> 拿疑问去查 -> 新知识 -> 再疑问 ...

    这是「自我迭代」在机制上的最小实现。

    ## 怎么转

    疑问句本身不适合直接当查询词（长、含疑问语气）。
    这里取疑问里的**引号内概念**——那正是「材料里没提的那一环」：

        「代际」材料里没提，而知识说「旧段回收采用 epoch 代际机制」...
        -> 检索词 = 代际

    取不到概念就返回空，下一轮退回用缺口检索。
    **不猜、不硬造**——宁可退回缺口，也不要拿一句问话去撞检索引擎。
    """
    import re

    for q in questions:
        # 概念位是句首「」里的内容
        m = re.match(r"^「([^」]+)」", q.strip())
        if m:
            term = m.group(1).strip()
            if term:
                return term
        # 备用：从「和「X」的理解」里取
        m2 = re.search(r"关于「([^」]+)」", q)
        if m2:
            term = m2.group(1).strip()
            if term:
                return term
    return ""


def _questions_from(knowledge: Sequence[str], gaps: Sequence[str], material: str = "") -> tuple[str, ...]:
    """从新学到的东西里生成疑问。

    ## 走过两条路，第一条基本不触发

    **第一条（保守规则）**：知识含「取决于/需要确认/尚未」这类标记词才算开放点。
    问题是真实检索到的知识**绝大多数是陈述句**，一条标记都没有——
    端到端实测：学到 1 条知识，疑问 **0** 条。

    **第二条（词边界）**：知识里提到、材料里没有的**名词性概念**，
    就是「材料缺的一环」的字面证据。用 `hive_ask`（jieba 分词 + 词性过滤）。

    现在优先走第二条，第一条作为兜底（jieba 没装时用）。
    """
    if material:
        from .hive_ask import available as _ask_available
        from .hive_ask import questions_from_gap

        if _ask_available():
            out = questions_from_gap(material, knowledge, gaps)
            if out:
                return out

    markers = ("取决于", "需要确认", "尚未", "不确定", "视情况", "待定")
    fallback: list[str] = []
    for k in knowledge:
        if k in gaps:
            continue
        opened = "？" in k or "?" in k or any(m in k for m in markers)
        if opened and k not in fallback:
            fallback.append(k)
    return tuple(fallback)


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", errors="surrogatepass")).hexdigest()


def _normalize(text: str) -> str:
    return " ".join(unicodedata.normalize("NFC", text).split())


def _read(report: LearningReport, workers: Sequence[HiveWorker], cfg: HiveConfig, log: EventLog | None) -> bool:
    report.read_passes += 1
    chain = run_hive_chain(report.material, workers, cfg=cfg)
    report.final_read_reason = chain.closed_reason
    report.successful_reads += chain.reads
    report.failed_reads += len(chain.failures)
    report.attempted_reads += chain.reads + len(chain.failures)
    if log is not None:
        log.append(
            "learning.read",
            {
                "pass": report.read_passes,
                "material_sha256": _digest(report.material),
                "closed_reason": chain.closed_reason,
                "attempted_reads": chain.reads + len(chain.failures),
                "successful_reads": chain.reads,
                "failed_reads": len(chain.failures),
            },
        )
    if not chain.rounds or chain.closed_reason == "no_reading":
        # Do not pretend that an empty merge (all workers failed) read the context.
        return False
    report.final = chain.final
    report.final_material = report.material
    report._read_evidence_ids = frozenset(e.evidence_id for e in report.active_evidence)
    return True


def _fetch(source: KnowledgeSource | EvidenceSource, query: str, limit: int) -> tuple[EvidenceCandidate, ...]:
    rich = getattr(source, "query_evidence", None)
    raw = rich(query, limit=limit) if callable(rich) else source.query(query, limit=limit)
    if isinstance(raw, str):
        raise TypeError("knowledge source must return a sequence, not a single string")
    candidates = []
    for item in islice(raw, limit):
        if isinstance(item, EvidenceCandidate):
            candidates.append(item)
        elif isinstance(item, str) and not callable(rich):
            candidates.append(EvidenceCandidate(item))
        else:
            raise TypeError("invalid knowledge source response")
    return tuple(candidates)


def _assess(
    candidate: EvidenceCandidate,
    source: str,
    query: str,
    index: int,
    verifier: EvidenceVerifier | None,
    strict: bool,
    max_item_chars: int,
) -> EvidenceRecord:
    def record(status, reason, verdict=None):
        return EvidenceRecord(candidate, source, query, index, status, reason, verdict=verdict)

    if not candidate.text.strip():
        return record("rejected", "empty claim")
    try:
        for value in (candidate.text, candidate.source_ref, candidate.evidence_text, candidate.claim_key):
            value.encode("utf-8")
    except UnicodeError:
        return record("rejected", "invalid Unicode in evidence")
    if any(
        len(value) > max_item_chars
        for value in (candidate.text, candidate.source_ref, candidate.evidence_text, candidate.claim_key)
    ):
        return record("budget", "evidence item exceeds configured character limit")
    if not strict:
        return record("unverified", "legacy string retrieval; admitted only as unverified context")
    if not candidate.source_ref.strip() or not candidate.evidence_text.strip():
        return record("unresolved", "source reference or offered support missing")
    if verifier is None:
        return record("unresolved", "no explicit verifier configured")
    try:
        verdict = verifier(candidate)
    except Exception as exc:
        return record("unresolved", f"verification failed: {type(exc).__name__}")
    if not isinstance(verdict, EvidenceVerdict):
        return record("unresolved", "verifier did not return an EvidenceVerdict")
    status = {"accept": "accepted", "reject": "rejected", "unresolved": "unresolved"}[verdict.status]
    return record(status, verdict.reason, verdict)


def _resolve_conflicts(
    records: list[EvidenceRecord],
    report: LearningReport,
    conflicted_keys: set[str],
    index: int,
    log: EventLog | None,
) -> list[EvidenceRecord]:
    claims: dict[str, set[str]] = {}
    # Include prior accepted records even if they corroborated existing text
    # without adding it to material. Explicitly retracted records are excluded.
    retracted = {c.evidence_id for c in report.corrections}
    for record in (*report.evidence, *records):
        key = record.candidate.claim_key.strip()
        if key and record.verdict and record.verdict.status == "accept" and record.evidence_id not in retracted:
            claims.setdefault(key, set()).add(_normalize(record.candidate.text))
    conflicted_keys.update(key for key, texts in claims.items() if len(texts) > 1)

    for active in report.active_evidence:
        if active.candidate.claim_key.strip() in conflicted_keys:
            report.retract(
                active.evidence_id, "competing accepted claims with the same key", round_index=index, log=log
            )

    return [
        replace(record, status="conflict", reason="competing accepted claims with the same key")
        if record.status == "accepted" and record.candidate.claim_key.strip() in conflicted_keys
        else record
        for record in records
    ]


def run_learning_chain(
    material: str,
    workers: Sequence[HiveWorker],
    source: KnowledgeSource | EvidenceSource,
    *,
    cfg: HiveConfig | None = None,
    max_learn_rounds: int = 3,
    max_stagnant: int = 1,
    retrieval_limit: int = 3,
    verifier: EvidenceVerifier | None = None,
    max_item_chars: int = 10_000,
    max_added_chars: int = 50_000,
    refresh_final: bool = False,
    log: EventLog | None = None,
) -> LearningReport:
    """Read -> retrieve -> assess -> admit novel context -> read again.

    A legacy `KnowledgeSource` without a verifier retains its historical
    retrieval behavior, but its additions are explicitly *unverified*.
    A rich source (`query_evidence`) or explicit verifier enables strict
    admission: only a caller-supplied accepting verdict on a claim with
    offered support and reference admits it. A digest alone proves no truth.

    At most `max_learn_rounds` read passes and retrieval requests are issued.
    Per-item/added-context character limits apply before verification/admission;
    retrieved text is kept in the in-memory receipt, including rejected items,
    for inspection. An optional `log` records hashes, statuses and counts;
    raw text, queries, references and verdict explanations are not logged.
    Hashes provide linkage, not confidentiality/anonymization.
    `refresh_final=True` permits one extra read pass, bounded by `cfg`, without
    retrieval. The default adds no mandatory model calls and reports the
    previous final's exact input and pending unreviewed additions explicitly.
    """
    for name, value, minimum in (
        ("max_learn_rounds", max_learn_rounds, 0),
        ("max_stagnant", max_stagnant, 1),
        ("retrieval_limit", retrieval_limit, 0),
        ("max_item_chars", max_item_chars, 1),
        ("max_added_chars", max_added_chars, 0),
    ):
        if type(value) is not int or value < minimum:
            raise ValueError(f"{name} must be an integer >= {minimum}")

    cfg = cfg or HiveConfig()
    report = LearningReport(material=material, original_material=material)
    stagnant_run = 0
    pending_followup = ""
    strict = verifier is not None or callable(getattr(source, "query_evidence", None))
    source_name = getattr(source, "name", "")
    if not isinstance(source_name, str):
        source_name = ""
    conflicted_keys: set[str] = set()
    queried: set[str] = set()
    if log is not None:
        log.append(
            "learning.started",
            {
                "material_sha256": _digest(material),
                "source_sha256": _digest(source_name),
                "strict": strict,
                "max_learn_rounds": max_learn_rounds,
                "retrieval_limit": retrieval_limit,
                "max_added_chars": max_added_chars,
                "refresh_final": refresh_final,
            },
        )

    for i in range(max_learn_rounds):
        if not _read(report, workers, cfg, log):
            report.closed_reason = "read-failed: no usable reading"
            break
        final = report.final
        assert final is not None
        current = report.material
        raw_gaps = tuple(final.open_gaps)
        gaps = filter_gaps(raw_gaps, current) if raw_gaps else ()

        # Avoid querying the exact same normalized question after a completed
        # attempt. Try a fresh gap when a followup repeats the previous query.
        options = (pending_followup, *gaps)
        query = next((q for q in options if q and _normalize(q) not in queried), "") if retrieval_limit else ""

        candidates = ()
        retrieval_error = ""
        if query and retrieval_limit:
            queried.add(_normalize(query))
            report.retrieval_calls += 1
            try:
                candidates = _fetch(source, query, retrieval_limit)
            except Exception as exc:
                retrieval_error = type(exc).__name__
            if log is not None:
                log.append(
                    "learning.retrieval",
                    {
                        "round": i,
                        "query_sha256": _digest(query),
                        "source_sha256": _digest(source_name),
                        "retrieved_count": len(candidates),
                        "error": retrieval_error,
                    },
                )

        records = [
            _assess(candidate, source_name, query, i, verifier, strict, max_item_chars) for candidate in candidates
        ]
        if strict:
            records = _resolve_conflicts(records, report, conflicted_keys, i, log)
        known = _normalize(report.material)
        active_ids = {e.evidence_id for e in report.active_evidence}
        retracted_ids = {c.evidence_id for c in report.corrections}
        applied: list[str] = []
        added_chars = len(report.material) - len(material)
        for j, record in enumerate(records):
            if record.status not in ("accepted", "unverified"):
                continue
            text = record.candidate.text
            normalized = _normalize(text)
            if record.evidence_id in retracted_ids:
                records[j] = replace(record, status="rejected", reason="previously invalidated evidence")
            elif normalized in known or record.evidence_id in active_ids:
                records[j] = replace(record, status="duplicate", reason="already present in active context")
            elif added_chars + len(text) + 1 > max_added_chars:
                records[j] = replace(record, status="budget", reason="added context character budget exhausted")
            else:
                records[j] = replace(record, applied=True)
                applied.append(text)
                known += " " + normalized
                active_ids.add(record.evidence_id)
                added_chars += len(text) + 1

        new_q = _questions_from(applied, gaps, current)
        followup = _followup_from(new_q)
        rnd = LearningRound(
            round_index=i,
            gaps=gaps,
            fetched=tuple(candidate.text for candidate in candidates),
            new_questions=new_q,
            query=query,
            followup=followup,
            applied=tuple(applied),
            evidence=tuple(records),
            retrieval_error=retrieval_error,
        )
        if log is not None:
            for record in records:
                log.append(
                    "learning.evidence",
                    {
                        "round": i,
                        "evidence_id": record.evidence_id,
                        "candidate_sha256": record.candidate.digest,
                        "source_sha256": _digest(record.source),
                        "source_ref_sha256": _digest(record.candidate.source_ref),
                        "claim_key_sha256": _digest(record.candidate.claim_key),
                        "query_sha256": _digest(record.query),
                        "status": record.status,
                        "applied": record.applied,
                        "reason_sha256": _digest(record.reason),
                        "verdict": record.verdict.status if record.verdict else None,
                        "verifier_sha256": _digest(record.verdict.verifier_id) if record.verdict else None,
                    },
                )
        report.rounds.append(rnd)
        report._rebuild_material()
        if retrieval_error:
            report.closed_reason = f"retrieval-error: {retrieval_error}"
            break
        if rnd.stagnant:
            stagnant_run += 1
            if stagnant_run >= max_stagnant:
                report.closed_reason = "stagnant: 没有新材料被采纳"
                break
            pending_followup = ""
            continue
        stagnant_run = 0
        pending_followup = followup
    else:
        report.closed_reason = "max-rounds"

    if refresh_final and report.final_material is not None and not report.final_is_current:
        report.extra_final_read = True
        if not _read(report, workers, cfg, log):
            report.closed_reason += ": final-refresh-failed"
    if report.final_material is not None and not report.final_is_current:
        report.closed_reason += ": pending-reread"
    if log is not None:
        log.append(
            "learning.closed",
            {
                "material_sha256": _digest(report.material),
                "final_material_sha256": _digest(report.final_material) if report.final_material is not None else None,
                "final_is_current": report.final_is_current,
                "pending_count": len(report.pending),
                "learned_count": len(report.learned),
                "verified_count": len(report.verified),
                "retrieval_calls": report.retrieval_calls,
                "read_passes": report.read_passes,
                "closed_reason": report.closed_reason,
            },
        )
    return report
