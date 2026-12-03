"""无标签视角筛选：按输出集合的重合度挑格子。

**为什么用重合度而不是共识度**

先说清楚这两种量的区别，因为我在项目里把它们混淆过一轮：

- **共识度**：它报的项被几个其他视角也报出。实测排序反向
  （closure 1.95 / continuity 1.92 排最前，真实命中率 0.05 / 0.00）。
  失败原因：弱视角报的是**同一批噪声**，所以它们互相「同意」得最厉害。
- **Jaccard 重合度**：它的输出集合与别人输出集合的交集/并集。
  实测与 F1 相关 **−0.703**（v3 30 题）。方向正确。

差别在于：共识度问「有多少人同意你」，重合度问「你有多少是别人没有的」。
在有共享噪声的环境里，前者奖励噪声，后者惩罚噪声。

**机制**

一个格子如果报的东西和别人高度重合，它就没提供新信息。
所以按平均 Jaccard **从小到大**排序，优先选重合最低的。

v3 30 题实测（`k` 为预留名额数）：

    k=1  低重合优先 0.4968 == 全知最优 0.4968
    k=2  低重合优先 0.5574 == 全知最优 0.5574
    k=3  低重合优先 0.4225 <  全知最优 0.5154

前两位完全命中全知最优，k≥3 开始失手。

**边界（必须记住）**

1. Jaccard 只测**新异性**，不测**正确性**。一个格子可以既独特又全错。
   在 v3 上独特的恰好是对的，这是题库性质，不是保证。
2. 只在前两位可靠。不能宣称「它自动选出最优组合」。
3. 30 题是小样本，没有置信区间。
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass


@dataclass(frozen=True)
class OverlapScore:
    """一个格子的重合度统计。"""

    name: str
    mean_jaccard: float
    """与所有其他格子的平均 Jaccard。越低越新异。"""
    reports_anything: bool
    """是否在至少一题报了项。全空的格子无信息，应当剔除。"""


def jaccard(a: set[str], b: set[str]) -> float:
    """两个集合的 Jaccard 相似度。两边都空时返回 0（无从判断）。"""
    if not a and not b:
        return 0.0
    return len(a & b) / len(a | b)


def overlap_scores(
    readings: Sequence[dict[str, set[str]]],
) -> list[OverlapScore]:
    """算每个格子的平均两两 Jaccard。

    Args:
        readings: 每题一个字典，键是格子名、值是它报出的项集合。
            所有字典应当有相同的键集合。

    Returns:
        按 `mean_jaccard` 升序（最不冗余的在前）。
    """
    if not readings:
        return []

    names = list(readings[0].keys())
    scores: list[OverlapScore] = []

    for name in names:
        others = [n for n in names if n != name]
        vals: list[float] = []
        any_report = False

        for per_case in readings:
            mine = per_case.get(name, set())
            if mine:
                any_report = True
            for other in others:
                theirs = per_case.get(other, set())
                if mine or theirs:
                    vals.append(jaccard(mine, theirs))

        mean_j = sum(vals) / len(vals) if vals else 0.0
        scores.append(OverlapScore(name=name, mean_jaccard=mean_j, reports_anything=any_report))

    scores.sort(key=lambda s: s.mean_jaccard)
    return scores


def select_by_novelty(
    readings: Sequence[dict[str, set[str]]],
    k: int,
    *,
    drop_silent: bool = True,
) -> list[str]:
    """按「重合度最低优先」选出 k 个格子名。

    Args:
        readings: 同 `overlap_scores`。
        k: 要选几个。
        drop_silent: 剔除从没报过项的格子。它们谈不上「新异」，
            只是无信息，混进来会占名额。

    Returns:
        选中的格子名，按选中优先级排序。
    """
    scores = overlap_scores(readings)
    if drop_silent:
        scores = [s for s in scores if s.reports_anything]
    return [s.name for s in scores[:k]]


def novelty_report(readings: Sequence[dict[str, set[str]]]) -> str:
    """给人看的一行诊断：谁最独特、谁最冗余。"""
    scores = overlap_scores(readings)
    if not scores:
        return "没有读数"
    least = scores[0]
    most = scores[-1]
    return (
        f"最独特 {least.name}（Jaccard {least.mean_jaccard:.3f}），"
        f"最冗余 {most.name}（{most.mean_jaccard:.3f}）"
    )


#: 两个视角的平均 Jaccard 差距小于这个值时，排序不可信。
#: 实测：order 0.097 与 proximity 0.118 差 0.021，bootstrap 里
#: 这两者会互相顶替，导致 35% 的情况下第 2 名选错。
CLOSE_CALL = 0.030


def is_close_call(readings: Sequence[dict[str, set[str]]], k: int = 1) -> bool:
    """第 k 名和第 k+1 名的重合度是否太接近，导致排序不可信。

    这不是「选谁」的问题，是「该不该相信这次选择」的问题。

    实测依据（v3 30 题，bootstrap 300 次）：k=1 有 90% 命中全知最优，
    k=2 只有 74%。差距在于第 2、3 名的 Jaccard 更接近
    （order 0.097 vs similarity 0.111，差 0.014）。
    差得越近，信号越分不出来。

    Args:
        readings: 同 `overlap_scores`。
        k: 想看第 k 名与第 k+1 名的差距（1-based）。

    Returns:
        True 表示差距小于 `CLOSE_CALL`，本次选择不可信，应当多保留几个。
    """
    scores = [s for s in overlap_scores(readings) if s.reports_anything]
    if k < 1 or k >= len(scores):
        return False
    return (scores[k].mean_jaccard - scores[k - 1].mean_jaccard) < CLOSE_CALL
