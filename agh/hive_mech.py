"""机制缺口：材料给了零件，但没给零件之间的关系。

## 为什么不是「断链」

试过用 `ChainGraph` 的断链当缺口信号，**不可行**：
建链器只认「A、B、C 三者串行推进」的顿号列举句式。
v3 的机制句恰好全是这个模板（30/30 建出可用链），
v9 的机制句是散文（12 题只有 2 题建得出边，5 题是零边死图）。
**在散文上没有链可断。**

## 换的信号

真缺口不是「哪件事没办完」，是**「零件有了，关系缺了」**。

看 v9 gs-02 的机制段：

    限流的骨架是令牌桶结构 / 预热爬坡期 / 拒绝计数窗 / 降级开关闸 / 回补速率表

材料给了 5 个机制零件，但谁先谁后、谁依赖谁，一个字没写。
这才是缺口。

对比 gs-01：

    写入链路上依次是环形缓冲区、刷盘协程池、旧段回收器，三者串行推进

这里有「依次」「串行推进」，零件之间的关系是写清楚的。
实测密度 0.56，而 gs-02 是 0.00。

## 信号定义

- **零件**：出现在机制句（非背景句）里的项，长度 >= 3
- **关系**：同一句里出现 >= 2 个零件，且有顺序/因果连接词
- **密度** = 关系数 / 零件数。密度低 = 缺口

这个信号不依赖顿号句式，所以在散文上也成立。

## 边界

- 只做字面共现，不理解语义。密度低也可能只是「材料写得散」，
  不等于「系统能自己提出该问什么」。
- 会被背景噪声污染（背景项也会被当零件）。调用方应先过滤背景句。
"""

from __future__ import annotations

from dataclasses import dataclass

from .hive_gap import background_sentences, split_sentences
from .hive_rule import extract_items

ORDER_WORDS = (
    "依次",
    "然后",
    "之后",
    "接着",
    "才",
    "推进",
    "串行",
    "先",
    "再",
    "→",
    "->",
    "最后",
)
"""表示「零件之间有先后关系」的连接词。"""

MIN_PART_LEN = 3
"""零件最短长度。2 字词几乎都是通用词，不构成机制零件。"""


@dataclass(frozen=True)
class MechanismGap:
    """一份材料的机制完整度。"""

    parts: tuple[str, ...]
    """机制段里的零件。"""

    relations: tuple[tuple[str, str], ...]
    """零件之间已交代的关系（同句共现 + 有序词）。"""

    orphans: tuple[str, ...]
    """既没进任何关系的零件。这些就是「缺的那一环」的候选。"""

    @property
    def density(self) -> float:
        """关系密度 = 关系数 / 零件数。低表示「有零件无关系」。"""
        return len(self.relations) / max(1, len(self.parts))

    @property
    def is_gappy(self) -> bool:
        """是不是一个「零件多但关系少」的材料。"""
        return len(self.parts) >= 4 and self.density < 0.25

    def questions(self, *, limit: int = 4) -> tuple[str, ...]:
        """把缺口表述成疑问。

        刻意保守：机械层没有语言理解能力，硬造问句只会得到假问题。
        这里只做「把孤立零件两两配对」这一件事，问它们怎么协同。
        """
        out: list[str] = []
        o = list(self.orphans)
        for i in range(0, min(len(o) - 1, limit * 2), 2):
            a, b = o[i], o[i + 1]
            out.append(f"{a} 和 {b} 之间怎么衔接")
            if len(out) >= limit:
                break
        if not out and len(o) == 1:
            out.append(f"{o[0]} 在链路里接在哪一环")
        return tuple(out)


def mechanism_gap(material: str, *, min_part_len: int = MIN_PART_LEN) -> MechanismGap:
    """抽出机制零件与它们之间的关系。

    背景句先剔除——否则「目录结构改」「吵一次」这类噪声会被当成零件。
    """
    bg = background_sentences(material)
    mech_sents = [s for s in split_sentences(material) if s not in bg]
    mech_text = "。".join(mech_sents)

    parts: list[str] = []
    for it in extract_items(mech_text):
        if len(it) >= min_part_len and it not in parts:
            parts.append(it)

    rels: list[tuple[str, str]] = []
    for s in mech_sents:
        present = [p for p in parts if p in s]
        if len(present) >= 2 and any(w in s for w in ORDER_WORDS):
            rels.extend((present[i], present[i + 1]) for i in range(len(present) - 1))

    covered = {x for e in rels for x in e}
    orphans = tuple(p for p in parts if p not in covered)
    return MechanismGap(parts=tuple(parts), relations=tuple(rels), orphans=orphans)


__all__ = ["ORDER_WORDS", "MechanismGap", "mechanism_gap"]
