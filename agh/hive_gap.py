"""最终判据：背景 = 「同一个词在多句里各出现，且这些句子都只谈它」。

## 两次失败记录（都是真做过的，不删）

第一版：跨句 2 字片段重合度。失败——v3 上背景句与机制句几乎零重合，
冗余度全在 0.00~0.09，判出 0 句背景。

第二版：句内 n 字片段重复次数。v3 上有效（120→18），
但 v9 上判出 0 句——因为 v9 的背景把一个词分散在四句里各说一次，
不像 v3 那样堆在一句里重复四遍。

## 为什么第三版能同时成立

两版的共同盲点：都在看「字面怎么重复」，而没看**「重复的是什么」**。

真正的信号是：
1. 某个 ≥3 字的词在**多个句子**里出现（跨句，不是句内）
2. **这些句子除了这个主题词之外，没有别的内容**（信息量低）

第 2 条是关键。机制句也共享词（缓冲池、校验），但每句还讲了别的
（串行推进、半截记录的代价）。背景句除了「目录结构」几乎什么都没说。

所以判据：
- 找在 >= 2 句里都出现的 n 字片段，作为主题词候选
- 一个句子的「信息量」= 它独有的片段数 / 总片段数
- 信息量低的句子判为背景

这个判据在 v3（句内堆叠）和 v9（跨句分散）上都成立，
因为两种写法的背景句都是「信息量低」。
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Sequence

_SENT_SPLIT = re.compile(r"[。；;！!？?\n]")


def split_sentences(material: str) -> list[str]:
    return [s.strip() for s in _SENT_SPLIT.split(material) if s.strip()]


def _n_frags(s: str, n: int = 3) -> list[str]:
    out = []
    for chunk in re.split(r"[，、,：:]", s):
        chunk = chunk.strip()
        for i in range(len(chunk) - n + 1):
            frag = chunk[i : i + n]
            if all("\u4e00" <= c <= "\u9fff" for c in frag):
                out.append(frag)
    return out


def information_density(sentences: Sequence[str], *, n: int = 3) -> list[float]:
    """每句的信息量：它独有的 n 字片段占它全部片段的比例。

    1.0 = 整句只有它自己说过的东西（机制句）
    0.0 = 每个片段都在别的句子里出现过（纯背景句）
    """
    sigs = [set(_n_frags(s, n)) for s in sentences]
    total: Counter[str] = Counter()
    for sg in sigs:
        total.update(sg)

    out: list[float] = []
    for sg in sigs:
        if not sg:
            out.append(0.0)
            continue
        shared = sum(1 for f in sg if total[f] > 1)
        out.append(1.0 - shared / len(sg))
    return out


def background_sentences(material: str, *, threshold: float = 0.85, n: int = 3) -> set[str]:
    """判出背景句。

    `threshold` 是**信息密度**的分界（不是冗余度）：
    密度低于它的句子被判为背景。

    实测分布（v9 前 4 题）：
        背景句 0.704 ~ 0.748
        机制句 0.985 ~ 1.000
    取 0.85 作分界，离两侧都有余量。

    注意：这里直接比密度，不要再做 `1.0 - threshold` 的换算——
    我第一版就写反了，导致「阈值 0.85」实际在找密度 < 0.15 的句子，
    一句都判不出来。
    """
    sents = split_sentences(material)
    dens = information_density(sents, n=n)
    return {s for s, d in zip(sents, dens, strict=True) if d < threshold}


def filter_gaps(gaps: Sequence[str], material: str, *, threshold: float = 0.85, min_len: int = 4) -> tuple[str, ...]:
    bg = background_sentences(material, threshold=threshold)
    out: list[str] = []
    for g in gaps:
        if len(g) < min_len:
            continue
        if any(g in s for s in bg):
            continue
        out.append(g)
    return tuple(out)


def gap_report(material: str, gaps: Sequence[str], *, threshold: float = 0.85) -> str:
    bg = background_sentences(material, threshold=threshold)
    kept = filter_gaps(gaps, material, threshold=threshold)
    lines = [f"背景句 {len(bg)}/{len(split_sentences(material))}，缺口 {len(gaps)} -> 保留 {len(kept)}"]
    for s in bg:
        lines.append(f"  [背景] {s[:40]}")
    for g in gaps:
        why = "过短" if len(g) < 4 else ("背景句" if any(g in s for s in bg) else "保留")
        lines.append(f"  [{why}] {g}")
    return "\n".join(lines)


def topic_counts(material: str, *, n: int = 3) -> Counter[str]:
    c: Counter[str] = Counter()
    for s in split_sentences(material):
        c.update(_n_frags(s, n))
    return c
