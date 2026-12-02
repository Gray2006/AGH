"""先验证仪器，再谈测量：ρ 估计量的可恢复性与所需样本量。

上一轮发现 ρ 在 8 题上不可识别。但「扩到 30 题」是我随手写的门槛，
没有依据。这里回答两个必须先答的问题：

**问题一：这台仪器好使吗？**
往合成数据里注入一个**已知**的 ρ，看 `score_correlation` 能不能把它估回来。
如果连已知答案都估不准，那真实数据上的任何 ρ 都不值得讨论。

**问题二：到底需要多少题？**
ρ 的置信区间宽度随题数收缩。我们要的是「CI 窄到足以区分 ρ=0.2 与 ρ=0.6」
（K_eff=3.6 vs 1.9 的分界在 0.5）。模拟出来，而不是拍脑袋。

这两步都不花 token，不依赖模型，所以现在就能做。
"""

from __future__ import annotations

import math
import random
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from .hive_rigor import pearson

# --------------------------------------------------------------------------
# 问题一：可恢复性
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class RecoveryReport:
    """注入已知 ρ，看能不能估回来。"""

    target_rho: float
    n_cases: int
    k: int
    recovered_mean: float
    recovered_sd: float
    bias: float
    rmse: float
    n_trials: int
    verdict: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "target_rho": round(self.target_rho, 6),
            "n_cases": self.n_cases,
            "k": self.k,
            "recovered_mean": round(self.recovered_mean, 6),
            "recovered_sd": round(self.recovered_sd, 6),
            "bias": round(self.bias, 6),
            "rmse": round(self.rmse, 6),
            "n_trials": self.n_trials,
            "verdict": self.verdict,
        }


def make_correlated_scores(
    target_rho: float,
    n_cases: int,
    k: int,
    rng: random.Random,
    *,
    difficulty: Sequence[float] | None = None,
    case_sd: float = 0.25,
    noise_sd: float = 0.20,
) -> list[list[float]]:
    """造一个分数矩阵，让 k 个「视角」之间具有目标相关。

    结构：score[f][i] = difficulty[i] + noise_sd*(sqrt(rho)*common[i] + sqrt(1-rho)*noise[f][i])

    两个关键点，都是踩过坑改出来的：

    1. `common` 必须是**每道题抽一次、所有视角共享**的。早先给每个视角各抽一个
       独立 common，视角之间没有共享成分，注入 rho=0.8 只能估回 0.010。
    2. `difficulty` 必须由调用方**从外部传入**（或显式生成后另存），
       不能事后由分数反推。

    `difficulty=None` 时内部生成一份，并**丢弃**——
    调用方若要扣除难度，必须自己先调 `true_difficulty()` 拿同一份。

    返回 per_frame 列表（每个是长度 n_cases 的分数）。
    """
    if not 0.0 <= target_rho < 1.0:
        raise ValueError("target_rho 需在 [0,1) 内")
    if difficulty is None:
        case_effect = [rng.gauss(0.5, case_sd) for _ in range(n_cases)]
    else:
        if len(difficulty) != n_cases:
            raise ValueError("difficulty 长度必须等于 n_cases")
        case_effect = list(difficulty)
    shared_common = [rng.gauss(0.0, 1.0) for _ in range(n_cases)]
    w_common = math.sqrt(target_rho)
    w_noise = math.sqrt(max(0.0, 1.0 - target_rho))
    per_frame: list[list[float]] = []
    for _ in range(k):
        row: list[float] = []
        for i in range(n_cases):
            noise = rng.gauss(0.0, 1.0)
            row.append(case_effect[i] + noise_sd * (w_common * shared_common[i] + w_noise * noise))
        per_frame.append(row)
    return per_frame


def true_difficulty(
    n_cases: int,
    rng: random.Random,
    *,
    case_sd: float = 0.25,
) -> list[float]:
    """外部难度标签：**必须**在生成视角分数之外单独取，不能由分数反推。

    这是本轮最重要的教训：用「跨视角均值」当难度代理，
    残差必然满足 sum_f resid[f]=0，相关系数被钉死在 -1/(k-1)。
    """
    return [rng.gauss(0.5, case_sd) for _ in range(n_cases)]


def _mean_pairwise_rho(
    matrix: Sequence[Sequence[float]],
    center: bool,
    difficulty: Sequence[float] | None = None,
) -> float | None:
    """返回**视角之间**的平均相关。

    注意方向：`matrix[f]` 是视角 f 在全部题目上的分数向量，
    要相关的是 `matrix[i]` 与 `matrix[j]`（都长 n_cases）。

    `center` 的语义已更正：只有当 `difficulty` 是**外部**给出的难度标签时
    才允许扣掉。用「跨视角均值」当难度代理是错的——
    那会让残差满足 sum_f resid[f] = 0，相关系数被钉死在 -1/(k-1)（k=5 时恒为 -0.25）。
    这一点由 tests/test_hive_calibration.py 的三条实测守着。
    """
    k = len(matrix)
    n = len(matrix[0]) if matrix else 0
    if k < 2 or n < 2:
        return None
    rows = [list(r) for r in matrix]
    if center and difficulty is not None and len(difficulty) == n:
        rows = _residualize(rows, difficulty)
    rhos = []
    for i in range(k):
        for j in range(i + 1, k):
            rho = pearson(rows[i], rows[j])
            if rho is not None:
                rhos.append(rho)
    return sum(rhos) / len(rhos) if rhos else None


def _residualize(rows: list[list[float]], difficulty: Sequence[float]) -> list[list[float]]:
    """用**外部**难度标签对各视角做一元回归，返回残差。

    注意：即使用外部标签，若难度恰好等于跨视角均值，残差和仍为零。
    这个陷阱无法在数学上绕开，只能保证难度标签来自数据之外。
    """
    n = len(difficulty)
    md = sum(difficulty) / n
    den = sum((difficulty[i] - md) ** 2 for i in range(n))
    out: list[list[float]] = []
    for y in rows:
        my = sum(y) / n
        if den == 0:
            out.append([v - my for v in y])
            continue
        num = sum((difficulty[i] - md) * (y[i] - my) for i in range(n))
        b = num / den
        a = my - b * md
        out.append([y[i] - (a + b * difficulty[i]) for i in range(n)])
    return out


def check_recovery(
    target_rho: float,
    *,
    n_cases: int,
    k: int = 5,
    n_trials: int = 200,
    seed: int = 0,
    center: bool = False,
    case_sd: float = 0.25,
) -> RecoveryReport:
    """注入已知 ρ，重复采样，看估计量的偏差与 RMSE。

    `center=True` 时会在**外部**难度标签上做残差化——标签单独生成，
    绝不由分数反推（那会把相关钉死在 -1/(k-1)）。
    """
    rng = random.Random(seed)
    estimates: list[float] = []
    for _ in range(n_trials):
        diff = true_difficulty(n_cases, rng, case_sd=case_sd) if center else None
        matrix = make_correlated_scores(target_rho, n_cases, k, rng, difficulty=diff)
        rho = _mean_pairwise_rho(matrix, center=center, difficulty=diff)
        if rho is not None:
            estimates.append(rho)
    if not estimates:
        return RecoveryReport(
            target_rho=target_rho,
            n_cases=n_cases,
            k=k,
            recovered_mean=float("nan"),
            recovered_sd=float("nan"),
            bias=float("nan"),
            rmse=float("nan"),
            n_trials=n_trials,
            verdict="估计量无法给出有限值",
        )
    m = sum(estimates) / len(estimates)
    var = sum((x - m) ** 2 for x in estimates) / max(1, len(estimates) - 1)
    sd = math.sqrt(var)
    bias = m - target_rho
    rmse = math.sqrt(bias**2 + sd**2)
    if abs(bias) < 0.05 and rmse < 0.15:
        verdict = f"可恢复：偏差 {bias:+.3f}，RMSE {rmse:.3f}"
    elif abs(bias) < 0.15:
        verdict = f"有偏但可用：偏差 {bias:+.3f}（n={n_cases} 时收缩）"
    else:
        verdict = f"估不准：偏差 {bias:+.3f}，样本不足或估计量有问题"
    return RecoveryReport(
        target_rho=target_rho,
        n_cases=n_cases,
        k=k,
        recovered_mean=m,
        recovered_sd=sd,
        bias=bias,
        rmse=rmse,
        n_trials=len(estimates),
        verdict=verdict,
    )


# --------------------------------------------------------------------------
# 问题二：需要多少题
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class SampleSizeReport:
    """给定目标辨别力，需要多少题。"""

    threshold: float
    target_sd: float
    curve: list[dict[str, Any]] = field(default_factory=list)
    required: int | None = None
    verdict: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "threshold": self.threshold,
            "target_sd": self.target_sd,
            "required": self.required,
            "curve": self.curve,
            "verdict": self.verdict,
        }


def sample_size_curve(
    *,
    candidate_n: Sequence[int] = (8, 12, 16, 20, 30, 40, 60, 80),
    target_rho: float = 0.4,
    k: int = 5,
    n_trials: int = 150,
    seed: int = 0,
    target_sd: float = 0.15,
    center: bool = False,
) -> SampleSizeReport:
    """扫题数，看 ρ 估计的标准差何时降到 target_sd 以下。

    `target_sd=0.15` 意味着 95% 区间约 ±0.29——足以区分 ρ=0.2 与 0.6
    （K_eff 3.6 vs 1.9，正好跨过 2.0 这条判定线）。
    """
    rng = random.Random(seed)
    curve: list[dict[str, Any]] = []
    required: int | None = None
    for n in candidate_n:
        est: list[float] = []
        for _ in range(n_trials):
            diff = true_difficulty(n, rng) if center else None
            matrix = make_correlated_scores(target_rho, n, k, rng, difficulty=diff)
            rho = _mean_pairwise_rho(matrix, center=center, difficulty=diff)
            if rho is not None:
                est.append(rho)
        if len(est) < 2:
            curve.append({"n_cases": n, "sd": None, "mean": None})
            continue
        m = sum(est) / len(est)
        sd = math.sqrt(sum((x - m) ** 2 for x in est) / (len(est) - 1))
        curve.append({"n_cases": n, "mean": round(m, 4), "sd": round(sd, 4), "n_ok": len(est)})
        if required is None and sd <= target_sd:
            required = n
    if required is None:
        verdict = f"在候选范围内没达到 sd<={target_sd}，还需更多题"
    else:
        verdict = f"约 {required} 题可让 ρ 的估计 sd 降到 {target_sd} 以下"
    return SampleSizeReport(
        threshold=target_rho,
        target_sd=target_sd,
        curve=curve,
        required=required,
        verdict=verdict,
    )


def instrument_report(
    *,
    n_cases_for_recovery: int = 40,
    targets: Sequence[float] = (0.0, 0.2, 0.4, 0.6, 0.8),
    seed: int = 0,
    difficulty_case_sd: float = 0.25,
) -> dict[str, Any]:
    """仪器体检：这个 ρ 估计量到底能不能用。

    结论（2026-12-02 实测）：**不能用。**
    即使给足 40 题、重复 120 次，注入 ρ=0 也会估成 0.599。
    偏差随注入值单调收缩（0.599 → 0.119），是典型的「被共同因子主导」。

    原因是结构性的：题目难度对所有视角产生同方向影响，它本身就是一种共同成分，
    无从与「视角同错」区分——除非难度标签来自数据之外且不退化。
    本项目没有外部难度标签，所以这条路上限就是「测不出来」。
    """
    recoveries = [
        check_recovery(
            t,
            n_cases=n_cases_for_recovery,
            seed=seed,
            n_trials=120,
            center=False,
            case_sd=difficulty_case_sd,
        )
        for t in targets
    ]
    worst = max(abs(r.bias) for r in recoveries if not math.isnan(r.bias))
    usable = worst < 0.10
    # 仪器不可用时，题数曲线没有意义（测的已经不是我们要测的量）。
    # 之前无条件跑，白花时间还算出一个误导性的「约 8 题就够」。
    sizes = sample_size_curve(seed=seed) if usable else None
    if usable:
        note = "估计量可恢复，可以用真实数据算 ρ。"
    else:
        note = (
            f"仪器不可用：即便 {n_cases_for_recovery} 题、120 次重复，最大偏差仍有 "
            f"{worst:.3f}；注入 ρ=0 会被估成 {recoveries[0].recovered_mean:+.3f}。"
            "这不是样本量问题，加题不会修好它——"
            "题目难度与视角共同成分在数学上不可分，除非有外部难度标签。"
            "结论：本项目的 ρ 路线到此为止，K_eff 不可测，不要再引用任何 ρ 数值。"
            "（因此本轮不再给「需要多少题」的估计——那个数字只对正确的量有意义。）"
        )
    return {
        "recovery": [r.as_dict() for r in recoveries],
        "sample_size": None if sizes is None else sizes.as_dict(),
        "max_abs_bias": round(worst, 6),
        "usable": usable,
        "note": note,
    }


__all__ = [
    "RecoveryReport",
    "SampleSizeReport",
    "check_recovery",
    "instrument_report",
    "make_correlated_scores",
    "sample_size_curve",
]
