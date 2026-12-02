"""视角消融：结论依赖的是「多视角」这个前提，还是「合并规则」？

这是整套架构最容易被自己骗的地方，所以拆成三个层次来问：

**第一层：换掉整套视角，结论翻不翻？**
`gestalt`（五条格式塔原则）vs `abstraction`（数据流/控制流/错误流/归属/代价）。
两套视角共格数、共合并规则，只换内容。如果换掉就掉分，赢的是视角选择，不是架构。

**第二层：多样性本身有用吗？**
`heterogeneous`（五个不同视角）vs `homogeneous`（同一个视角复制五份）。
这一层最关键。如果五份同视角和五个不同视角得分一样，那「多视角」是空话，
真正起作用的只是「多次采样 + 筛」——而后者不需要格式塔。

**第三层：提示文本有用吗？**
`gestalt` vs `gestalt-relabeled`（策略不动，原则名换成中性词）
vs `gestalt-shuffled`（名字不动，策略打乱）。
第三层只在**真模型**上才有意义：规则格子根本不读文本，所以这两臂必然同分。
规则格子上的这个「必然同分」本身就是一条结论——它说明规则格子测不出文本效应，
不能拿它冒充「文本不重要」。
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from typing import Any

from .evalstats import bootstrap_pvalue, holm, paired_bootstrap_ci
from .hive import ABSTRACTION_FRAMES, FRAMES, Frame, HiveConfig
from .hive_experiment import HiveArm, HiveCase, score_reading
from .hive_rule import MechanicalWorker


@dataclass(frozen=True)
class AblationArm:
    """视角集的一个变体。"""

    name: str
    frames: Sequence[Frame]
    description: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "frames": [f.name for f in self.frames],
            "modes": [f.mode for f in self.frames],
            "distinct_modes": len({f.mode for f in self.frames}),
        }


@dataclass(frozen=True)
class AblationResult:
    arms: list[AblationArm]
    means: dict[str, float]
    comparisons: list[dict[str, Any]]
    notes: list[str] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "arms": [a.as_dict() for a in self.arms],
            "means": {k: round(v, 6) for k, v in self.means.items()},
            "comparisons": self.comparisons,
            "notes": list(self.notes),
        }

    def delta(self, arm: str, baseline: str) -> dict[str, Any] | None:
        for c in self.comparisons:
            if c["arm"] == arm and c["baseline"] == baseline:
                return c
        return None

    @property
    def verdicts(self) -> dict[str, str]:
        """三条分层结论，各自独立判断，不合并成一句好听的话。"""
        out: dict[str, str] = {}
        swap = self.delta("abstraction", "gestalt")
        if swap is None:
            out["换视角"] = "无数据"
        elif swap["significant"] and swap["delta_mean"] < 0:
            out["换视角"] = "掉分且显著 → 结论依赖格式塔视角，不是机制"
        else:
            out["换视角"] = "不掉分 → 机制不绑死在格式塔视角上"

        div = self.delta("gestalt", "homogeneous")
        if div is None:
            out["多样性"] = "无数据"
        elif div["significant"] and div["delta_mean"] > 0:
            out["多样性"] = "多视角显著优于同视角复制 → 多样性有价值"
        elif div["significant"] and div["delta_mean"] < 0:
            out["多样性"] = "多视角反而更差 → 合并规则被多样性拖累了"
        else:
            out["多样性"] = "与同视角复制无显著差别 → 多样性不是关键，别把它当卖点"

        txt = self.delta("gestalt", "gestalt-relabeled")
        if txt is None:
            out["提示文本"] = "无数据"
        elif abs(txt["delta_mean"]) < 1e-9:
            out["提示文本"] = "规则格子上必然同分（格子不读文本），此臂只能给真模型跑"
        else:
            out["提示文本"] = f"差 {txt['delta_mean']:+.4f}"
        return out


def shuffled_modes(frames: Sequence[Frame]) -> tuple[Frame, ...]:
    """保留名字与提示文本，把计算策略轮流挪一位。"""
    modes = [f.mode for f in frames]
    rotated = modes[1:] + modes[:1]
    return tuple(replace(f, mode=m) for f, m in zip(frames, rotated, strict=True))


_RELABELS = (
    ("邻近", "同现"),
    ("相似", "同形"),
    ("连续", "串联"),
    ("闭合", "缺口"),
    ("图形/背景", "主次"),
)


def relabeled(frames: Sequence[Frame]) -> tuple[Frame, ...]:
    """策略不动，只换原则名与提问方式：测「格式塔」这个词本身有没有在起作用。"""
    mapping = dict(_RELABELS)
    out = []
    for frame in frames:
        out.append(
            replace(
                frame,
                name=f"{frame.name}-relabeled",
                principle=mapping.get(frame.principle, frame.principle),
                question=f"{frame.question}（换个说法）",
            )
        )
    return tuple(out)


def homogeneous(frames: Sequence[Frame]) -> tuple[Frame, ...]:
    """同一个视角复制 N 份：唯一的变量是「还有没有别的视角」。"""
    base = frames[0]
    return tuple(replace(base, name=f"{base.name}-copy{i}") for i in range(len(frames)))


def _run_arm(arm: AblationArm, cases: Sequence[HiveCase], worker: MechanicalWorker, cfg: HiveConfig) -> list[float]:
    exp_arm = HiveArm(name=arm.name, workers=[worker], frames=arm.frames, cfg=cfg)
    return [exp_arm.run(case).score for case in cases]


def _arm_signature(arm: AblationArm) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """视角集的指纹：名字 + 策略。

    `gestalt` 与 `heterogeneous` 用的是同一套视角，指纹相同——
    没有这一层缓存，它们会各跑一遍完整链路，白花一倍时间，
    而且两次结果在浮点上可能不逐位相等，给后续配对比较埋隐患。
    """
    return (tuple(f.name for f in arm.frames), tuple(f.mode for f in arm.frames))


def run_frame_ablation(
    cases: Sequence[HiveCase],
    *,
    worker: MechanicalWorker | None = None,
    variants: Sequence[AblationArm] | None = None,
    resamples: int = 2_000,
    max_rounds: int = 3,
) -> AblationResult:
    """跑全部变体，两两配对比较，Holm 校正。

    相同视角集只跑一次（见 `_arm_signature`）。
    """
    worker = worker or MechanicalWorker()
    arms = list(variants) if variants is not None else default_variants()
    cfg = HiveConfig(max_rounds=max_rounds)

    cache: dict[tuple[tuple[str, ...], tuple[str, ...]], list[float]] = {}
    per_arm: dict[str, list[float]] = {}
    for arm in arms:
        sig = _arm_signature(arm)
        if sig not in cache:
            cache[sig] = _run_arm(arm, cases, worker, cfg)
        per_arm[arm.name] = cache[sig]
    means = {k: (sum(v) / len(v) if v else 0.0) for k, v in per_arm.items()}

    pairs: list[tuple[str, str]] = []
    names = list(per_arm)
    for i, a in enumerate(names):
        for b in names[i + 1 :]:
            pairs.append((a, b))

    pending: list[tuple[str, str, Any, float]] = []
    for a, b in pairs:
        diffs = [x - y for x, y in zip(per_arm[a], per_arm[b], strict=True)]
        if len(diffs) < 2:
            continue
        pending.append(
            (
                a,
                b,
                paired_bootstrap_ci(diffs, resamples=resamples, seed=0),
                bootstrap_pvalue(diffs, resamples=resamples, seed=0),
            )
        )

    comparisons: list[dict[str, Any]] = []
    if pending:
        corrected = holm([p for *_, p in pending], alpha=0.05)
        by_index = {idx: (threshold, reject) for idx, threshold, reject in corrected}
        for i, (a, b, ci, p) in enumerate(pending):
            threshold, reject = by_index[i]
            comparisons.append(
                {
                    "arm": a,
                    "baseline": b,
                    "delta_mean": round(ci.mean, 6),
                    "lo": round(ci.lo, 6),
                    "hi": round(ci.hi, 6),
                    "p_value": round(p, 6),
                    "holm_threshold": round(threshold, 6),
                    "significant": reject,
                }
            )

    notes: list[str] = []
    modes = [len({f.mode for f in a.frames}) for a in arms]
    if len(set(modes)) == 1:
        notes.append(f"所有臂都有 {modes[0]} 种不同计算策略：这轮消融只测了框架文本，没测策略多样性")
    return AblationResult(arms=arms, means=means, comparisons=comparisons, notes=notes)


def default_variants() -> list[AblationArm]:
    """默认消融臂。

    注意 `gestalt` 本身就是「五个不同视角」，所以不再单列一个
    `heterogeneous` 同义臂——那只会让同一组数字出现两次，
    在多重比较里被重复计入，是伪影不是证据。
    """
    return [
        AblationArm("gestalt", FRAMES, "五条格式塔原则（主视角集，即异质五视角）"),
        AblationArm("abstraction", ABSTRACTION_FRAMES, "数据流/控制流/错误流/归属/代价（完全不同的划分）"),
        AblationArm("homogeneous", homogeneous(FRAMES), "同一个视角复制五份：没有多样性"),
        AblationArm("gestalt-shuffled", shuffled_modes(FRAMES), "名字与提示不动，计算策略打乱"),
        AblationArm("gestalt-relabeled", relabeled(FRAMES), "策略不动，原则名换成中性词"),
    ]


def mode_mix_variants() -> list[AblationArm]:
    """只动「有几种不同策略」这一个变量，其余全同。"""
    return [
        AblationArm("mix-5", FRAMES, "五种不同策略"),
        AblationArm(
            "mix-3",
            (FRAMES[0], FRAMES[1], FRAMES[3]),
            "三种不同策略（格数少两个，公平性上要一起看）",
        ),
        AblationArm(
            "mix-2",
            (FRAMES[0], FRAMES[3]),
            "两种不同策略",
        ),
        AblationArm(
            "mix-1x5",
            homogeneous(FRAMES),
            "一种策略复制五份（与 mix-5 同格数，只差多样性）",
        ),
        AblationArm(
            "mix-2x5",
            (FRAMES[0], FRAMES[0], FRAMES[0], FRAMES[3], FRAMES[3]),
            "两种策略共五份（与 mix-5 同格数，中间档）",
        ),
    ]


def single_case_diagnostic(case: HiveCase, frames: Sequence[Frame]) -> dict[str, Any]:
    """单题诊断：每个视角各挑了什么，用来人工确认是不是真的换了读法。"""
    worker = MechanicalWorker()
    out: dict[str, Any] = {"case_id": case.case_id, "key_items": list(case.key_items), "frames": []}
    for frame in frames:
        reading = worker.read(case.material, frame)
        out["frames"].append(
            {
                "name": frame.name,
                "mode": frame.mode,
                "figure": list(reading.figure),
                "gaps": list(reading.gaps),
                "score": round(score_reading(reading.figure, reading.gaps, case).score, 4),
            }
        )
    return out


__all__ = [
    "AblationArm",
    "AblationResult",
    "default_variants",
    "homogeneous",
    "mode_mix_variants",
    "relabeled",
    "run_frame_ablation",
    "shuffled_modes",
    "single_case_diagnostic",
]
