"""真实知识源：从磁盘上的知识库读，先查缓存再落盘。

## 为什么需要这个

`agh/hive_learn.py` 的学习回路至今只跑过 `DictSource`（玩具字典）和 `NullSource`。
**从没用真实外部知识跑过端到端。** 那么「靠主动学习外部知识推动迭代」这个论点
实际上从未被检验过——只验证了回路能转，没验证学到的东西有没有用。

这个模块提供两个真实现：

- `FileSource`：从 JSON 或纯文本知识库读条目，按关键词匹配。
  用途：把外部检索（人/工具/LLM）取来的知识落盘，再喂给回路。
- `CachedSource`：包住任意源，命中缓存就用缓存，未命中才去问上游并落盘。
  用途：避免重复检索同一个问题。

## 格式约定

知识库是 JSON Lines（每行一个对象），或纯文本（每行一条）：

    {"q": "问题或主题", "a": "答案或知识陈述", "src": "来源"}
    纯文本知识条目

`q` 只是人读的标签，检索按 `a` 的关键词匹配。

## 边界

这里**不做网络请求**。检索由外部（人或工具）完成并写入知识库。
理由：知识源应当是可审计的文件，而不是隐藏的网络调用——
否则「学到了什么」无法复核，这在这个项目里是致命缺陷
（已经因为无法复核踩过五次泄漏坑）。

如果要把它接到某个检索 API，写一个 `KnowledgeSource` 实现即可，
协议只有 `name` 和 `query` 两个成员。
"""

from __future__ import annotations

import json
import math
import re
import time
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass
from functools import lru_cache
from itertools import islice
from pathlib import Path

from .hive_evidence import EvidenceCandidate

_TOKEN_SPLIT = re.compile(r"[，。？、；：\s]+")

_STOP_CHARS = set("的了着过吗呢吧啊在是有和与或就才都也很更最不那么这那些个什么怎哪谁为以对")
"""问句里的功能字。它们不携带检索信息，却会让关键词永远匹配不上。"""


def _keywords(question: str, *, min_len: int = 2, max_terms: int = 12) -> list[str]:
    """从问句里取检索关键词。

    ## 修过一个让检索完全失效的缺陷

    原实现只按标点切分，然后整段当关键词。而中文问句经常没有标点：

        「校验拦截点失败记录去哪」 -> 关键词 = 整个句子
        结果：任何知识条目的命中分数都是 0，检索永远返回空。

    实测 4 个问题里 3 个分数全为 0。这不是「知识库里没有」，
    是**检索器根本没在检索**。

    现在的做法：
    1. 按标点切成片段
    2. 对每个片段再去掉功能字，取 2~6 字的连续中文串作候选词
    3. 去重，保留靠前的若干个

    仍然是字面匹配，不理解语义。但至少能匹配上。
    """
    out: list[str] = []
    for frag in _TOKEN_SPLIT.split(question):
        frag = frag.strip()
        if len(frag) < min_len:
            continue
        # 整段也留一个（对付「旧段回收」这类本身就是词的问法），
        # 但如果整段几乎全是功能字，留着只会污染匹配。
        if frag not in out and sum(1 for c in frag if c in _STOP_CHARS) < max(1, len(frag) // 2):
            out.append(frag)
        # 再取连续的无功能字片段
        for n in (5, 4, 3, 2):
            for i in range(len(frag) - n + 1):
                sub = frag[i : i + n]
                if not all("\u4e00" <= c <= "\u9fff" for c in sub):
                    continue
                if sum(1 for c in sub if c in _STOP_CHARS) >= max(1, n // 2):
                    continue
                if sub not in out:
                    out.append(sub)
                if len(out) >= max_terms:
                    return out
    return out


def _match_score(text: str, keys: Sequence[str]) -> int:
    """关键词在文本里的命中次数。

    这是旧的字面判据，保留给不支持分词的场合。
    """
    return sum(1 for k in keys if k in text)


class KnowledgeEntry:
    """一条知识。"""

    __slots__ = ("answer", "question", "source")

    def __init__(self, answer: str, *, question: str = "", source: str = "") -> None:
        self.answer = answer
        self.question = question
        self.source = source

    def __repr__(self) -> str:
        return f"KnowledgeEntry({self.answer[:30]!r}, src={self.source!r})"

    def to_dict(self) -> dict[str, str]:
        return {"q": self.question, "a": self.answer, "src": self.source}

    @classmethod
    def from_dict(cls, d: dict[str, str]) -> KnowledgeEntry:
        return cls(str(d.get("a", "")), question=str(d.get("q", "")), source=str(d.get("src", "")))


def load_entries(path: str | Path) -> list[KnowledgeEntry]:
    """读知识库。支持 JSON Lines 与纯文本。"""
    p = Path(path)
    if not p.exists():
        return []
    out: list[KnowledgeEntry] = []
    batches: dict[tuple[str, str], _CacheBatch] = {}
    for raw in p.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("{"):
            try:
                payload = json.loads(line)
                if payload.get("cache_version") == 2:
                    # The cache is also a readable KB, but only its current
                    # batches are searchable. Old snapshots remain on disk
                    # for explicit inspection, not silent reintroduction.
                    decoded = _decode_cache_batch(payload)
                    if decoded is not None:
                        owner, question, batch = decoded
                        batches[(owner, question)] = batch
                else:
                    out.append(KnowledgeEntry.from_dict(payload))
            except json.JSONDecodeError:
                # Never interpret a partial cache append as knowledge.
                if not line.startswith('{"cache_version"'):
                    out.append(KnowledgeEntry(line))
        else:
            out.append(KnowledgeEntry(line))
    if batches:
        out = [e for e in out if (e.source, e.question) not in batches]
        for (owner, question), batch in batches.items():
            out.extend(KnowledgeEntry(answer, question=question, source=owner) for answer in batch.answers if answer)
    return out


def _overlap_score(text: str, question: str) -> int:
    """按**词重叠**打分，而不是整串字面包含。

    ## 为什么必须换

    系统产出的缺口和真实知识用词经常不一致：

        缺口「缓存写满」  vs  知识「缓冲区已满时覆盖最旧数据」
        缺口「重放」      vs  知识「通过重试等手段重新处理」

    字面 `in` 判断在这两种情况下**结构性落空**——
    实测 8 个真实缺口形态里有 4 个查不到任何东西，但知识库里明明有对应内容。

    ## 为什么也不能只用词重叠

    试过只按 jieba 词重叠，仍然落空。实测分词：

        问「缓存写满」 -> ['缓存', '写满']
        知识          -> [... '缓冲区', '已满' ...]

    `写满` 和 `已满` 是两个不同的词，一个共同词都没有。
    `重放` 被切成 `['重', '放']`，知识里是 `重试`，同样不重叠。

    所以词和单字都用：共同词权重 2，共同单字权重 1
    （单字是弱信号但能救上「满」「重」这类关键语素）。
    只有单字重叠时要求至少 2 个字，降低误中。

    ## 边界

    这仍是字面层匹配，不理解同义。
    `缓存` 和 `缓冲区` 靠共同语素「满」才勉强搭上，是启发式不是理解。
    `重放`/`重试` 靠「重」搭上，但也会让含「重」的无关内容误中——
    所以单字权重低，只作加分项。真正的同义要词向量或 LLM，当前没有。
    """
    if not question:
        return 0
    try:
        import jieba

        _cut = jieba.cut
    except ImportError:  # pragma: no cover
        return _match_score(text, _keywords(question))

    q_words, q_chars = _units(question, _cut)
    t_words, t_chars = _units(text, _cut)
    if not q_words and not q_chars:
        return _match_score(text, _keywords(question))
    return _score_units((q_words, q_chars), (t_words, t_chars))


def _units(s: str, cut: Callable[[str], Iterable[str]]) -> tuple[frozenset[str], frozenset[str]]:
    words: set[str] = set()
    chars: set[str] = set()
    for w in cut(s):
        w = w.strip()
        if not w or not all("\u4e00" <= c <= "\u9fff" or c.isalnum() for c in w):
            continue
        (words if len(w) >= 2 else chars).add(w)
    return frozenset(words), frozenset(chars)


def _score_units(a, b) -> int:
    score = 2 * len(a[0] & b[0]) + len(a[1] & b[1])
    return 0 if score == 1 else score


class FileSource:
    """从磁盘知识库读条目。"""

    def __init__(
        self,
        path: str | Path,
        *,
        name: str = "file",
        synonyms: object | None = None,
    ) -> None:
        """`synonyms` 传 `hive_synonym.SynonymMap` 可启用同义扩展。

        默认 `None` 表示不做同义扩展——保持纯字面行为，不让人误以为
        「查不到就是知识库里没有」。启用与否是显式选择。
        """
        self._path = Path(path)
        self._name = name
        self._entries = load_entries(self._path)
        self._synonyms = synonyms
        # Per-source bounded cache: repeated queries must not tokenize the
        # same entry again, but neither retain unbounded private material.
        self._answer_units = lru_cache(maxsize=2048)(_units)

    @property
    def name(self) -> str:
        return self._name

    @property
    def size(self) -> int:
        return len(self._entries)

    def reload(self) -> None:
        self._entries = load_entries(self._path)
        self._answer_units.cache_clear()

    def _ranked(self, question: str, *, limit: int = 3) -> tuple[KnowledgeEntry, ...]:
        """按查询给知识条目排序（保留来源元数据）。

        启用 `synonyms` 时会把查询展开成一组等价说法，每条分别打分取最大。
        这样「缓存写满」能匹配到知识里的「缓冲区已满」——
        这在纯字面匹配下是结构性落空的（实测 6/10 vs 6/10，一个没多）。
        """
        if type(limit) is not int or limit < 0:
            raise ValueError("limit 必须是非负整数")
        if not limit:
            return ()
        variants: tuple[str, ...] = (question,)
        expand = getattr(self._synonyms, "expand", None)
        if callable(expand):
            expanded = expand(question)
            if expanded:
                variants = tuple(expanded)
        try:
            import jieba

            cut = jieba.cut
        except ImportError:  # pragma: no cover
            cut = None
        # Precompute query keywords and segmentation once per variant.
        queries = [(_keywords(v), _units(v, cut) if cut and v else None, bool(v)) for v in variants]
        scored = []
        for i, e in enumerate(self._entries):
            best = 0
            for keys, q_units, nonempty in queries:
                literal = _match_score(e.answer, keys) if keys else 0
                if not nonempty:
                    overlap = 0
                elif q_units is None or not any(q_units):
                    overlap = literal
                else:
                    assert cut is not None
                    overlap = _score_units(q_units, self._answer_units(e.answer, cut))
                best = max(best, overlap + literal)
            if best > 0:
                scored.append((best, i, e))
        # Exactly the original deterministic ranking, including ties.
        scored.sort(key=lambda x: (-x[0], x[1]))
        return tuple(e for _, _, e in scored[:limit])

    def query(self, question: str, *, limit: int = 3) -> tuple[str, ...]:
        return tuple(entry.answer for entry in self._ranked(question, limit=limit))


class FileEvidenceSource(FileSource):
    """Opt-in rich adapter; recorded source labels are unverified assertions.

    Each file entry offers its actual answer and source reference, without
    inventing a URL or grouping unrelated claims. A caller-supplied evidence
    verifier is still required by the learning loop before admission.
    """

    def query_evidence(self, question: str, *, limit: int = 3) -> tuple[EvidenceCandidate, ...]:
        return tuple(
            EvidenceCandidate(text=entry.answer, source_ref=entry.source, evidence_text=entry.answer)
            for entry in self._ranked(question, limit=limit)
        )


@dataclass(frozen=True)
class _CacheBatch:
    answers: tuple[str, ...]
    limit: int
    cached_at: float | None


def _finite_timestamp(value: object) -> bool:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    try:
        return math.isfinite(value)
    except OverflowError:
        return False


def _decode_cache_batch(data: dict) -> tuple[str, str, _CacheBatch] | None:
    answers, limit, stamp = data.get("answers"), data.get("limit"), data.get("cached_at")
    owner, question = data.get("owner"), data.get("q")
    if (
        not isinstance(owner, str)
        or not isinstance(question, str)
        or not isinstance(answers, list)
        or not all(isinstance(a, str) for a in answers)
        or type(limit) is not int
        or limit <= 0
        or len(answers) > limit
        or not _finite_timestamp(stamp)
        or data.get("src") != (owner if answers else "__miss__")
    ):
        return None
    return owner, question, _CacheBatch(tuple(answers), limit, float(stamp))


class CachedSource:
    """Persistent text-only cache of bounded retrieval batches.

    A batch is a snapshot for its requested limit. It may serve a smaller
    request from its prefix; a larger request queries the source, even if
    the earlier batch was empty or returned fewer items than requested.
    Zero-limit calls never query or poison the cache.

    Version-2 JSONL stores one complete batch per line (question, answers,
    owner/source, requested limit and retrieval time). The previous row-per-
    answer format is readable: positive legacy rows can satisfy only the
    number actually stored; old miss markers have unknown requested limits
    and must be rechecked. Use a dedicated cache path or name for each source.
    Optional TTL and `refresh=True` recheck rather than delete historical
    disk records. This cache stores exactly the raw query/answer text that
    callers explicitly chose to persist, not verified knowledge.
    """

    def __init__(
        self,
        inner: object,
        cache_path: str | Path,
        *,
        name: str = "",
        ttl_seconds: float | None = None,
        clock: Callable[[], float] | None = None,
    ) -> None:
        if ttl_seconds is not None and (not _finite_timestamp(ttl_seconds) or ttl_seconds < 0):
            raise ValueError("ttl_seconds must be a finite non-negative duration or None")
        self._inner = inner
        self._cache_path = Path(cache_path)
        self._name = name or f"cached:{getattr(inner, 'name', '?')}"
        self._ttl = ttl_seconds
        self._clock = clock or time.time
        self._hits = 0
        self._cache: dict[str, _CacheBatch] = {}
        if self._cache_path.exists():
            self._load_cache()

    def _load_cache(self) -> None:
        legacy: dict[str, list[str]] = {}
        batches: dict[str, _CacheBatch] = {}
        for line in self._cache_path.read_text(encoding="utf-8").splitlines():
            try:
                data = json.loads(line)
            except json.JSONDecodeError:
                continue
            if not isinstance(data, dict) or not isinstance(data.get("q"), str):
                continue
            question = data["q"]
            if data.get("cache_version") == 2:
                decoded = _decode_cache_batch(data)
                if decoded is not None:
                    owner, question, batch = decoded
                    if owner == self._name:
                        batches[question] = batch
            elif self._ttl is None and data.get("src") == self._name:
                answer = data.get("a")
                if isinstance(answer, str) and answer:
                    previous = legacy.setdefault(question, [])
                    if answer not in previous:
                        previous.append(answer)
        for question, answers in legacy.items():
            self._cache[question] = _CacheBatch(tuple(answers), len(answers), None)
        # A current-format batch supersedes legacy rows, including an explicit miss.
        self._cache.update(batches)

    @property
    def name(self) -> str:
        return self._name

    @property
    def hits(self) -> int:
        """缓存命中次数，用于观察重复检索有多少。"""
        return self._hits

    def query(self, question: str, *, limit: int = 3, refresh: bool = False) -> tuple[str, ...]:
        if type(limit) is not int or limit < 0:
            raise ValueError("limit 必须是非负整数")
        if not limit:
            return ()
        batch = self._cache.get(question)
        if (
            not refresh
            and batch
            and batch.limit >= limit
            and (
                self._ttl is None or (batch.cached_at is not None and 0 <= self._clock() - batch.cached_at < self._ttl)
            )
        ):
            self._hits += 1
            return batch.answers[:limit]

        inner_query = getattr(self._inner, "query", None)
        if not callable(inner_query):
            raise TypeError("cached source must implement query")
        raw = inner_query(question, limit=limit)
        if isinstance(raw, str):
            raise TypeError("knowledge source must return a sequence, not a single string")
        result = tuple(islice(raw, limit))
        if not all(isinstance(a, str) for a in result):
            raise TypeError("knowledge source must return strings")
        batch = _CacheBatch(result, limit, self._clock())
        self._append_cache(question, batch)
        self._cache[question] = batch
        return result

    def _append_cache(self, question: str, batch: _CacheBatch) -> None:
        self._cache_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "cache_version": 2,
            "q": question,
            "answers": list(batch.answers),
            "src": self._name if batch.answers else "__miss__",
            "owner": self._name,
            "limit": batch.limit,
            "cached_at": batch.cached_at,
        }
        with self._cache_path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(payload, ensure_ascii=False) + "\n")


__all__ = ["CachedSource", "FileEvidenceSource", "FileSource", "KnowledgeEntry", "load_entries"]
