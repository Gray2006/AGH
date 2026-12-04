"""语义簇：把「同一噪声源的变体」收成一个候选。

## 为什么需要

v5.22.0 定位到的缺陷，证据是 gx-01：

    关键项:    ('缓冲池', '刷盘线程', '旧段', '校验')
    foreground: ['目录结构改', '链路上依次', '目录结构', '两版', '缓冲池', '目录结构评审']

6 个名额里 4 个被 `目录结构` 的不同碎片占掉，只 1 个命中关键项。

机制：背景段把「目录结构」说了四遍，切分器从不同句子里切出
`目录结构`、`目录结构改`、`目录结构评审` 等变体。
关键项只说一次，只切出一两个碎片。
于是背景词靠「变体多」占据名额。

更糟的是：Jaccard 独特性信号把这些变体当成**互不相同**的项，
反而奖励它们各占一个名额——它们看起来独特，其实是同一个噪声源。

## 怎么判定「同一簇」

**不能只看字符重叠**。中文里 `缓冲池` 和 `缓冲器` 共享两个字，
但一个在讲缓存一个在讲通道，不该合并。
`目录结构` 和 `目录结构评审` 才是真正同一来源。

用**包含关系**：若 A 是 B 的子串，且 A 足够长（≥3 字，避免
`的`/`是`这类单字粘连），则 B 是 A 的变体，归入同一簇。

为什么是包含而不是前缀：
切分器会在词的两侧留下碎片，`链路上依次` 里的 `链路上` 和
`依次` 都是从同一句切出来的，但 `依次` 太短（2 字），不参与判定。
所以设 MIN_ROOT=3。

## 簇内保留哪一个

保留**最短的那个**（`目录结构` 而不是 `目录结构评审`）。
理由：最短的通常是词本身，长的是它跟邻接字粘连的结果。
这也是切分器能给出的最干净的形态。

## 边界

这个修法只解决「同一词根的变体」。
对于「意思相同但字面完全不同」的变体（如 `缓存` 与 `缓冲区`），
它无能为力——那需要真正的语义理解，本模块做不到。
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence

#: 判定同一簇所需的最小公共长度（字）。
#: 设 3 是因为 2 字词太多常见的巧合包含（`数据` 在 `数据结构` 和
#: `数据流` 里都有，但它们该不该合并取决于上下文，本模块无法判断）。
MIN_ROOT = 3


def _is_variant(short: str, long: str) -> bool:
    """long 是不是 short 的变体（short 是 long 的子串且够长）。"""
    return len(short) >= MIN_ROOT and short in long


def cluster(items: Sequence[str]) -> list[list[str]]:
    """把候选按「同一词根」聚成簇。

    返回簇的列表，每个簇内按长度升序（最短在前）。
    没有变体的项各自成簇。

    >>> cluster(["目录结构", "目录结构改", "目录结构评审", "缓冲池"])
    [['目录结构', '目录结构改', '目录结构评审'], ['缓冲池']]
    """
    # 去重后按长度排序：短的先成为簇根
    uniq = sorted(set(items), key=lambda s: (len(s), s))
    clusters: list[list[str]] = []
    roots: list[str] = []

    for it in uniq:
        placed = False
        for i, root in enumerate(roots):
            if _is_variant(root, it):
                clusters[i].append(it)
                placed = True
                break
        if not placed:
            roots.append(it)
            clusters.append([it])

    return clusters


def dedupe_variants(items: Sequence[str], *, keep: str = "shortest") -> list[str]:
    """把变体收成一个，保持原有的相对顺序。

    keep:
      "shortest" — 每个簇留最短的（默认，通常是干净的词）
      "first"    — 每个簇留原列表里最先出现的

    保持相对顺序很重要：调用方靠这个顺序做轮转分配名额，
    打乱顺序会让「每格每轮取一项」的语义失效。
    """
    clusters = cluster(items)
    # 每个项 -> 它所属簇的代表
    rep: dict[str, str] = {}
    for cl in clusters:
        if keep == "shortest":
            chosen = cl[0]  # 簇内已按长度升序
        else:
            # 原顺序里最先出现的
            order = {v: i for i, v in enumerate(items)}
            chosen = min(cl, key=lambda v: order.get(v, 1 << 30))
        for v in cl:
            rep[v] = chosen

    out: list[str] = []
    seen: set[str] = set()
    for it in items:
        r = rep.get(it, it)
        if r not in seen:
            seen.add(r)
            out.append(r)
    return out


def variant_report(items: Iterable[str]) -> str:
    """人读的诊断：哪些项被判定为同一簇。"""
    items = list(items)
    clusters = cluster(items)
    multi = [c for c in clusters if len(c) > 1]
    if not multi:
        return f"{len(items)} 个候选，没有变体簇"
    lines = [f"{len(items)} 个候选 -> {len(clusters)} 簇，其中 {len(multi)} 簇有变体："]
    for c in multi:
        lines.append(f"  {c[0]!r} <- {c[1:]}")
    return "\n".join(lines)
