"""组合式规则发现：让规则能作为**成分**嵌入，而不是只能做布尔「与」。

## 为什么需要这个模块

`hive_discover.py` 的 9 个谓词全部是「对单个 slot 的布尔判断」。
只要这个前提成立，**任何流水线都等价于一个合取**：

    过滤 A 后再过滤 B  ==  (A ∧ B)

所以把第 1 轮的规则注册成布尔谓词，第 2 轮搜到的「A ∧ lib:A」
只能是同一条件的重复合取——这就是库学习 +0.0000 的根因，不是实现 bug，
是**表达能力**的问题。

## 修法

引入两种算子：

1. **slot 级**（原有 9 个）：对单个槽位判断真假
2. **集合级**（新增）：作用于「已经过滤过的槽位集合」，返回其子集

集合级算子无法展平成「与」。例如 `最短项` 是「在当前集合里取最短的那些」——
它依赖集合的构成，不是单个槽位自己的属性。

有了集合级算子，`短语 → 最短两项` 就不等于任何一个合取，
库学习才有东西可学。

## 设计

    Stage   = 一步过滤（slot 级谓词 或 集合级算子）
    Pipeline = 若干 Stage 串联

Pipeline 可以注册进库，作为**一个 Stage** 再被后续搜索使用。
这才是「把发现的东西变成发现的工具」。
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

from .hive_discover import PREDICATES, Slot, slots

# ---------------------------------------------------------------- 集合级算子
#
# 输入是「当前剩余的槽位列表」，输出是它的子集。
# 这些算子无法写成「对单个 slot 的布尔函数」。


def _op_shortest(cur: list[Slot]) -> list[Slot]:
    """只留最短的（长度并列全留）。"""
    if not cur:
        return []
    m = min(len(s.text) for s in cur)
    return [s for s in cur if len(s.text) == m]


def _op_shortest2(cur: list[Slot]) -> list[Slot]:
    """按长度升序取前 2 个（并列时取实际最短的两个）。"""
    return sorted(cur, key=lambda s: (len(s.text), s.text))[:2]


def _op_shortest3(cur: list[Slot]) -> list[Slot]:
    return sorted(cur, key=lambda s: (len(s.text), s.text))[:3]


def _op_longest(cur: list[Slot]) -> list[Slot]:
    if not cur:
        return []
    m = max(len(s.text) for s in cur)
    return [s for s in cur if len(s.text) == m]


def _op_first_of_set(cur: list[Slot]) -> list[Slot]:
    """当前集合里的第一个。

    注意：这与 slot 级谓词 `首项` 不同。`首项` 判的是「它在原始顿号列表里
    是不是第 0 项」；本算子判的是「它在**过滤后**的集合里是不是第一个」。
    过滤之后再取首，会得到原始列表中间位置的项。
    """
    return cur[:1]


def _op_last_of_set(cur: list[Slot]) -> list[Slot]:
    return cur[-1:]


def _op_middle_of_set(cur: list[Slot]) -> list[Slot]:
    """过滤后集合的中位项。"""
    if not cur:
        return []
    return [cur[len(cur) // 2]]


def _op_dedup_len(cur: list[Slot]) -> list[Slot]:
    """每种长度只留第一个（把长度当特征等价类）。"""
    seen: set[int] = set()
    out: list[Slot] = []
    for s in cur:
        n = len(s.text)
        if n in seen:
            continue
        seen.add(n)
        out.append(s)
    return out


def _op_drop_shortest(cur: list[Slot]) -> list[Slot]:
    """去掉最短的，留其余（与 `最短项` 互补）。"""
    if not cur:
        return []
    m = min(len(s.text) for s in cur)
    return [s for s in cur if len(s.text) > m]


SET_OPS: dict[str, Callable[[list[Slot]], list[Slot]]] = {
    "最短项": _op_shortest,
    "最短两项": _op_shortest2,
    "最短三项": _op_shortest3,
    "最长项": _op_longest,
    "集合首项": _op_first_of_set,
    "集合末项": _op_last_of_set,
    "集合中项": _op_middle_of_set,
    "长度去重": _op_dedup_len,
    "去掉最短": _op_drop_shortest,
}


# ---------------------------------------------------------------- Stage


@dataclass(frozen=True)
class Stage:
    """一步过滤。

    kind="slot" 用 `hive_discover.PREDICATES` 里的谓词；
    kind="set"  用本模块的 `SET_OPS` 集合级算子。
    """

    kind: str
    name: str

    def apply(self, cur: list[Slot]) -> list[Slot]:
        if self.kind == "slot":
            pred = PREDICATES[self.name]
            return [s for s in cur if bool(pred(s))]  # type: ignore[operator]
        return SET_OPS[self.name](cur)

    def __str__(self) -> str:
        return f"{'@' if self.kind == 'set' else ''}{self.name}"


def slot_stage(name: str) -> Stage:
    return Stage("slot", name)


def set_stage(name: str) -> Stage:
    return Stage("set", name)


# ---------------------------------------------------------------- Pipeline


@dataclass(frozen=True)
class Pipeline:
    """若干 Stage 串联。可以注册进库，作为后续搜索的一个成分。"""

    stages: tuple[Stage, ...]
    name: str = ""

    def extract(self, material: str) -> list[str]:
        cur = slots(material)
        for st in self.stages:
            cur = st.apply(cur)
            if not cur:
                break
        out: list[str] = []
        seen: set[str] = set()
        for s in cur:
            if s.text and s.text not in seen:
                seen.add(s.text)
                out.append(s.text)
        return out

    def __str__(self) -> str:
        return self.name or " → ".join(str(s) for s in self.stages)

    def signature(self) -> tuple[tuple[str, str], ...]:
        return tuple((s.kind, s.name) for s in self.stages)


def pipeline(*, slot: tuple[str, ...] = (), sets: tuple[str, ...] = ()) -> Pipeline:
    """按「先 slot 过滤，再集合算子」的顺序拼一条流水线。

    顺序很重要：集合算子必须在 slot 过滤之后，因为它看的是过滤后的集合。
    """
    stages = [slot_stage(n) for n in slot] + [set_stage(n) for n in sets]
    return Pipeline(stages=tuple(stages))
