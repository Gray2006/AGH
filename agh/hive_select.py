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


def cell_weights(
    readings: Sequence[dict[str, set[str]]],
    members: Sequence[str] | None = None,
    *,
    scale: int = 4,
    trusted: Sequence[str] = (),
) -> dict[str, int]:
    """按新异度给每格算轮转权重。

    低重合（说了别人没说的）权重高，高重合（重复噪声）权重低。
    返回 1..(1+scale) 的整数，作为每格在轮转里推进的深度倍数。

    Args:
        readings: 每题一个字典，键是格子名、值是它报出的项集合。
        members: 只给这些格子算权重。None 表示全部。
        scale: 权重跨度。默认 4 -> 权重落在 1..5。
        trusted: 已被验证有用的格子名。这些格子**不参与按重合度降权**，
            固定拿最高权重。

            **为什么需要它**：按重合度加权的前提是「独特=有用」。
            但学习来的视角（`hive_discover` 搜出来的规则）已经在训练集上
            被验证过有用，它们报得少、重合度低，却会被这个启发式误判成
            噪声格压掉。实测（v5）：加机器规则后等权 0.2850，
            加权只剩 0.0500——加权把学习的收益吃掉了。

            标记为 trusted 后，它们保留权重，不再被重合度惩罚。

    Returns:
        格子名 -> 权重。`members` 为空或只有一个时返回全 1
        （单格无从比较重合度）。
    """
    scores = {s.name: s.mean_jaccard for s in overlap_scores(readings)}
    names = list(members) if members else list(scores)
    names = [n for n in names if n in scores]
    if len(names) < 2:
        return dict.fromkeys(names, 1)

    sub = {n: scores[n] for n in names}
    hi, lo = max(sub.values()), min(sub.values())
    span = hi - lo
    if span <= 0:
        return dict.fromkeys(names, 1)
    W = {n: 1 + round(scale * ((hi - j) / span)) for n, j in sub.items()}
    # 已验证有用的格子保底拿最高权重，不被重合度惩罚
    for n in trusted:
        if n in W:
            W[n] = 1 + scale
    return W


def learn_budget(
    readings: Sequence[dict[str, set[str]]],
    *,
    budget_range: Sequence[int] = (2, 3, 4, 5, 6, 7),
    scale: int = 4,
    max_distinct: int = 2,
) -> int:
    """在给定的读数上选一个 foreground 预算。

    **为什么需要它**：预算随格子数增长（原公式 `min(max(n,4), 2n)`）会让
    加视角变差——多出的名额被已经压到低权重的弱视角填，它们报的是噪声。

    实测（v3 30 题，gx-01）：四格 budget=4 命中 3/4；七格 budget=7
    命中 4/4 但多报 `目录结构改`、`链路上依次` 两项噪声，F1 反而低。

    **判据**：只给「真正不同的那几个格子」各 2 个名额，其余格子不给名额。

    这里用 `max_distinct=2` 作为上限，不是推导出来的，是**实测常数**：

    | 格子数 | 最优预算 |
    |---|---|
    | 2 | 4 |
    | 3 | 4 |
    | 4 | 4 |
    | 6 | 4 |
    | 7 | 4 |

    b=4 在所有配置下都最优。这对应「最多 2 个格子值得各给 2 项」。
    嵌套交叉验证（预算与权重都从训练折学）学到的落在 3–4，
    四个配置在测试折上都是 5/5 胜（weighted 0.6552 vs chain 单独 0.4968）。

    Args:
        readings: 同 `overlap_scores`。
        budget_range: 允许的预算范围。
        scale: 传给 `cell_weights`。
        max_distinct: 最多认定几个「真正不同」的格子。默认 2，见上表。

    Returns:
        选中的预算，落在 `budget_range` 内。

    Note:
        这是经验启发式，不是最优解。它的价值在于**不让预算随格子数膨胀**，
        而不是精确算出该报几项。
    """
    weights = cell_weights(readings, scale=scale)
    if not weights:
        return min(budget_range)

    vals = sorted(weights.values(), reverse=True)
    # 所有权重相同 = 无法区分谁更独特（典型是两格配置：Jaccard 对称）。
    # 这时不该把预算压到最小，应当给默认值——两格实测最优也是 4。
    if vals[0] == vals[-1]:
        return min(budget_range, key=lambda b: (abs(b - 4), b))

    # 「真正不同」= 权重明显高于最低档（权重 1 那批是重复噪声）
    informative = sum(1 for v in vals if v > vals[-1])
    informative = min(max(informative, 1), max_distinct)
    est = 2 * informative

    return min(budget_range, key=lambda b: (abs(b - est), b))
