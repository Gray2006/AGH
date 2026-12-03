"""并联组合：让库元素能并起来，而不是只能串起来。

## 为什么必须并联

`Pipeline` 是**串联**：过滤再过滤，每一步只会缩小集合。
v8 的问题恰恰相反：关键项分散在两处**不相交**的列表里，
需要「两支各抓一部分再合并」。

串联在数学上做不到：

    三项列表 → 任意后缀  ⊆  三项列表

所以「把规则当 Pipeline 前缀」这条路有结构性上限，不是调参能解决的。

## 设计

引入 `Union`：一个**组合值**，持有多条 Pipeline，输出取并。

    Union([三项列表, 两项列表])  ->  1.0000（v8 上）

`Union` 自身也能进库——这样第 2 轮可以把「并」当成一个新的原子单位
继续组合，形成真正的层级。

## 要验证的核心问题

「技能获取」的定义是：**第 1 轮的发现能变成第 2 轮的工具。**

    第 1 轮：搜出 三项列表(0.75)、两项列表(0.5714)
    第 2 轮：在「原算子 + 第 1 轮规则(可并联)」上再搜
    期望：  自动搜出 Union(三项, 两项) = 1.0000

如果第 2 轮在不知道需要「并」的前提下，能自己搜出这个组合，
那才是真的「学习」。否则库学习还是假的。
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from itertools import combinations

from .hive_compose import Pipeline, set_stage, slot_stage

# ---------------------------------------------------------------- 并联原语


@dataclass(frozen=True)
class Union:
    """若干 Pipeline 的并集。

    与 Pipeline 的区别：Pipeline 是串联（缩小），Union 是并联（合并）。
    两者互为对偶，缺一个就表达不出「两支各抓一部分」。
    """

    branches: tuple[Pipeline, ...] = ()
    name: str = ""

    def extract(self, material: str) -> list[str]:
        out: list[str] = []
        seen: set[str] = set()
        for b in self.branches:
            for t in b.extract(material):
                if t and t not in seen:
                    seen.add(t)
                    out.append(t)
        return out

    def __str__(self) -> str:
        if self.name:
            return self.name
        return "(" + " | ".join(str(b) for b in self.branches) + ")"

    def signature(self) -> tuple:
        return ("union", *(b.signature() for b in self.branches))


def union_of(*branches: Pipeline, name: str = "") -> Union:
    return Union(branches=tuple(branches), name=name)


# ---------------------------------------------------------------- 评分


def f1_of(extractor, cases) -> float:
    """任意有 extract(material) -> list[str] 的东西都能打分。"""
    tp = fp = fn = 0
    for c in cases:
        got = set(extractor.extract(c.material))
        keys = set(c.key_items)
        tp += len(got & keys)
        fp += len(got - keys)
        fn += len(keys - got)
    p = tp / (tp + fp) if tp + fp else 0.0
    r = tp / (tp + fn) if tp + fn else 0.0
    return 2 * p * r / (p + r) if p + r else 0.0


# ---------------------------------------------------------------- 两级搜索


def search_round1(cases, *, max_slot: int = 2, max_set: int = 2) -> list[tuple[float, str, Pipeline]]:
    """第 1 轮：只搜串联流水线。"""
    from .hive_compose import SET_OPS
    from .hive_discover import PREDICATES

    slots_ = list(PREDICATES)
    sets_ = list(SET_OPS)
    out = []
    for ns in range(0, max_slot + 1):
        for sl in combinations(slots_, ns):
            for nt in range(0, max_set + 1):
                for st in combinations(sets_, nt):
                    if ns == 0 and nt == 0:
                        continue
                    p = Pipeline(stages=tuple([slot_stage(n) for n in sl] + [set_stage(n) for n in st]))
                    out.append((f1_of(p, cases), str(p), p))
    out.sort(key=lambda x: -x[0])
    return out


def search_round2(
    cases,
    library: Sequence[Pipeline],
    *,
    max_slot: int = 1,
    max_set: int = 1,
    max_lib: int = 2,
    allow_union: bool = True,
) -> list[tuple[float, str, object]]:
    """第 2 轮：原算子 + 库规则，**允许并联组合**。

    allow_union=False 时退化成 v5.16 的旧做法（库只能当串联前缀），
    用来对照「并联是不是关键」。
    """
    from .hive_compose import SET_OPS
    from .hive_discover import PREDICATES

    slots_ = list(PREDICATES)
    sets_ = list(SET_OPS)
    out: list[tuple[float, str, object]] = []

    # 单条新流水线
    fresh: list[Pipeline] = []
    for ns in range(0, max_slot + 1):
        for sl in combinations(slots_, ns):
            for nt in range(0, max_set + 1):
                for st in combinations(sets_, nt):
                    if ns == 0 and nt == 0:
                        continue
                    p = Pipeline(stages=tuple([slot_stage(n) for n in sl] + [set_stage(n) for n in st]))
                    fresh.append(p)
                    out.append((f1_of(p, cases), str(p), p))

    # 库规则本身
    for lib in library:
        out.append((f1_of(lib, cases), str(lib), lib))

    if not allow_union:
        return sorted(out, key=lambda x: -x[0])

    # 并联：库 x 新流水线、库 x 库
    for lib in library:
        for p in fresh:
            u = union_of(lib, p)
            out.append((f1_of(u, cases), str(u), u))
    for a, b in combinations(library, max_lib):
        u = union_of(a, b)
        out.append((f1_of(u, cases), str(u), u))

    return sorted(out, key=lambda x: -x[0])
