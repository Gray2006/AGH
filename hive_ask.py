"""换疑问来源：不是找「开放标记词」，而是找「新知识推翻了已有理解」。

## 原来错在哪

`_questions_from` 只在知识含「取决于/需要确认/尚未」这类标记词时生成疑问。
但真实检索到的知识**绝大多数是陈述句**——
「环形缓冲区写满后，刷盘协程池按段轮转」没有任何开放标记，
按原规则一条疑问都产生不了。

所以「学到知识 -> 产生疑问」这一步在实践中几乎不触发。

## 换什么

学习之所以产生疑问，不是因为知识本身含问号，
而是因为**新知识和已有材料之间有关系**：

1. **补上了缺口** —— 原缺口在知识里被回答了，那要问「答案和我原来的理解一致吗」
2. **出现新术语** —— 知识里有材料没提到的词，那要问「这是什么、为什么需要它」
3. **和已有说法冲突** —— 知识说 A，材料说 B，那要问哪个对
4. **知识里还有未定义的前提** —— 这些都值得追问

这里实现最可靠的两种：**新术语**（可字面检测）和**冲突**（同一主题不同表述）。

## 边界

- 新术语检测靠「材料里没出现过的 3+ 字名词」，会误判（切分器老毛病）。
- 冲突检测只能做到「同主题不同说法」，不理解语义对立。
- 所以产出的疑问仍需人判断。这个模块的作用是**给出值得查的方向**，
  不是给出正确答案。
"""

from __future__ import annotations

import re
from collections.abc import Sequence

from .hive_gap import background_sentences, split_sentences

_SENT_SPLIT = re.compile(r"[。；;！!？?\n]")
_CHUNK_SPLIT = re.compile(r"[，、,：:]")

STOP_TERMS = frozenset(
    {
        "取决于",
        "需要",
        "所以",
        "因此",
        "但是",
        "而且",
        "如果",
        "那么",
        "就是",
        "可以",
        "应该",
        "已经",
        "还是",
        "这样",
        "那样",
        "什么",
        "怎么",
        "为什么",
        "是否",
    }
)


def _chunks(text: str) -> list[str]:
    out: list[str] = []
    for s in _SENT_SPLIT.split(text):
        for c in _CHUNK_SPLIT.split(s):
            c = c.strip()
            if c:
                out.append(c)
    return out


def new_terms(material: str, knowledge: Sequence[str], *, min_len: int = 3) -> list[str]:
    """知识里有、材料里没有的术语。

    用「词出现在知识里但不在材料里」作判据。粗糙但可复核。
    """
    out: list[str] = []
    for k in knowledge:
        for c in _chunks(k):
            # 取 3~6 字的连续中文片段
            for n in range(min_len, min(len(c), 6) + 1):
                for i in range(len(c) - n + 1):
                    sub = c[i : i + n]
                    if not all("\u4e00" <= ch <= "\u9fff" for ch in sub):
                        continue
                    if sub in STOP_TERMS:
                        continue
                    if sub not in material and sub not in out:
                        out.append(sub)
    # 去掉被更长片段包含的（保留最长的那些）
    out.sort(key=len, reverse=True)
    kept: list[str] = []
    for t in out:
        if not any(t != k and t in k for k in kept):
            kept.append(t)
    return kept


def questions_from_gap(
    material: str,
    knowledge: Sequence[str],
    gaps: Sequence[str],
    *,
    limit: int = 4,
) -> tuple[str, ...]:
    """新知识 -> 值得追问的方向。

    三种来源，按可靠性排序：
    1. 缺口被补上 -> 问答案和原理解是否一致
    2. 出现新术语  -> 问它是什么、为什么需要
    3. 知识含开放词 -> 直接转成疑问
    """
    out: list[str] = []
    openers = ("取决于", "尚未", "不确定", "待定", "需要确认", "视情况")

    # 1. 缺口被补上
    for g in gaps:
        for k in knowledge:
            if g and g in k:
                out.append(f"{k[:24]} —— 这和我原先关于「{g}」的理解一致吗")
                break

    # 2. 新术语
    bg = background_sentences(material)
    mech = "。".join(s for s in split_sentences(material) if s not in bg)
    for t in new_terms(mech, knowledge)[: limit]:
        if any(t in q for q in out):
            continue
        out.append(f"「{t}」在材料里没出现，它是不是关键的一环")

    # 3. 开放词
    for k in knowledge:
        if any(o in k for o in openers):
            q = f"{k[:24]} —— 这一点还没定，具体怎么定"
            if q not in out:
                out.append(q)

    return tuple(out[:limit])


__all__ = ["STOP_TERMS", "new_terms", "questions_from_gap"]
