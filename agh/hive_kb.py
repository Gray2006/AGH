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
import re
from collections.abc import Callable, Iterable, Sequence
from functools import lru_cache
from pathlib import Path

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
    for raw in p.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("{"):
            try:
                out.append(KnowledgeEntry.from_dict(json.loads(line)))
            except json.JSONDecodeError:
                # 坏行不当知识，也不静默丢——记成一条原文
                out.append(KnowledgeEntry(line))
        else:
            out.append(KnowledgeEntry(line))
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

    def query(self, question: str, *, limit: int = 3) -> tuple[str, ...]:
        """按查询找知识。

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
        return tuple(e.answer for _, _, e in scored[:limit])


class CachedSource:
    """包住一个源：命中缓存就不问上游，未命中则问并把结果落盘。

    缓存文件是 JSON Lines，可以直接当知识库审阅——
    「学到了什么」必须可复核。
    """

    def __init__(self, inner: object, cache_path: str | Path, *, name: str = "") -> None:
        self._inner = inner
        self._cache_path = Path(cache_path)
        self._name = name or f"cached:{getattr(inner, 'name', '?')}"
        self._hits = 0
        self._cache: dict[str, tuple[str, ...]] = {}
        for e in load_entries(self._cache_path):
            if e.source == "__miss__" or not e.answer:
                self._cache.setdefault(e.question, ())
                continue
            self._cache[e.question] = (*self._cache.get(e.question, ()), e.answer)

    @property
    def name(self) -> str:
        return self._name

    @property
    def hits(self) -> int:
        """缓存命中次数，用于观察重复检索有多少。"""
        return self._hits

    def query(self, question: str, *, limit: int = 3) -> tuple[str, ...]:
        if question in self._cache:
            self._hits += 1
            return self._cache[question][:limit]

        inner_query = getattr(self._inner, "query", None)
        result: tuple[str, ...] = ()
        if callable(inner_query):
            raw = inner_query(question, limit=limit)
            result = tuple(str(x) for x in raw)

        self._cache[question] = result
        self._append_cache(question, result)
        return result

    def _append_cache(self, question: str, answers: Sequence[str]) -> None:
        self._cache_path.parent.mkdir(parents=True, exist_ok=True)
        with self._cache_path.open("a", encoding="utf-8") as f:
            for a in answers:
                f.write(json.dumps({"q": question, "a": a, "src": self._name}, ensure_ascii=False) + "\n")
            if not answers:
                # 记录「查过但没有」，避免下次重复检索
                f.write(json.dumps({"q": question, "a": "", "src": "__miss__"}, ensure_ascii=False) + "\n")


__all__ = ["CachedSource", "FileSource", "KnowledgeEntry", "load_entries"]
