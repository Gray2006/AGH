"""格式塔蜂巢链路的对照实验：单体读法 vs 蜂巢读法。

要回答的问题只有一个：

> 同样的材料、同样的模型，把一个视角跑一遍，和让多个格式塔视角各跑一遍再合并，
> 哪个读出的**形状**更接近人工标注的答案？

对照组刻意做成「单体但同样多次调用」的形态：单体的预算不比蜂巢少，
所以差距只能来自视角差异与合并规则，而不是「蜂巢调用次数更多」。
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from .evalstats import Interval, bootstrap_pvalue, holm, paired_bootstrap_ci
from .hive import (
    FRAMES,
    Frame,
    GestaltReading,
    HiveConfig,
    HiveWorker,
    run_hive_chain,
)


@dataclass(frozen=True)
class HiveCase:
    """一道读法题：材料 + 人工标注的关键项 + 应当被看见的缺口。"""

    case_id: str
    material: str
    key_items: tuple[str, ...]
    """人工判定「必须当前景」的项。漏掉就是没看见。"""
    open_gaps: tuple[str, ...] = ()
    """人工判定的未闭合处。合并后共缺口命中多少，单独记分。"""
    note: str = ""


@dataclass(frozen=True)
class CaseScore:
    case_id: str
    arm: str
    recall: float
    gap_recall: float
    precision: float
    score: float

    def as_dict(self) -> dict[str, Any]:
        return {
            "case_id": self.case_id,
            "arm": self.arm,
            "recall": round(self.recall, 6),
            "gap_recall": round(self.gap_recall, 6),
            "precision": round(self.precision, 6),
            "score": round(self.score, 6),
        }


def score_reading(figure: Sequence[str], gaps: Sequence[str], case: HiveCase) -> CaseScore:
    """形状分：关键项召回与误报的平衡。

    **v5.0 之后的修正**：原来是 `0.75*recall + 0.25*precision`，实测这个权重
    会让「把所有候选都当前景」拿到 0.698 —— 无视角基线只要报得够多，
    recall 就能刷到 0.84，而 precision 掉到 0.26 几乎不受罚。
    这不是在测「看得准不准」，是在测「报得够不够多」，衡量对象因此偏了。

    改成 F1 形式：recall 与 precision 的**调和平均**。
    好处是两边都要顾：全报拿不到高分（precision 低），少报也拿不到（recall 低）。
    这不是调参讨好某一方——F1 在这里是「判断质量」的天然度量，
    因为格式塔读法的核心主张就是**知道什么该退到背景**，
    而「大量报出」恰恰是这个主张的反面。

    - recall：人工关键项里被当前景的比例
    - precision：报出来的项里命中关键项的比例
    - gap_recall：人工缺口有没有被报出来。**不进分数**，只作诊断——
      缺口是链条的转向信号，不是这一层的成绩单。
    """
    keys = set(case.key_items)
    seen = set(figure)
    recall = (len(keys & seen) / len(keys)) if keys else 1.0
    precision = (len(keys & seen) / len(seen)) if seen else 0.0
    gap_hit = 1.0 if _gap_hit(gaps, case.open_gaps) else 0.0
    score = (2 * recall * precision / (recall + precision)) if (recall + precision) > 0 else 0.0
    return CaseScore(
        case_id=case.case_id,
        arm="",
        recall=recall,
        gap_recall=gap_hit,
        precision=precision,
        score=score,
    )


def _gap_hit(gaps: Sequence[str], keywords: Sequence[str]) -> bool:
    """缺口是否被看见：报出的缺口与人工标注有实质词重合。

    ## 这里修过一个方向错误

    原实现是单方向的：

        any(k in blob for k in keywords)

    `k` 是人工标注的**整句**（如「被 kill 之后请求文件由谁清理」），
    `blob` 是把报出的缺口拼起来。而机械格子报出的是**术语词**
    （`kill`、`results`、`请求`、`子进程`）。
    整句永远不会出现在短词串里，所以这个判据**结构性不可能命中**。

    实测：原判据在 V1 上 0/32，改成双向后 13/32（40.6%）。
    也就是说，之前所有 `gap_recall` 记的 0 都是判据失效，不是机制失效。

    **这条教训和「查 agreed_figure 得出合并零命中」是同一类：**
    评测代码自己的口径错了，会让人把「测不出」当成「没有」。
    """
    if not keywords:
        return True
    blob = " ".join(gaps)
    for k in keywords:
        if k in blob:
            return True
        # 反向：报出的术语词出现在标注里（报出的是词，标注是句）
        for g in gaps:
            if len(g) >= 2 and g in k:
                return True
    return False


@dataclass(frozen=True)
class HiveArm:
    """一个实验臂：单体单视角、单体无视角、或蜂巢多视角。"""

    name: str
    workers: Sequence[HiveWorker]
    frames: Sequence[Frame] = FRAMES
    single_frame: Frame | None = None
    """给单体臂用：只跑这一个视角。"""
    repeats: int = 1
    """单体臂重复几次。设成与蜂巢格数相同，就能把「调用更多」与「视角不同」分开。"""
    plain_worker: HiveWorker | None = None
    """给了它就走「无视角朴素读法」分支，用它自带的 read_plain。"""
    union_only: bool = False
    """只取并集、不过格式塔合并：用来检验「合并规则」本身有没有额外价值。"""
    vote_only: bool = False
    """多数投票：逐项过半才算前景。反证文献里单独解释增益的那个因子。"""
    unanimous_only: bool = False
    """全票通过才算前景：投票的最严形式，用来测「筛得越狠越好，还是越温和越好」。"""
    cfg: HiveConfig = field(default_factory=HiveConfig)

    def _votes(self, case: HiveCase) -> tuple[dict[str, int], dict[str, int], int]:
        figure_votes: dict[str, int] = {}
        gap_votes: dict[str, int] = {}
        n = 0
        for worker in self.workers:
            for frame in self.frames:
                reading = worker.read(case.material, frame)
                n += 1
                for item in set(reading.figure):
                    figure_votes[item] = figure_votes.get(item, 0) + 1
                for gap in set(reading.gaps):
                    gap_votes[gap] = gap_votes.get(gap, 0) + 1
        return figure_votes, gap_votes, n

    def run(self, case: HiveCase) -> CaseScore:
        if self.plain_worker is not None:
            plain = getattr(self.plain_worker, "read_plain", None)
            if plain is None:
                raise TypeError(f"{self.plain_worker.name} 没有 read_plain，不能当无视角基线")
            figs: list[str] = []
            gaps: list[str] = []
            for seed in range(max(1, self.repeats)):
                # 每次用不同 seed：否则重复 N 次只是把同一结果抄 N 遍，
                # N 倍成本等于 1 倍，成本对齐就名不副实。
                reading = plain(case.material, seed=seed)
                figs.extend(reading.figure)
                gaps.extend(reading.gaps)
            score = score_reading(figs, gaps, case)
        elif self.single_frame is not None:
            figs = []
            gaps = []
            for _ in range(max(1, self.repeats)):
                reading = self.workers[0].read(case.material, self.single_frame)
                figs.extend(reading.figure)
                gaps.extend(reading.gaps)
            score = score_reading(figs, gaps, case)
        elif self.vote_only or self.unanimous_only:
            figure_votes, gap_votes, n = self._votes(case)
            if self.unanimous_only:
                figure = [i for i, c in figure_votes.items() if c >= n]
                gaps = [g for g, c in gap_votes.items() if c >= n]
            else:
                figure = [i for i, c in figure_votes.items() if c * 2 > n]
                gaps = [g for g, c in gap_votes.items() if c * 2 > n]
            score = score_reading(figure, gaps, case)
        elif self.union_only:
            figs = []
            gaps = []
            for worker in self.workers:
                for frame in self.frames:
                    reading = worker.read(case.material, frame)
                    figs.extend(reading.figure)
                    gaps.extend(reading.gaps)
            score = score_reading(figs, gaps, case)
        else:
            report = run_hive_chain(case.material, self.workers, frames=self.frames, cfg=self.cfg)
            final = report.final
            # 用 foreground 而不是 agreed+contested：后者会把「只被少数
            # 视角看见、但没有争议」的项丢掉，那等于偷偷退化成过半投票
            figure = list(final.foreground)
            score = score_reading(figure, final.open_gaps, case)
        return CaseScore(**{**score.__dict__, "arm": self.name})


@dataclass(frozen=True)
class HiveComparison:
    arm: str
    baseline: str
    delta: Interval
    p_value: float
    holm_threshold: float
    significant: bool

    def as_dict(self) -> dict[str, Any]:
        return {
            "arm": self.arm,
            "baseline": self.baseline,
            "delta": {"mean": self.delta.mean, "lo": self.delta.lo, "hi": self.delta.hi, "n": self.delta.n},
            "p_value": self.p_value,
            "holm_threshold": self.holm_threshold,
            "significant": self.significant,
        }


@dataclass(frozen=True)
class HiveExperimentReport:
    cases: int
    scores: list[CaseScore]
    means: dict[str, float]
    comparisons: list[HiveComparison]
    notes: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "cases": self.cases,
            "scores": [s.as_dict() for s in self.scores],
            "means": {k: round(v, 6) for k, v in self.means.items()},
            "comparisons": [c.as_dict() for c in self.comparisons],
            "notes": list(self.notes),
        }


def run_hive_experiment(
    arms: Sequence[HiveArm],
    cases: Sequence[HiveCase],
    *,
    baseline: str = "single",
    resamples: int = 2_000,
    alpha: float = 0.05,
) -> HiveExperimentReport:
    """逐题跑每个臂，配对比较，Holm 校正。

    配对单位是「题」而不是「调用」：同一道题上两臂的差分才是要检验的量。
    """
    if not arms:
        raise ValueError("至少需要一个实验臂")
    if not cases:
        raise ValueError("至少需要一道题")
    names = [a.name for a in arms]
    if baseline not in names:
        raise ValueError(f"基线 {baseline} 不在实验臂里：{names}")

    scores: list[CaseScore] = []
    per_arm: dict[str, list[float]] = {n: [] for n in names}
    notes: list[str] = []

    for case in cases:
        for arm in arms:
            try:
                score = arm.run(case)
            except Exception as exc:
                notes.append(f"{case.case_id}/{arm.name} 失败：{type(exc).__name__}: {exc}")
                per_arm[arm.name].append(0.0)
                scores.append(CaseScore(case.case_id, arm.name, 0.0, 0.0, 0.0, 0.0))
                continue
            per_arm[arm.name].append(score.score)
            scores.append(score)

    means = {n: (sum(v) / len(v) if v else 0.0) for n, v in per_arm.items()}

    base_scores = per_arm[baseline]
    pending: list[tuple[str, Interval, float]] = []
    for name in names:
        if name == baseline:
            continue
        deltas = [a - b for a, b in zip(per_arm[name], base_scores, strict=True)]
        if len(deltas) < 2:
            notes.append(f"{name} vs {baseline}：样本不足 2，跳过检验")
            continue
        pending.append(
            (
                name,
                paired_bootstrap_ci(deltas, resamples=resamples, seed=0),
                bootstrap_pvalue(deltas, resamples=resamples, seed=0),
            )
        )

    comparisons: list[HiveComparison] = []
    if pending:
        corrected = holm([p for *_, p in pending], alpha=alpha)
        by_index = {idx: (threshold, reject) for idx, threshold, reject in corrected}
        for i, (name, ci, p) in enumerate(pending):
            threshold, reject = by_index[i]
            comparisons.append(
                HiveComparison(
                    arm=name,
                    baseline=baseline,
                    delta=ci,
                    p_value=p,
                    holm_threshold=threshold,
                    significant=reject,
                )
            )

    return HiveExperimentReport(
        cases=len(cases),
        scores=scores,
        means=means,
        comparisons=comparisons,
        notes=notes,
    )


def union_arm(name: str, worker: HiveWorker, frames: Sequence[Frame] = FRAMES) -> HiveArm:
    """并集基线：所有视角都跑一遍，结果直接拼起来不合并。

    这是 v3.x 判死蜂巢时用的那种形态。留在这里是为了让「合并规则有没有用」
    永远有个对照组，而不是拿并集当蜂巢的成绩。
    """
    return HiveArm(name=name, workers=[worker], frames=frames, union_only=True)


def vote_arm(name: str, worker: HiveWorker, frames: Sequence[Frame] = FRAMES) -> HiveArm:
    """多数投票基线：逐项过半才算前景。

    反证文献（Choi et al. 2508.17536、元分析 2611.17610）里，
    多数投票单独解释了几乎全部增益。不把它放进对照组，等于没有对照组。
    """
    return HiveArm(name=name, workers=[worker], frames=frames, vote_only=True)


def unanimous_arm(name: str, worker: HiveWorker, frames: Sequence[Frame] = FRAMES) -> HiveArm:
    """全票基线：所有视角都报才算前景。投票的最严形式。"""
    return HiveArm(name=name, workers=[worker], frames=frames, unanimous_only=True)


def plain_arm(name: str, worker: HiveWorker, *, repeats: int = 1) -> HiveArm:
    """构造无视角基线：同样的调用次数，但不给任何图形/背景提示。"""
    return HiveArm(name=name, workers=[worker], plain_worker=worker, repeats=repeats)


def single_arm(name: str, worker: HiveWorker, frame: Frame | None = None, *, repeats: int = 1) -> HiveArm:
    """构造单体臂：只用一个视角；`repeats` 设成蜂巢格数即可对齐预算。"""
    return HiveArm(
        name=name,
        workers=[worker],
        single_frame=frame or FRAMES[0],
        repeats=repeats,
    )


def hive_arm(name: str, worker: HiveWorker, frames: Sequence[Frame] = FRAMES) -> HiveArm:
    """构造蜂巢臂：同一个 worker 换视角跑，避免把「模型不同」当成「视角不同」。"""
    return HiveArm(name=name, workers=[worker], frames=frames)


def baseline_reading(case: HiveCase, worker: HiveWorker, frame: Frame) -> GestaltReading:
    """调试用：看单体臂在一道题上到底读了什么。"""
    return worker.read(case.material, frame)


__all__ = [
    "CaseScore",
    "HiveArm",
    "HiveCase",
    "HiveComparison",
    "HiveExperimentReport",
    "baseline_reading",
    "hive_arm",
    "plain_arm",
    "run_hive_experiment",
    "score_reading",
    "single_arm",
    "unanimous_arm",
    "vote_arm",
]
