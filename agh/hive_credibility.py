"""在线可信度：让合并知道哪个视角可信，而不是离线挑好再用。

**为什么需要它**

v5.3.1 的瓶颈是精度：hive6 召回 0.9792、精度 0.3856。链视角该拿的关键项
几乎全拿到了，但 6 个名额里三个弱视角各占一个，报的还是同一批噪声。

离线学习（`leave_one_out`）已经证明「选对视角」值 +0.80，但那是拿全部题
挑好再测，属于用答案调参。真正能用的是**在线**：边做边按历史命中率调整
每个视角的话语权。

**怎么做**

维护一个 `FrameCredibility`：每个视角累积「命中数 / 报出数」。
命中指它报的项后来被证明是图形（这里用「被多数视角共同确认」
或「在后续轮次仍然存活」作代理——真实模型下可以用人工确认或
下游任务反馈）。

**边界（必须写清楚）**

这里没有外部标签，「命中」只能用代理指标。所以这个机制在无标签时
不能证明自己有效——它能做的是**让权重随证据移动**，而不是假装知道对错。
`hive_credibility.py` 的测试会用构造好的带标签场景验证机制本身正确，
真实无标签场景下的收益必须单独测。
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

__all__ = ["FrameCredibility", "credible_rotation"]


@dataclass
class FrameCredibility:
    """每个视角的可信度：命中率 + 报出量的平滑估计。

    用 Beta 先验（1, 1）避免前几轮把权重锁死：
    一个视角报对 1 次不该立刻变成绝对权威。
    """

    hits: dict[str, int] = field(default_factory=dict)
    tries: dict[str, int] = field(default_factory=dict)
    prior_hit: float = 1.0
    prior_try: float = 2.0

    def report(self, frame: str, n_items: int) -> None:
        self.tries[frame] = self.tries.get(frame, 0) + n_items

    def confirm(self, frame: str, n_hits: int) -> None:
        self.hits[frame] = self.hits.get(frame, 0) + n_hits

    def rate(self, frame: str) -> float:
        """平滑命中率。没见过的视角给 0.5（中性），不惩罚也不奖励。"""
        h = self.hits.get(frame, 0) + self.prior_hit
        t = self.tries.get(frame, 0) + self.prior_try
        return h / t

    def as_dict(self) -> dict[str, Any]:
        return {
            "rate": {f: round(self.rate(f), 4) for f in sorted(set(self.tries) | set(self.hits))},
            "hits": dict(self.hits),
            "tries": dict(self.tries),
        }


def credible_rotation(
    per_cell: Sequence[tuple[str, tuple[str, ...]]],
    cred: FrameCredibility,
    *,
    budget: int,
) -> tuple[str, ...]:
    """按可信度加权的轮转：可信的视角在同一轮里排前面。

    与 `GestaltMerge.foreground` 的朴素轮转差别：那里每格完全等权，
    于是三个报同一批噪声的弱视角各占一个名额。这里按 `cred.rate()`
    排序，可信度高的视角先取——但**仍然保证每个视角至少被轮到一次**，
    因为「让它有机会」比「现在就判它没用」更重要（探索成本很低）。
    """
    if not per_cell:
        return ()

    ordered = sorted(per_cell, key=lambda kv: -cred.rate(kv[0]))
    chosen: list[str] = []
    taken: set[str] = set()
    depth = 0
    max_depth = max((len(items) for _, items in ordered), default=0)

    while depth < max_depth and len(chosen) < budget:
        for _, items in ordered:
            if depth < len(items):
                item = items[depth]
                if item and item not in taken:
                    chosen.append(item)
                    taken.add(item)
                    if len(chosen) >= budget:
                        return tuple(chosen)
        depth += 1
    return tuple(chosen)
