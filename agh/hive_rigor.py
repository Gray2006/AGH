"""三件必须先做的事：误差相关 ρ、matched-compute 阶梯、投票基线。

调研给出的反证几乎都指向同一个攻击面：多智能体/多视角的增益可能只是
「多采样几次」的伪装。要用数据回答，必须先有三条基础设施：

1. **视角误差相关 ρ**（`frame_error_correlation`）
   同材料、同模型、不同视角，两两之间的错误相关。
   有效视角数 K_eff = K / (1 + (K-1)ρ)。ρ > 0.5 时 K_eff < 2，
   说明「多视角」退化成「多采样」，蜂巢就只是换皮的 Self-Consistency。

2. **matched-compute 阶梯**（`build_ladder`）
   总生成次数相同的前提下比：greedy / SC-N / union-N / hive-N。
   成本不匹配的比较不可发表——这是元分析（−0.042，74% 不赢）攻击的核心。

3. **投票基线**（`vote_arm`）
   多数投票是几乎所有反证里单独解释增益的那个因子。不把它放进对照，
   等于没有对照组。
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from .hive import FRAMES, Frame, HiveConfig
from .hive_experiment import HiveArm, HiveCase, score_reading
from .hive_rule import MechanicalWorker

# --------------------------------------------------------------------------
# 1. 视角误差相关性
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class CorrelationReport:
    """逐对视角的错误相关，以及由此推出的有效视角数。"""

    n_cases: int
    k: int
    rho_mean: float | None
    rho_max: float | None
    k_eff: float | None
    pairs: list[dict[str, Any]] = field(default_factory=list)
    verdict: str = ""
    n_undefined: int = 0
    """无定义的对数：某一方的错误向量是常量（全对或全错）。"""

    def as_dict(self) -> dict[str, Any]:
        return {
            "n_cases": self.n_cases,
            "k": self.k,
            "rho_mean": None if self.rho_mean is None else round(self.rho_mean, 6),
            "rho_max": None if self.rho_max is None else round(self.rho_max, 6),
            "k_eff": None if self.k_eff is None else round(self.k_eff, 6),
            "pairs": self.pairs,
            "n_undefined": self.n_undefined,
            "verdict": self.verdict,
        }


def _phi(a: Sequence[bool], b: Sequence[bool]) -> float | None:
    """两个二值向量的 phi 系数（= Pearson 相关）。任一常量向量返回 None。

    返回 None 而不是 0 是关键：常量向量（全对或全错）的相关系数**无定义**，
    报 0 会伪造出「视角完全独立」的假象。这里的 None 会一路传到 verdict。
    """
    n = len(a)
    if n < 2:
        return None
    both = sum(1 for x, y in zip(a, b, strict=True) if x and y)
    only_a = sum(1 for x, y in zip(a, b, strict=True) if x and not y)
    only_b = sum(1 for x, y in zip(a, b, strict=True) if y and not x)
    neither = n - both - only_a - only_b
    denom = math.sqrt((both + only_a) * (both + only_b) * (neither + only_a) * (neither + only_b))
    if denom == 0:
        return None
    return (both * neither - only_a * only_b) / denom


def k_effective(k: int, rho: float) -> float:
    """K_eff = K / (1 + (K-1)ρ)。ρ=0 时等于 K，ρ=1 时塌到 1。

    k=1 时没有「另一份」可比，K_eff 恒为 1，且公式分母 1+(0)ρ=1 不会除零——
    但 rho 的合法下界此时是 -inf，所以先单独返回。
    """
    if k <= 0:
        raise ValueError("k 必须为正")
    if k == 1:
        return 1.0
    lower = -1.0 / (k - 1)
    rho = min(1.0, max(lower, rho))
    denom = 1.0 + (k - 1) * rho
    if denom <= 0:  # 理论上被上面的 clamp 挡住，留一手防御
        return 1.0
    return k / denom


def frame_error_correlation(
    cases: Sequence[HiveCase],
    *,
    frames: Sequence[Frame] = FRAMES,
    worker: MechanicalWorker | None = None,
    threshold: float = 0.5,
) -> CorrelationReport:
    """逐对计算「这个视角在这道题上错没错」的二值向量之间的相关。

    以 shape score < 1.0 视为「错」——只看形状，不看语义。
    """
    worker = worker or MechanicalWorker()
    per_frame: dict[str, list[bool]] = {}
    for frame in frames:
        wrong: list[bool] = []
        for case in cases:
            reading = worker.read(case.material, frame)
            score = score_reading(reading.figure, reading.gaps, case)
            wrong.append(score.score < 1.0)
        per_frame[frame.name] = wrong

    names = list(per_frame)
    pairs: list[dict[str, Any]] = []
    for i, a in enumerate(names):
        for b in names[i + 1 :]:
            rho = _phi(per_frame[a], per_frame[b])
            pairs.append(
                {
                    "a": a,
                    "b": b,
                    "rho": None if rho is None else round(rho, 6),
                }
            )

    rhos = [p["rho"] for p in pairs if p["rho"] is not None]
    n_undefined = len(pairs) - len(rhos)
    if not rhos:
        return CorrelationReport(
            n_cases=len(cases),
            k=len(names),
            rho_mean=None,
            rho_max=None,
            k_eff=None,
            pairs=pairs,
            n_undefined=n_undefined,
            verdict=(
                "ρ 无法估计：至少一个视角的错误向量是常量（全对或全错）。"
                "题库没有区分度，此时任何 K_eff 都是编的——必须换题，不能换算法。"
            ),
        )

    rho_mean = sum(rhos) / len(rhos)
    rho_max = max(rhos)
    k = len(names)
    kde = k_effective(k, rho_mean)

    if kde < 2.0:
        verdict = f"K_eff={kde:.2f} < 2：视角退化成多采样，蜂巢是换皮的 Self-Consistency"
    elif kde < k - 0.5:
        verdict = f"K_eff={kde:.2f}（K={k}）：视角有部分独立信息，但没有全额兑现"
    else:
        verdict = f"K_eff={kde:.2f} ≈ K={k}：视角误差基本独立，架构前提成立"
    if n_undefined:
        verdict += f"；另有 {n_undefined} 对无定义（常量向量）"

    return CorrelationReport(
        n_cases=len(cases),
        k=k,
        rho_mean=rho_mean,
        rho_max=rho_max,
        k_eff=kde,
        pairs=pairs,
        verdict=verdict,
        n_undefined=n_undefined,
    )


# --------------------------------------------------------------------------
# 2. matched-compute 阶梯
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class LadderRung:
    """阶梯上的一档：固定总生成次数，换聚合方式。"""

    name: str
    calls_per_case: int
    description: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "calls_per_case": self.calls_per_case,
            "description": self.description,
        }


def vote_arm(name: str, worker: MechanicalWorker, frames: Sequence[Frame] = FRAMES) -> HiveArm:
    """多数投票基线：所有视角都跑，逐项统计票数，过半当前景。

    这是反证文献里单独解释几乎全部增益的那个因子。必须进对照组。
    """

    class _Vote:
        def __init__(self) -> None:
            self.name = name

        def run(self, case: HiveCase):  # type: ignore[no-untyped-def]
            votes: dict[str, int] = {}
            gap_votes: dict[str, int] = {}
            n = len(frames)
            for frame in frames:
                reading = worker.read(case.material, frame)
                for item in set(reading.figure):
                    votes[item] = votes.get(item, 0) + 1
                for gap in set(reading.gaps):
                    gap_votes[gap] = gap_votes.get(gap, 0) + 1
            figure = [i for i, c in votes.items() if c * 2 > n]
            gaps = [g for g, c in gap_votes.items() if c * 2 > n]
            score = score_reading(figure, gaps, case)
            from .hive_experiment import CaseScore

            return CaseScore(
                case_id=score.case_id,
                arm=name,
                recall=score.recall,
                gap_recall=score.gap_recall,
                precision=score.precision,
                score=score.score,
            )

    vote = _Vote()
    vote.frames = frames  # type: ignore[attr-defined]
    return HiveArm(name=name, workers=[worker], frames=frames, vote_only=True)  # type: ignore[call-arg]


def build_ladder(k: int = 5) -> list[LadderRung]:
    """固定总调用次数的四档阶梯。k = 每题的生成预算。"""
    return [
        LadderRung("greedy", 1, "只读一次，最强单体"),
        LadderRung("sc", k, f"同一视角采样 {k} 次，取并集"),
        LadderRung("union", k, f"{k} 个视角各一次，取并集（不筛）"),
        LadderRung("hive", k, f"{k} 个视角各一次，冲突+共缺口合并"),
    ]


# --------------------------------------------------------------------------
# 3. 组合报告
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class ReadinessReport:
    """这套架构能不能对外声称「有效」的体检表。"""

    correlation: CorrelationReport
    ladder: list[LadderRung]
    blockers: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "correlation": self.correlation.as_dict(),
            "ladder": [r.as_dict() for r in self.ladder],
            "blockers": list(self.blockers),
            "notes": list(self.notes),
        }

    @property
    def ready(self) -> bool:
        return not self.blockers


def readiness_check(
    cases: Sequence[HiveCase],
    *,
    frames: Sequence[Frame] = FRAMES,
    cfg: HiveConfig | None = None,
    rho_threshold: float = 0.5,
) -> ReadinessReport:
    """跑一遍体检：ρ 达标了吗？阶梯齐了吗？还缺什么？"""
    corr = frame_error_correlation(cases, frames=frames, threshold=rho_threshold)
    blockers: list[str] = []
    notes: list[str] = []

    if corr.n_cases < 30:
        blockers.append(f"题库只有 {corr.n_cases} 道，门槛 30：任何『显著』都不稳")
    if corr.k_eff is None:
        blockers.append("ρ 无法估计：题库无区分度，先换题")
    elif corr.k_eff < 2.0:
        blockers.append(f"K_eff={corr.k_eff:.2f} < 2：视角退化成多采样")
    if corr.rho_mean is not None and corr.rho_mean > rho_threshold:
        blockers.append(f"ρ_mean={corr.rho_mean:.3f} > {rho_threshold}：视角误差不够独立")

    notes.append("阶梯已定义，但真跑需要接模型；规则格子只能验证链路")
    notes.append("未做：视角 vs 模型的交叉验证（同一视角换个模型，误差是否还相关）")

    del cfg  # 目前只用默认配置，保留参数位以便后续按配置测
    return ReadinessReport(
        correlation=corr,
        ladder=build_ladder(len(frames)),
        blockers=blockers,
        notes=notes,
    )


__all__ = [
    "CorrelationReport",
    "LadderRung",
    "ReadinessReport",
    "build_ladder",
    "frame_error_correlation",
    "k_effective",
    "readiness_check",
    "vote_arm",
]
