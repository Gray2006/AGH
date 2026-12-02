"""第二个「真会干活」的视角：时序/因果方向。

**为什么必须换运算**

v2 的结论很硬：六格合并 0.548，链视角单独 0.9125。
三个弱视角（proximity / continuity / figure-ground）报出的**是完全相同的
一批噪声**——因为它们做了同一种运算（按频次/位置排序取前 N）。
合并时各占一个名额，等于给同一个错误三倍票权。

所以下一步不是调权重（最好也只到 0.55），而是造一个**运算不同**的视角。

**这个视角做什么**

给定材料里的一条链，回答「**谁必须先发生**」——不是「谁重要」，
而是「如果换顺序，这件事还能不能跑」。

它与 chain 的差别：
- chain 抽主干路径（图上的最长路径）
- order 判定**因果不可交换性**：A 之后才有 B，交换就崩

实测线索：材料里同时出现「先/才/之后/一旦…就…/必须等」这类**强制先后**
标记时，该句两端的项构成一条不可交换边。这条边与「频次」无关，
也与「图上的最长路径」无关——一条边就够，不要路径。

**判据不靠统计**：`先备份再删` 里的顺序是语法给的，不是重复给的。
"""

from __future__ import annotations

import re
from collections.abc import Sequence

from .hive_chain import is_atomic

__all__ = ["HARD_ORDER", "order_edges", "order_items"]

#: 强制先后标记：出现这些词时，两侧的项构成不可交换关系。
#: 只收**语义上不可换序**的，不收「然后」「接着」（那只是叙述顺序）。
HARD_ORDER = (
    "之前必须",
    "必须先",
    "先",
    "才能",
    "之后才能",
    "一旦",
    "才允许",
    "必须等",
    "等",
    "然后才",
    "再",
    "否则",
)

#: 句子切分
_SENT = re.compile(r"[。；;！!？?\n]+")

#: 项边界（与 hive_rule 保持一致的粗粒度）
_ITEM_CHARS = re.compile(r"[\u4e00-\u9fffA-Za-z_][\u4e00-\u9fffA-Za-z0-9_.]*")


def _sentences(material: str) -> list[str]:
    return [s.strip() for s in _SENT.split(material) if s.strip()]


def order_edges(material: str, items: Sequence[str]) -> list[tuple[str, str]]:
    """抽出「必须先于」的有向边。

    只在**同一句**且句中出现强制先后标记时建边，且要求两项分别落在
    该标记的两侧——这样它抓的是语法关系，不是共现频次。
    """
    edges: list[tuple[str, str]] = []
    known = [i for i in items if i in material]
    if len(known) < 2:
        return edges

    for sent in _sentences(material):
        present = [i for i in known if i in sent]
        if len(present) < 2:
            continue
        present.sort(key=lambda i: sent.find(i))

        for marker in HARD_ORDER:
            pos = sent.find(marker)
            if pos < 0:
                continue
            left = [i for i in present if sent.find(i) < pos]
            right = [i for i in present if sent.find(i) > pos]
            if not left or not right:
                continue
            # 强制先后：左必须先于右
            edges.append((left[-1], right[0]))
            break  # 一句只取第一个标记，避免重复计边

    # 去重保序
    seen: set[tuple[str, str]] = set()
    out: list[tuple[str, str]] = []
    for e in edges:
        if e not in seen and e[0] != e[1]:
            seen.add(e)
            out.append(e)
    return out


def order_items(material: str, items: Sequence[str]) -> tuple[list[str], list[str]]:
    """报出「强制先后」这条约束涉及的全部项：端点 + 约束对象。

    **为什么不能只报边的两端**（v3 第一次跑出来的错误）：

    `段文件合并之前必须先校验校验和，校验通过才能删除旧段`——
    这条边的端点是 `段文件` 和 `校验和`，但真正承载「这一步不能省」
    的信息是 **`校验和`** 本身。而 v3 的题目里，关键项常常是
    「约束名」而不是边端点：`死锁`、`漏行`、`半截数据`、`丢更新`。

    只报端点时，order 视角在 v3 上抓到 **0** 个关键项。
    这是一次实效的失败，不是参数没调好。

    所以判定规则改成：**同一句里、出现在强制先后标记附近的所有项**
    都算这条约束的参与者。附近 = 该句内，且不是噪声段。
    """
    edges = order_edges(material, items)
    chosen: list[str] = []

    # 端点：不可交换关系的两端（同样只留原子项）
    for a, b in edges:
        if a not in chosen and is_atomic(a):
            chosen.append(a)
        if b not in chosen and is_atomic(b):
            chosen.append(b)

    # 约束句里的其余项：它们是这条约束的宾语/后果，同样承载「不能省这一步」
    for sent in _sentences(material):
        if not any(m in sent for m in HARD_ORDER):
            continue
        for item in items:
            if item in sent and item not in chosen and is_atomic(item):
                chosen.append(item)

    ground = [i for i in items if i not in chosen]
    return chosen, ground


if __name__ == "__main__":
    # 自测：一个带强制先后的句子
    mat = "发布前必须先备份，备份完成才能删旧数据。配色的事讨论了很多次。"
    items = ["备份", "旧数据", "发布", "配色"]
    print("edges:", order_edges(mat, items))
    print("figure:", order_items(mat, items)[0])
