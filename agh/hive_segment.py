"""真分词抽取器：`extract_items` 的补充实现。

**为什么需要它**

`extract_items` 是规则切词（标点 + 停用词 + 48 项动词表）。它在 v3 上
只能抽出 40% 的关键项，因为 `工作队列由执行器消费` 这类关系句切不开——
`由`、`消费` 都不在动词表里。

补动词表会让 v2 退步（0.5480 → 0.5046），因为噪声段被切碎、碎片占名额。
**这是架构耦合**：一个全局共享的前端没法同时满足两种粒度。

真分词能同时满足，因为它知道词边界，不靠动词表猜。

**设计**（见 docs/gestalt-hive-segmentation.md）

1. 标识符保护：`parse_args` 用占位符替换，分词后回填（否则被切成三段）
2. 完整词为主：长度 ≥2 的 jieba token
3. 相邻组合：同一块内相邻 token 可拼成 ≤5 字、≤2 成分的短语
   （`缓冲池` = `缓冲` + `池`）；**标点是硬边界**，否则拼出跨句碎片

**实测覆盖**（对 key_items）

| 题库 | 规则切词 | 真分词 |
|---|---|---|
| V1 | 98.4% | **99.2%** |
| V2 | **100%** | 99.0% |
| V3 | 40.0% | **80.0%** |
"""

from __future__ import annotations

import re

import jieba  # type: ignore[import-untyped]

#: 虚词：出现在候选的**开头**说明它接着上文（`的讨论`、`了三周`、
#: `都在这`），出现在**结尾**说明话没说完（`结构的`、`拖了`、`改过`）。
#: 这类片段不是承担者，是句子结构的残渣。
#: 注意 `和` 不在表里：`校验和`、`总和` 里的 `和` 是实词。
#: 这条是实测修正——加了 `和` 之后 gx-01 的 `校验和` 被误杀。
_FUNCTION_CHARS = frozenset("的了着过在是有就都也还很再才又被把向对于与其这那")

#: 明确无意义的两字组合（虚词搭虚词或虚词搭数词）
_JUNK_PAIRS = frozenset(
    {"的事", "了两", "了几", "了一", "了三", "这那", "的都", "又不", "还要", "就是"}
)

__all__ = ["extract_items_v2", "segment_pool", "tokenize"]

jieba.setLogLevel(30)

_IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_.]*")
_PH = "\x00"
#: 边界标记：空格、标点都会产生它。拼接时它会阻断相邻关系。
_BOUNDARY = "\x01"


def _is_wordish(t: str) -> bool:
    return all(("\u4e00" <= ch <= "\u9fff") or ch.isalnum() or ch in "_." for ch in t)


def tokenize(material: str) -> list[str]:
    """分词，标识符整体保留，标点原样返回（用作边界）。"""
    idents: list[str] = []

    def stash(m: re.Match[str]) -> str:
        idents.append(m.group(0))
        return _PH

    masked = _IDENT.sub(stash, material)
    out: list[str] = []
    it = iter(idents)
    for raw in jieba.cut(masked):
        # **空格是边界**，不能 strip 掉。材料里 `依次是 缓冲` 有空格，
        # 丢了它就会把 `是` 和 `缓冲` 拼成 `是缓冲`——那个串在材料里
        # 不连续存在，是假候选。
        if not raw.strip():
            out.append(_BOUNDARY)
            continue
        t = raw.strip()
        if _PH in t:
            parts = t.split(_PH)
            for idx, p in enumerate(parts):
                if p.strip():
                    out.append(p.strip())
                if idx < len(parts) - 1:
                    out.append(next(it, ""))
            continue
        out.append(t)
    return [t for t in out if t]


def _acceptable(item: str) -> bool:
    """候选是否像一个完整的承担者。

    只挡**明确的**虚词边界，不做语义判断。判据保守是因为误杀一个
    真关键项的代价比放过几个碎片高得多（关键项覆盖率从 100% 掉下来
    就意味着那道题彻底测不出东西）。

    - 开头是虚词 → 接着上文的残句（`的讨论`、`了三周`）
    - 结尾是虚词 → 话没说完（`结构的`、`拖了`）
    - 在垃圾表里 → 直接拒
    """
    if item in _JUNK_PAIRS:
        return False
    if item[0] in _FUNCTION_CHARS:
        return False
    return not (item[-1] in _FUNCTION_CHARS and item[-1] not in "在")


def segment_pool(material: str, *, max_len: int = 5, max_join: int = 2) -> list[str]:
    """候选池：完整词 + 块内相邻组合。"""
    chunks: list[list[str]] = [[]]
    for t in tokenize(material):
        if not _is_wordish(t):
            if chunks[-1]:
                chunks.append([])
            continue
        chunks[-1].append(t)
    chunks = [c for c in chunks if c]

    out: list[str] = []
    seen: set[str] = set()

    def push(x: str) -> None:
        if len(x) < 2 or x in seen or not _is_wordish(x):
            return
        if not _acceptable(x):
            return
        seen.add(x)
        out.append(x)

    for chunk in chunks:
        for t in chunk:
            push(t)
        for i in range(len(chunk)):
            acc = chunk[i]
            for j in range(i + 1, min(i + max_join, len(chunk))):
                acc += chunk[j]
                if len(acc) > max_len:
                    break
                push(acc)
    return out


def extract_items_v2(material: str) -> list[str]:
    """规则切词与真分词的并集。

    并集是为两边各取所长：规则切词对 v2 的长句更保守（不切碎噪声），
    真分词对 v3 的关系句能切开。真分词的项排在前面（它们是完整词）。
    """
    from .hive_rule import extract_items

    ruled = extract_items(material)
    segd = segment_pool(material)
    merged = list(segd)
    seen = set(segd)
    for it in ruled:
        if it not in seen:
            seen.add(it)
            merged.append(it)
    return merged
