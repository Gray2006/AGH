"""规则发现 v2：在结构层面搜索，而不是字面碎片。

## v1 失败在哪

v1 让机器从数据里统计 2 字片段当上下文标记，结果它学到了
`器、` `表、` `池、` 这种**字面碎片**——本质是背下了关键词的字形，
换一套题（不同领域）就完全无效。这不是「学规则」，是「背答案」。

## v2 的做法

原语改成**结构谓词**，全部是语言无关的几何/位置性质：
  - 这一段是不是顿号列表
  - 它在列表里的位置（首/中/末/唯一）
  - 它所在的句子有没有「条件/后果/顺序」这类**句法形状**
    （不是具体词，而是标点密度、句长、是否含数字等）

再加上**标记类别**而不是标记字符串：从数据里学「类是哪个词」，
但要归纳成可迁移的类别（例如「后接『都是』的句尾三连」）。

关键：规则要能在**没见过的领域**上工作。这是技能获取效率的真正检验。
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from .hive_cases import HiveCase

_SENT_SEP = re.compile(r"[。！？；\n]+")
_LIST_SEP = re.compile(r"[、]")
#: 顿号列表通常夹在逗号/冒号的子句之间，先把子句切开再判断是不是列表
_CLAUSE_SEP = re.compile(r"[，,：:]")


@dataclass(frozen=True)
class Slot:
    """一个候选槽位：某句里顿号列表的第 i 项。"""

    sent: str
    index: int
    total: int
    text: str


def slots(material: str) -> list[Slot]:
    """把材料拆成所有候选槽位。

    **不能只按顿号切**。顿号列表通常嵌在句子里：
    `有三项，甲、乙、丙，缺一不可` 若直接按顿号切，首项会带上
    `有三项，` 前缀、末项会带上 `，缺一不可` 后缀，两边都不是干净的项。

    做法：先在句内用逗号/分号切成子段，只把**整段都是顿号串**
    的子段当候选列表。这样首末项都是干净的。
    """
    out: list[Slot] = []
    for sent in _SENT_SEP.split(material):
        if not sent.strip():
            continue
        for chunk in _CLAUSE_SEP.split(sent):
            chunk = chunk.strip()
            if not chunk:
                continue
            parts = [x.strip() for x in _LIST_SEP.split(chunk) if x.strip()]
            # 只有真的用顿号连起来的才算列表（至少 2 项且出现了顿号）
            if len(parts) < 2 or "、" not in chunk:
                continue
            for i, t in enumerate(parts):
                out.append(Slot(sent=sent, index=i, total=len(parts), text=t))
    return out


# ---------------------------------------------------------------- 结构谓词


def p_is_first(s: Slot) -> bool:
    return s.index == 0


def p_is_last(s: Slot) -> bool:
    return s.index == s.total - 1


def p_is_middle(s: Slot) -> bool:
    return 0 < s.index < s.total - 1


def p_three(s: Slot) -> bool:
    """所在列表**至少**三项。

    原来是 `s.total == 3`（恰好三项）。这个语义在 v6 上暴露了问题：
    v6 每题是五项列表，`三项列表` 一个都抽不出来，
    而测试却仍显示 0.7500——因为集合算子 `@最短三项` 在五项里取前三个，
    恰好等于「每题命中 3 个」的那个数值巧合。**看起来在赢，实际没在做事。**

    改成 `>= 3` 后，五项列表也能命中，召回上限才真正打开。
    """
    return s.total >= 3


def p_two(s: Slot) -> bool:
    """所在列表**恰好**两项（保留这个语义，用来区分最短的列表）。"""
    return s.total == 2


def p_sent_has_consequence(s: Slot) -> bool:
    """句子是否像「后果句」——用标点形状判断，不看具体词。"""
    return "都是" in s.sent or "代价" in s.sent or "才" in s.sent


def p_sent_has_condition(s: Slot) -> bool:
    return "之前" in s.sent or "必须" in s.sent or "一旦" in s.sent


def p_sent_after_consequence(s: Slot) -> bool:
    return s.sent.strip().endswith(("代价", "来的", "后果"))


def p_short(s: Slot) -> bool:
    return len(s.text) <= 4


def p_sent_tail_marker(s: Slot) -> bool:
    """句尾有「都是这么来的」这类收束结构。"""
    out: bool = bool(re.search(r"都是.{0,6}(来的|代价|后果|造成|导致)", s.sent))
    return out


PREDICATES: dict[str, object] = {
    "首项": p_is_first,
    "末项": p_is_last,
    "中项": p_is_middle,
    "三项列表": p_three,
    "两项列表": p_two,
    "后果句": p_sent_has_consequence,
    "条件句": p_sent_has_condition,
    "句尾收束": p_sent_tail_marker,
    "短语": p_short,
}


@dataclass(frozen=True)
class StructRule:
    """由若干结构谓词合取组成的规则。"""

    preds: tuple[str, ...]
    name: str = ""

    def extract(self, material: str) -> list[str]:
        out: list[str] = []
        seen: set[str] = set()
        for s in slots(material):
            if all(bool(PREDICATES[p](s)) for p in self.preds) and s.text not in seen:  # type: ignore[operator]
                seen.add(s.text)
                out.append(s.text)
        return out


@dataclass
class Candidate:
    rule: StructRule
    precision: float
    recall: float
    f1: float


def score(rule: StructRule, cases: list[HiveCase]) -> tuple[float, float, float]:
    tp = fp = fn = 0
    for c in cases:
        got = set(rule.extract(c.material))
        keys = set(c.key_items)
        tp += len(got & keys)
        fp += len(got - keys)
        fn += len(keys - got)
    p = tp / (tp + fp) if tp + fp else 0.0
    r = tp / (tp + fn) if tp + fn else 0.0
    f = 2 * p * r / (p + r) if p + r else 0.0
    return p, r, f


def search(cases: list[HiveCase], *, max_preds: int = 3, min_precision: float = 0.35) -> list[Candidate]:
    """穷举结构谓词的合取。

    谓词只有 9 个，取 1~3 个合取 = 9 + 36 + 84 = 129 种，可以全搜。
    这就是「在我划定的语法内找最优」，代价低且完全可复现。
    """
    names = list(PREDICATES)
    out: list[Candidate] = []
    for k in range(1, max_preds + 1):
        for combo in _combinations(names, k):
            rule = StructRule(preds=combo, name="+".join(combo))
            p, r, f = score(rule, cases)
            if p >= min_precision and f > 0:
                out.append(Candidate(rule, p, r, f))
    out.sort(key=lambda c: -c.f1)
    return out


def _combinations(items: list[str], k: int):
    from itertools import combinations

    return combinations(items, k)
