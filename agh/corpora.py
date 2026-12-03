"""题库注册表：一处拿到所有题库，判断哪套是权威的、哪套作废。

## 解决什么

现在六套题库散在六个文件里，名字是 `CASES` / `CASES_V2` / `CASES_V3` ...
调用方要自己记住：
- 哪个是权威的（v8，20 题，过审计）
- 哪个已作废（V1 泄题、V2 单结构、v5 无强单格）
- 各套的题数和约束都不一样

`cli.py` 只认 `CASES`（V1，已作废那套），这是历史遗留。
新代码要写实验，得自己去翻哪个模块。

这里给一张表，让「用哪套」变成可查询的事实。
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass

from .cases_v3 import CASES_V3
from .cases_v4 import CASES_V4
from .cases_v5 import CASES_V5
from .cases_v6 import CASES_V6
from .cases_v8 import CASES_V8
from .hive_cases import CASES, CASES_V2


@dataclass(frozen=True)
class Corpus:
    """一套题库的元信息。

    status:
      authoritative — 当前权威，新实验应当用它
      usable        — 可用，但只适合特定用途
      superseded    — 已被替代，别再用于新结论
      invalid       — 有已确认的缺陷，数字不可引用

    probes:
      这套题库在**测什么**。v8 测的是「从顿号列表里抽对条目」，
      格式塔视角在它上面全是 0——因为关键项在结构化的列表里，
      而邻近/相似/连续/闭合这些原则读的是散文式的重复表述。
      把 v8 的成绩当成「蜂巢架构的成绩」是错的。
    """

    name: str
    cases: Sequence
    status: str
    note: str
    probes: str = "unspecified"


CORPORA: tuple[Corpus, ...] = (
    Corpus(
        "v8",
        CASES_V8,
        "authoritative",
        "20 题，关键项均长 5.82。关键项分散在三项/两项两种列表，"
        "并有 6 个同构噪声项。唯一过泄漏审计（0 条 fatal）的题库。",
        probes="列表抽取（哪条规则能从顿号列表里挑对）。"
        "格式塔视角在此基本为 0，不可用来评价蜂巢架构。",
    ),
    Corpus(
        "v6",
        CASES_V6,
        "usable",
        "20 题，关键项均长 5.67（破 `短语` 规则的假优势）。"
        "但没有噪声——关键项占候选 100%，「全收」直接满分。",
        probes="长度敏感性（关键项全 5~7 字，用来破除 `短语` 规则的假优势）。",
    ),
    Corpus(
        "v5",
        CASES_V5,
        "superseded",
        "40 题，零顺序标记。关键项均长 2.20。用来测出机制边界（0/5 全败），"
        "但无强单格，不适合验证加权。",
        probes="机制边界（无任何强单格时，加权合并会崩到 0.0500）。",
    ),
    Corpus(
        "v4",
        CASES_V4,
        "superseded",
        "24 题，关键项均长 2.96。曾用于跨分布验证加权（5/5 胜）。",
        probes="跨分布稳定性（领域全换，验证加权机制不是过拟合 v3）。",
    ),
    Corpus(
        "v3",
        CASES_V3,
        "superseded",
        "30 题，关键项均长 3.17。有长度泄漏（噪声均长 9.93，多为被切碎的句子残片）。"
        "历史数字需在此前提下理解。",
        probes="格式塔视角（散文材料，5 个原则有真实差异）。"
        "但长度泄漏使部分数字不可引用。",
    ),
    Corpus(
        "V2",
        CASES_V2,
        "superseded",
        "32 题，单结构。早期题库，数字与现在不可比。",
        probes="早期对照（单一句式，无噪声结构）。",
    ),
    Corpus(
        "V1",
        CASES,
        "invalid",
        "32 题，**有已确认的泄题**（关键项频次高于噪声，纯频次基线打败合并）。"
        "仅因 cli 与 12 个测试仍引用而保留，不得用于任何新结论。",
        probes="无（泄题，任何在此上的正负结论都无效）。",
    ),
)


def by_name(name: str) -> Corpus:
    for c in CORPORA:
        if c.name == name:
            return c
    raise KeyError(f"没有名为 {name!r} 的题库，可选：{[c.name for c in CORPORA]}")


def authoritative() -> Corpus:
    """当前该用哪套。新实验默认用这个。"""
    for c in CORPORA:
        if c.status == "authoritative":
            return c
    raise RuntimeError("没有标记为 authoritative 的题库")


def summary_table() -> str:
    """人读的对照表。"""
    lines = [
        f"{'题库':6s} {'题数':>4s} {'状态':14s} 说明",
        "-" * 100,
    ]
    for c in CORPORA:
        note = c.note if len(c.note) <= 60 else c.note[:58] + ".."
        lines.append(f"{c.name:6s} {len(c.cases):4d} {c.status:14s} {note}")
    return "\n".join(lines)
