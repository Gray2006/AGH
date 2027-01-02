"""视角可学：让蜂巢自己决定「该用哪几个视角」。

**为什么这是 AGI 方向上的关键一步**

到 v5.1 为止，五个视角是**写死的**。这意味着：

- 它没有「技能获取」这回事——跑一万道题，视角集不变；
- 赢或输都由人预先选好的视角决定，系统本身不因经验变强；
- 这正好卡在 Chollet 判据的反面：AGI 的核心不是「会做什么」，
  而是「用多少先验、多少样本，学会做没做过的事」。

固定视角的系统，样本效率是 0——它不从经验里取任何东西。

**怎么学（不引入梯度，也不花钱）**

每个视角在每道题上都会被判分（`score_reading`）。把分数按视角聚合成**信任度**，
再用它决定下一轮用哪些视角。三种更新规则：

1. `uniform`：等权，等于 v5.1 行为（对照组，必须有）
2. `credit`：按历史平均分加权，好视角多给名额
3. `bandit`：UCB1 式——平均分 + 探索项。奖励高但试得少的视角会被重新拾起，
   防止某一个视角早期运气好就永久霸占名额

**为什么必须有 uniform 对照**

「学出来的视角集比固定视角好」这个结论，只有跟「同样多的视角、但不学」
对比才有意义。否则可能只是「视角变少了/变多了」带来的效果。
这是上一轮 `read_plain` 教训的延续：**基线选错，结论就是自欺**。

**边界**

- 学的是**视角的权重**，不是视角的内容。系统不会凭空发明新的计算策略，
  只会在已声明的策略池里重新分配注意力。这是刻意的：
  让它自由造策略，就没法判断增益来自学习还是来自搜索空间变大。
- 学到的权重**跨题保留**（这才是「经验」），但每道题的判分是独立的。
- 题库只有 8 道时，学出来的权重极可能是过拟合。所以这里同时提供
  `leave_one_out`：在 N-1 道题上学，在留出的那道题上测。
  只有留一法也赢，才算真学了东西。
"""

from __future__ import annotations

import math
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from .hive import FRAMES, Frame, GestaltReading
from .hive_experiment import HiveCase, score_reading

__all__ = [
    "STRATEGIES",
    "FrameCredit",
    "FrameLearner",
    "LearnedFrames",
    "learn_frames",
    "leave_one_out",
    "select_frames",
]


#: 学习策略。名字即文档，不接受「auto」这种含糊值。
STRATEGIES = ("uniform", "credit", "bandit")


@dataclass(frozen=True)
class FrameCredit:
    """一个视角的战绩。不是能力评分，只是「到目前为止它帮上忙的次数比例」。"""

    name: str
    tries: int = 0
    total: float = 0.0

    @property
    def mean(self) -> float:
        """历史平均分。tries=0 时返回 0，不返回 NaN——调用方要能安全比较。"""
        return (self.total / self.tries) if self.tries else 0.0

    def as_dict(self) -> dict[str, Any]:
        return {"name": self.name, "tries": self.tries, "mean": round(self.mean, 6)}


@dataclass
class FrameLearner:
    """按战绩给视角分配注意力。

    刻意做成**可复现**的：同样的题目顺序、同样的策略，得到同样的权重。
    带随机性的学习器在 8 道题上无法判断「增益来自学习还是来自噪声」。

    `explore` 只对 `bandit` 生效：它是 UCB1 的探索系数，
    越大越倾向尝试「试得少」的视角。设 0 就退化成纯贪心。
    """

    strategy: str = "credit"
    explore: float = 0.5
    credit: dict[str, FrameCredit] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.strategy not in STRATEGIES:
            raise ValueError(f"未知策略 {self.strategy!r}，可选 {STRATEGIES}")

    def observe(self, frame: Frame, score: float) -> None:
        """记一次战绩。score 是这道题上该视角的形状分（0–1）。"""
        cur = self.credit.get(frame.name) or FrameCredit(frame.name)
        self.credit[frame.name] = FrameCredit(
            name=frame.name,
            tries=cur.tries + 1,
            total=cur.total + max(0.0, min(1.0, score)),
        )

    def weight(self, frame: Frame) -> float:
        """这个视角此刻该占多少注意力。

        `uniform` 恒为 1：它是**对照组**，不是退化版本。
        `credit` 用平均分，但对没试过的视角给 0.5（中性），
        否则未探索的视角永远拿不到机会，学习会锁死在初始顺序上。
        """
        if self.strategy == "uniform":
            return 1.0
        cur = self.credit.get(frame.name)
        if cur is None or cur.tries == 0:
            return 0.5
        if self.strategy == "credit":
            return cur.mean
        # bandit：UCB1。总次数决定探索项的尺度。
        total_tries = sum(c.tries for c in self.credit.values()) or 1
        bonus = self.explore * math.sqrt(math.log(total_tries + 1) / cur.tries)
        return cur.mean + bonus

    def rank(self, frames: Sequence[Frame]) -> list[Frame]:
        """按权重降序排，同权重时保持声明顺序——可复现的必要条件。"""
        order = {f.name: i for i, f in enumerate(frames)}
        from .rust_preview import _runtime_status

        status = _runtime_status()
        if status and type(self) is FrameLearner and len(order) == len(frames) <= 65536:
            try:
                # Supply the host log value to avoid platform-specific libm tie changes.
                trials = sum(c.tries for c in self.credit.values()) or 1
                log_trials = math.log(trials + 1) if self.strategy == "bandit" else 0.
                rows = [(c.tries, c.total) if (c := self.credit.get(f.name)) else (0, 0.) for f in frames]
                indices = status.native.frame_order(rows, self.strategy, log_trials, self.explore)
                if len(indices) != len(frames) or set(indices) != set(range(len(frames))):
                    raise ValueError("invalid frame order")
                ranked = [frames[i] for i in indices]
            except (TypeError, ValueError, RuntimeError, OverflowError, AttributeError, IndexError):
                status.fallbacks += 1
            else:
                status.frame_rankings += 1
                return ranked
        return sorted(frames, key=lambda f: (-self.weight(f), order[f.name]))

    def as_dict(self) -> dict[str, Any]:
        return {
            "strategy": self.strategy,
            "explore": self.explore,
            "credit": [c.as_dict() for c in sorted(self.credit.values(), key=lambda c: c.name)],
        }


def select_frames(learner: FrameLearner, frames: Sequence[Frame], k: int) -> list[Frame]:
    """挑 k 个视角。k 必须 >= 1，且不超过池子大小。"""
    if k < 1:
        raise ValueError("k 至少是 1")
    return learner.rank(frames)[: min(k, len(frames))]


# --------------------------------------------------------------------------
# 跨题学习
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class LearnedFrames:
    """一次学习的结果：用哪些视角、各自战绩、以及学习曲线。"""

    strategy: str
    k: int
    frames: tuple[Frame, ...]
    learner: FrameLearner
    history: tuple[float, ...] = ()
    """每学完一道题后，当前选中的视角集在该题上的分数。用来看有没有在学。"""

    @property
    def frame_names(self) -> tuple[str, ...]:
        return tuple(f.name for f in self.frames)

    @property
    def improved(self) -> bool:
        """学习曲线是否整体向上。用首尾均值比较，不看单点。"""
        if len(self.history) < 4:
            return False
        half = len(self.history) // 2
        first = sum(self.history[:half]) / max(1, half)
        last = sum(self.history[half:]) / max(1, len(self.history) - half)
        return last > first

    def as_dict(self) -> dict[str, Any]:
        return {
            "strategy": self.strategy,
            "k": self.k,
            "frames": list(self.frame_names),
            "history": [round(x, 6) for x in self.history],
            "improved": self.improved,
            "learner": self.learner.as_dict(),
        }


def _frames_score(frames: Sequence[Frame], case: HiveCase, worker: Any) -> float:
    """用给定视角集读一道题，返回形状分。

    这里直接跑格子的合并，不走完整链条（单轮）：学习阶段要快，
    而且链条的 reframe 会把「视角选择」的效果和「迭代」的效果混在一起。
    """
    readings: list[GestaltReading] = []
    for frame in frames:
        try:
            readings.append(worker.read(case.material, frame))
        except Exception:
            continue
    if not readings:
        return 0.0
    from .hive import merge_readings

    merge = merge_readings(readings)
    figure = list(merge.foreground)
    return score_reading(figure, merge.open_gaps, case).score


def learn_frames(
    cases: Sequence[HiveCase],
    worker: Any,
    *,
    strategy: str = "credit",
    k: int = 5,
    pool: Sequence[Frame] | None = None,
    explore: float = 0.5,
    passes: int = 2,
) -> LearnedFrames:
    """在一批题上学出该用哪些视角。

    `passes` 大于 1 时会**重复扫题**：学习需要多轮才能把权重拉开，
    只扫一遍时几乎每道题都是「全试一遍」，等于没学。

    `k` 是最后保留几个视角。k 小于池子大小时，学习才真的有取舍意义。
    """
    pool_frames = list(pool) if pool is not None else list(FRAMES)
    if not cases:
        raise ValueError("至少要有一道题才能学")
    learner = FrameLearner(strategy=strategy, explore=explore)
    history: list[float] = []

    for _ in range(max(1, passes)):
        for case in cases:
            # 当前认为最好的 k 个视角，先读一遍记分
            chosen = select_frames(learner, pool_frames, k)
            chosen_score = _frames_score(chosen, case, worker)

            # 再让**所有**视角都读一次，用来更新战绩。
            # 只给选中的视角记分会导致未选中的永远没机会——那是锁死不是学习。
            for frame in pool_frames:
                frame_score = _frames_score([frame], case, worker)
                learner.observe(frame, frame_score)

            history.append(chosen_score)

    final = select_frames(learner, pool_frames, k)
    return LearnedFrames(
        strategy=strategy,
        k=k,
        frames=tuple(final),
        learner=learner,
        history=tuple(history),
    )


def leave_one_out(
    cases: Sequence[HiveCase],
    worker: Any,
    *,
    strategy: str = "credit",
    k: int = 5,
    pool: Sequence[Frame] | None = None,
    explore: float = 0.5,
    passes: int = 2,
    baseline: str = "uniform",
) -> dict[str, Any]:
    """留一法：在 N−1 道题上学，在留出的那道题上测。

    **这是唯一能说明「学到的视角能泛化」的检验**。在全部题上学再在全部题上测，
    等于用答案调参——8 道题足够把任何学习器调到好看。

    同时跑一个 `baseline` 策略（默认 uniform）作对照：两边用同样的 k、
    同样的 passes，唯一差别是权重更不更新。这样「学习有效」才有归因。
    """
    if len(cases) < 3:
        raise ValueError("留一法至少需要 3 道题")
    pool_frames = list(pool) if pool is not None else list(FRAMES)

    learned_scores: list[float] = []
    baseline_scores: list[float] = []
    picks: list[tuple[str, ...]] = []

    for i, held in enumerate(cases):
        train = [c for j, c in enumerate(cases) if j != i]
        got = learn_frames(train, worker, strategy=strategy, k=k, pool=pool_frames, explore=explore, passes=passes)
        learned_scores.append(_frames_score(got.frames, held, worker))
        picks.append(got.frame_names)

        base = learn_frames(train, worker, strategy=baseline, k=k, pool=pool_frames, explore=explore, passes=passes)
        baseline_scores.append(_frames_score(base.frames, held, worker))

    n = len(cases)
    learned_mean = sum(learned_scores) / n
    baseline_mean = sum(baseline_scores) / n
    # pick_stability：留出的那道题上选出的视角集有多不同。
    # 接近 0 表示视角集稳定，接近 1 表示每道题都选出不同视角——
    # 那反而是过拟合的信号，不是「适应性强」。
    pick_stability = len(set(picks)) / n
    return {
        "strategy": strategy,
        "baseline": baseline,
        "k": k,
        "n_cases": n,
        "learned_mean": learned_mean,
        "baseline_mean": baseline_mean,
        "delta": learned_mean - baseline_mean,
        "learned_scores": learned_scores,
        "baseline_scores": baseline_scores,
        "picks": picks,
        "pick_stability": pick_stability,
    }
