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
    degenerate: list[str] = field(default_factory=list)
    """在所有题上表现相同的视角：它们没有区分度，也就没有可估的相关。"""
    rho_raw: float | None = None
    """不扣难度均值时的 ρ：主要反映「题目难不难」，不是视角同错。"""
    identifiable: bool = True
    """ρ 是否可识别。两种合理建模给出相反结论时为 False。"""

    def as_dict(self) -> dict[str, Any]:
        return {
            "n_cases": self.n_cases,
            "k": self.k,
            "rho_mean": None if self.rho_mean is None else round(self.rho_mean, 6),
            "rho_max": None if self.rho_max is None else round(self.rho_max, 6),
            "rho_raw": None if self.rho_raw is None else round(self.rho_raw, 6),
            "k_eff": None if self.k_eff is None else round(self.k_eff, 6),
            "pairs": self.pairs,
            "n_undefined": self.n_undefined,
            "degenerate": list(self.degenerate),
            "identifiable": self.identifiable,
            "verdict": self.verdict,
        }


def _pearson(a: Sequence[float], b: Sequence[float]) -> float | None:
    """两个实数向量的 Pearson 相关。任一向量方差为 0 时返回 None。"""
    n = len(a)
    if n < 3:
        return None
    ma = sum(a) / n
    mb = sum(b) / n
    num = sum((x - ma) * (y - mb) for x, y in zip(a, b, strict=True))
    da = math.sqrt(sum((x - ma) ** 2 for x in a))
    db = math.sqrt(sum((y - mb) ** 2 for y in b))
    if da == 0 or db == 0:
        return None
    return num / (da * db)


def score_correlation(
    cases: Sequence[HiveCase],
    *,
    frames: Sequence[Frame] = FRAMES,
    worker: MechanicalWorker | None = None,
    center: bool = True,
) -> tuple[float | None, list[dict[str, Any]], list[str]]:
    """分数向量之间的相关：两个视角是不是「一起错」。

    为什么不用二元判错：这 8 道题上没有任何格子拿满分，
    「score < 1.0 算错」会让每个视角都是常量全错，相关无从谈起。
    分数是连续量，直接对分数向量做 Pearson 才有信息。

    **必须去难度均值（`center=True`）**：题目难度是一个共同因子。
    gc-04..gc-07 上所有视角几乎都得零分，这个共同难度会人为压低所有视角的
    分数、把 pairwise 相关抬得虚高。不扣掉每道题的均值，算出来的 ρ 主要是
    「题目难不难」，不是「视角是不是一起错」。

    返回 (rho_mean, pairs, degenerate)。
    """
    worker = worker or MechanicalWorker()
    per_frame: dict[str, list[float]] = {}
    for frame in frames:
        scores: list[float] = []
        for case in cases:
            reading = worker.read(case.material, frame)
            scores.append(score_reading(reading.figure, reading.gaps, case).score)
        per_frame[frame.name] = scores

    names = list(per_frame)
    n_cases = len(cases)
    if center and n_cases >= 1 and len(names) >= 1:
        case_means = [sum(per_frame[n][i] for n in names) / len(names) for i in range(n_cases)]
        per_frame = {n: [v - case_means[i] for i, v in enumerate(vec)] for n, vec in per_frame.items()}

    pairs: list[dict[str, Any]] = []
    degenerate = [n for n, vec in per_frame.items() if max(vec) == min(vec)]
    for i, a in enumerate(names):
        for b in names[i + 1 :]:
            rho = _pearson(per_frame[a], per_frame[b])
            pairs.append({"a": a, "b": b, "rho": None if rho is None else round(rho, 6)})
    rhos = [p["rho"] for p in pairs if p["rho"] is not None]
    return (sum(rhos) / len(rhos) if rhos else None), pairs, degenerate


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
    """K_eff = K / (1 + (K-1)ρ)，夹在 [1, K]。

    ρ=0 时等于 K，ρ=1 时塌到 1。负相关时公式会给出 > K 的值——
    数学上「负相关比独立提供更多信息」，但**报出 K_eff=30 对 K=5 是荒谬的**，
    有效视角数不可能超过视角数本身。所以上界夹到 K。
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
    return min(float(k), max(1.0, k / denom))


def frame_error_correlation(
    cases: Sequence[HiveCase],
    *,
    frames: Sequence[Frame] = FRAMES,
    worker: MechanicalWorker | None = None,
    threshold: float = 0.5,
    binary: bool = False,
) -> CorrelationReport:
    """逐对计算视角之间「一起错」的相关。

    默认用**分数向量**的 Pearson 相关：这 8 道题上没有任何格子拿满分，
    二元判错会让每个视角都变成常量全错，相关无从谈起（实测 5/5 退化）。

    `binary=True` 时退回二元判错（score < 1.0），只作诊断用。
    """
    if not binary:
        rho_mean, pairs, degenerate = score_correlation(cases, frames=frames, worker=worker, center=True)
        rho_raw, _, _ = score_correlation(cases, frames=frames, worker=worker, center=False)
        k = len(frames)
        if rho_mean is None:
            return CorrelationReport(
                n_cases=len(cases),
                k=k,
                rho_mean=None,
                rho_max=None,
                rho_raw=rho_raw,
                k_eff=None,
                pairs=pairs,
                degenerate=degenerate,
                identifiable=False,
                verdict=("ρ 无法估计：分数向量方差为 0（有视角在全部题上同分）。此时任何 K_eff 都是编的。"),
            )
        rhos = [p["rho"] for p in pairs if p["rho"] is not None]
        kde = k_effective(k, rho_mean)

        # 可识别性：去不去难度均值给出相反结论时，就不该报单一答案。
        kde_raw = None if rho_raw is None else k_effective(k, rho_raw)
        identifiable = True
        if kde_raw is not None:
            below = kde < 2.0
            below_raw = kde_raw < 2.0
            if below != below_raw:
                identifiable = False
                verdict = (
                    f"ρ 不可识别：扣难度均值后 K_eff={kde:.2f}，不扣则 K_eff={kde_raw:.2f}，"
                    f"两种合理建模给出相反结论（ρ={rho_mean:+.3f} vs {rho_raw:+.3f}）。"
                    f"样本只有 {len(cases)} 题、K={k}，这个量的估计量本身不是不变统计量。"
                    "扩题库到 30+ 再谈，现在不要引用任何单个数。"
                )
                return CorrelationReport(
                    n_cases=len(cases),
                    k=k,
                    rho_mean=rho_mean,
                    rho_max=max(rhos) if rhos else None,
                    rho_raw=rho_raw,
                    k_eff=kde,
                    pairs=pairs,
                    degenerate=degenerate,
                    identifiable=False,
                    verdict=verdict,
                )

        if kde < 2.0:
            verdict = f"K_eff={kde:.2f} < 2：视角高度同错，蜂巢是换皮的 Self-Consistency"
        elif kde < k - 0.5:
            verdict = f"K_eff={kde:.2f}（K={k}）：视角有部分独立信息，但没有全额兑现"
        else:
            verdict = f"K_eff={kde:.2f} ≈ K={k}：视角误差基本独立，架构前提成立"
        if rho_mean > 0.5:
            verdict += "；ρ>0.5，视角同错程度过高"
        return CorrelationReport(
            n_cases=len(cases),
            k=k,
            rho_mean=rho_mean,
            rho_max=max(rhos) if rhos else None,
            rho_raw=rho_raw,
            k_eff=kde,
            pairs=pairs,
            degenerate=degenerate,
            identifiable=identifiable,
            verdict=verdict,
        )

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
    pairs = []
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
    degenerate = [n for n, vec in per_frame.items() if all(vec) or not any(vec)]
    if not rhos:
        detail = ""
        if degenerate:
            detail = (
                f"退化的视角：{', '.join(degenerate)}"
                f"（{len(degenerate)}/{len(names)} 个视角在全部 {len(cases)} 题上表现相同）。"
                "这不是题库难度问题，是格子实现问题——它们各自全错，彼此之间没有可估的相关。"
            )
        return CorrelationReport(
            n_cases=len(cases),
            k=len(names),
            rho_mean=None,
            rho_max=None,
            k_eff=None,
            pairs=pairs,
            n_undefined=n_undefined,
            degenerate=degenerate,
            verdict=("ρ 无法估计：至少一个视角的错误向量是常量（全对或全错）。" + detail),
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
    elif not corr.identifiable:
        blockers.append("ρ 不可识别：两种合理建模给出相反结论，先扩题库再谈")
    elif corr.k_eff < 2.0:
        blockers.append(f"K_eff={corr.k_eff:.2f} < 2：视角退化成多采样")
    if corr.identifiable and corr.rho_mean is not None and corr.rho_mean > rho_threshold:
        blockers.append(f"ρ_mean={corr.rho_mean:.3f} > {rho_threshold}：视角误差不够独立")

    notes.append("阶梯已定义，但真跑需要接模型；规则格子只能验证链路")
    notes.append("未做：视角 vs 模型的交叉验证（同一视角换个模型，误差是否还相关）")

    # 仪器校准：ρ 这条路本身已经走不通，必须在这里说清楚
    from .hive_calibration import instrument_report

    inst = instrument_report(seed=0)
    if not inst["usable"]:
        notes.append(
            "ρ 仪器不可用（见 hive_calibration.instrument_report）："
            f"即便 40 题、120 次重复，注入 ρ=0 仍被估成 {inst['recovery'][0]['recovered_mean']:+.3f}。"
            "题目难度与视角共同成分不可分，加题修不好。K_eff 不可测——不要引用任何 ρ 数值。"
        )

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
