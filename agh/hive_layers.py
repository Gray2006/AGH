"""层次：AGH 的 H 终于名副其实。

**为什么必须补这一层**

到 v5.0 为止，实现里只有一层平铺的格子加一次 merge：
五个视角各读一遍原文，合一次，完事。AGH 三个字母里 Gestalt 有（每格只看见形状）、
Hive 有（多格独立），**Hierarchy 是空的**。名字里的第三个字母一直是空头承诺。

缺它的代价是具体的：机械格子在 8 道题 × 5 视角 = 40 次里，**一次满分都没有**。
因为它只会做一层字面匹配——在「谁出现几次、谁挨着谁」这个粒度上永远挑不出
「少了它整件事就塌」的那一项。这不是格子太笨，是**只有一层**：
一层之内没有「先粗略后精细」的空间，所有判断都在同一个分辨率上做。

**层次怎么搭才不是自欺**

关键设计抉择：上层读什么？

- 若上层重读原文 → 它就是个新视角，`layers=3` 等于同一件事干三遍，白白三倍成本。
  这是最容易掉进的坑，也是「多层」这个词最常见的假实现。
- 若上层读**下层合成的整体形状** → 材料被压缩，分辨率变了，上层才可能看见
  下层看不见的东西（比如「这五个词其实在讲同一条链」）。

这里选后者。`abstract()` 把下层全部读法压成一段**关于形状的文本**：
一致前景、冲突项、共缺口、以及每项的可见度。上层格子的输入就是这段文本。

**为什么这算「整体先于零件」**

下层报的是零件（哪些项是前景），上层报的是零件的**关系**（它们构成一条链、还是一个散堆）。
上层不满意时不是「再读细一点」，而是 `sharpen()`：把下层报上来的项按可见度排序，
**只保留最强的几个重新看**。这是自上而下的注意力——先有整体判断，再决定看哪几处。

**边界**

- 层次不产生新信息，只改变分辨率。它能看见的是「关系」，不是「更多事实」。
- `max_layers` 默认 2：单层之上再一层，够验证「有没有用」。三层以上没有证据支持，不加。
- 上层格子的视野是下层读法的合成，所以**下层漏掉的项，上层原则上补不回来**——
  这是这套结构的天花板，写在这里免得以后当成 bug 去修。
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any

from .hive import (
    FRAMES,
    Frame,
    GestaltMerge,
    GestaltReading,
    HiveConfig,
    HiveWorker,
)

__all__ = [
    "HiveLayer",
    "LayeredReport",
    "abstract",
    "layer_summary",
    "run_layered_chain",
    "sharpen",
]


# --------------------------------------------------------------------------
# 下层读法 → 上层材料
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class HiveLayer:
    """一层读到的东西：本层的读法、合并结果，以及它交给上层的那段文本。"""

    index: int
    readings: tuple[GestaltReading, ...]
    merge: GestaltMerge
    """把本层聚合交给上层的材料。空字符串表示没东西可交，链条到此为止。"""
    abstraction: str = ""
    rounds: int = 1
    failures: tuple[str, ...] = ()

    @property
    def n_readings(self) -> int:
        return len(self.readings)

    def as_dict(self) -> dict[str, Any]:
        return {
            "index": self.index,
            "n_readings": self.n_readings,
            "rounds": self.rounds,
            "merge": self.merge.as_dict(),
            "abstraction": self.abstraction,
            "failures": list(self.failures),
        }


def _visibility(readings: Sequence[GestaltReading]) -> dict[str, int]:
    """每一项被多少格当前景。可见度是上层排优先级用的，不是分数。"""
    seen: dict[str, int] = {}
    for reading in readings:
        for item in set(reading.figure):
            seen[item] = seen.get(item, 0) + 1
    return seen


def _grounded(readings: Sequence[GestaltReading]) -> set[str]:
    """被至少一格明确当背景的项：它们没被忽略，是被主动压下去了。"""
    out: set[str] = set()
    for reading in readings:
        out.update(reading.ground)
    return out


def abstract(
    readings: Sequence[GestaltReading],
    merge: GestaltMerge,
    *,
    max_items: int = 6,
    max_groups: int = 8,
) -> str:
    """把一层读法压成「关于形状的文本」，交给上层。

    刻意写成自然语言而不是结构化 JSON：上层格子和下层是同一套 worker，
    它只会读文本。用 JSON 就得给上层写第二套解析，那等于两个物种。

    压五样东西——概况、一致前景、冲突、共缺口、可见度排行，外加
    **同组关系**（哪些项被同一次读法一起报出来）。最后这一样是关键：
    没有它，上层只能看到「谁显眼」，看不到「谁和谁连在一起」，
    那上层就退化成下层的一个复读机。
    """
    if not readings:
        return ""

    visible = _visibility(readings)
    total = len(readings)
    lines: list[str] = []

    n_figure = sum(len(r.figure) for r in readings)
    n_gaps = sum(len(r.gaps) for r in readings)
    lines.append(
        f"这一层有 {total} 次读法，共报出 {n_figure} 个前景项、{n_gaps} 处缺口。"
        f"整体闭合度 {merge.consensus:.2f}，未闭合压力 {merge.pressure:.2f}。"
    )

    if merge.agreed_figure:
        lines.append("多数读法都当前景的：" + "、".join(merge.agreed_figure) + "。")
    if merge.contested:
        lines.append("被不同读法分别当前景和背景、因此有歧义的：" + "、".join(merge.contested) + "。")
    if merge.open_gaps:
        lines.append("多数读法都认为没有闭合的：" + "、".join(merge.open_gaps) + "。")

    grounded = _grounded(readings)
    top = sorted(visible.items(), key=lambda kv: (-kv[1], kv[0]))[:max_items]
    if top:
        parts = []
        for item, count in top:
            tag = "（也被当背景过）" if item in grounded else ""
            parts.append(f"{item} 被 {count}/{total} 格看见{tag}")
        lines.append("可见度排行：" + "；".join(parts) + "。")

    # 同组关系：上层做连通结构分析必须要这个，否则只能复读可见度
    groups: list[tuple[str, ...]] = []
    seen_groups: set[tuple[str, ...]] = set()
    for reading in readings:
        group = tuple(dict.fromkeys(reading.figure))
        if len(group) >= 2 and group not in seen_groups:
            seen_groups.add(group)
            groups.append(group)
    for group in groups[:max_groups]:
        lines.append("同组：" + "、".join(group) + "。")

    if merge.ambiguous:
        lines.append("注意：这一层的图形/背景指派本身不稳定，别急着定论。")
    else:
        lines.append("这一层没有明显的指派冲突。")

    return "\n".join(lines)


def sharpen(
    readings: Sequence[GestaltReading],
    merge: GestaltMerge,
    *,
    keep: int = 3,
) -> list[str]:
    """自上而下的注意力：整体判断不满意时，只挑最强的几项重新看。

    为什么不是「全部重看」：全部重看等于没看，上层的那次不满意就被稀释掉了。
    为什么按可见度挑而不是按冲突挑：冲突项已经有专门的处理（reframe 写回），
    这里要的是「整体认为最重要的那几项」，让下层集中火力。
    """
    visible = _visibility(readings)
    ordered = sorted(visible.items(), key=lambda kv: (-kv[1], kv[0]))
    picked = [item for item, _ in ordered[: max(1, keep)]]
    # 冲突项必须进：整体判断不稳的地方，恰恰是最该重新看的
    for item in merge.contested:
        if item not in picked:
            picked.append(item)
    if not picked:
        picked = list(merge.agreed_figure[:keep])
    return picked


# --------------------------------------------------------------------------
# 逐层上卷
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class LayerConfig:
    """层次参数。单独一个类，避免往 HiveConfig 里塞实验性字段。"""

    max_layers: int = 2
    """1 = 退回平铺（v5.0 行为）；2 = 单层之上再一层整体判断。"""
    sharpen_keep: int = 3
    """上层不满意时，下层只重看最强的几项。"""
    stop_on_closure: float = 0.85
    """上层闭合度到这个值就不再往上卷——再卷也只是重复同一判断。"""


def _layer_frames(frames: Sequence[Frame], index: int) -> list[Frame]:
    """层与层之间不换视角，只换材料。

    换视角会让「第 2 层比第 1 层强」无法归因：是层次起作用，还是换了个好视角？
    所以视角集固定，唯一变量是喂进去的材料分辨率。
    """
    return [
        Frame(
            name=f"{f.name}@L{index}",
            principle=f.principle,
            figure_hint=f.figure_hint,
            ground_hint=f.ground_hint,
            question=f.question,
            mode=f.mode,
        )
        for f in frames
    ]


def run_layered_chain(
    material: str,
    workers: Sequence[HiveWorker],
    *,
    frames: Sequence[Frame] | None = None,
    cfg: HiveConfig | None = None,
    layer_cfg: LayerConfig | None = None,
    upper_workers: Sequence[HiveWorker] | None = None,
    on_layer=None,
) -> LayeredReport:
    """从原文开始，一层层往上卷。

    每层：多视角读当前材料 → 格式塔合并 → 压成形状文本 → 喂给上层。

    `workers` 是第一层的格子（读原文，做筛选）。
    `upper_workers` 是第二层起的格子（读形状文本，做结构化）。两者分开是关键：
    若上下层用同一套筛选器，上层只是在更模糊的材料上重复下层 —— 实测两层比一层差
    （0.4469 vs 0.5276）。`hive_structure.StructuralWorker` 就是为上层写的另一种运算。

    上层若闭合度不够，会回一次 `sharpen`：把材料收窄到最强的几项再读一遍。

    与 `run_hive_chain` 的关系：那是**一层之内**的多轮（reframe 迭代），
    这是**层与层之间**的上升。两者正交，可以叠。这里每层内部先跑一轮，
    保持「层次」是唯一变量；要层内多轮就把 `cfg.max_rounds` 调大。

    `on_layer(layer)` 回调用于落日志/打点——层次是本项目最该被审计的结构。
    """
    from .hive import run_hive_chain  # 局部导入，避免顶层循环

    if not workers:
        raise ValueError("至少需要一个格")
    upper = list(upper_workers) if upper_workers else list(workers)
    config = cfg or HiveConfig(max_rounds=1)
    lcfg = layer_cfg or LayerConfig()
    base_frames = list(frames) if frames is not None else list(FRAMES)
    if not base_frames:
        raise ValueError("至少需要一个视角")
    if lcfg.max_layers < 1:
        raise ValueError("max_layers 至少是 1")

    layers: list[HiveLayer] = []
    current = material

    for index in range(lcfg.max_layers):
        layer_frames = _layer_frames(base_frames, index)
        layer_workers = upper if index > 0 else list(workers)
        report = run_hive_chain(current, layer_workers, frames=layer_frames, cfg=config)
        if not report.rounds:
            break

        readings = [r for rnd in report.rounds for r in rnd.readings]
        merge = report.final
        abstraction = abstract(readings, merge)
        layer = HiveLayer(
            index=index,
            readings=tuple(readings),
            merge=merge,
            abstraction=abstraction,
            rounds=len(report.rounds),
            failures=tuple(report.failures),
        )
        layers.append(layer)
        if on_layer is not None:
            on_layer(layer)

        if not abstraction:
            break
        if merge.consensus >= lcfg.stop_on_closure and not merge.contested:
            break

        # 上层：读形状文本；若上层自己也不满意，再回一次收窄的细看
        current = abstraction
        if index + 1 < lcfg.max_layers:
            keep = sharpen(readings, merge, keep=lcfg.sharpen_keep)
            if keep:
                current = abstraction + "\n重点重看：" + "、".join(keep) + "。"

    return LayeredReport(material=material, layers=tuple(layers), config=lcfg)


@dataclass(frozen=True)
class LayeredReport:
    material: str
    layers: tuple[HiveLayer, ...]
    config: LayerConfig = field(default_factory=LayerConfig)

    @property
    def depth(self) -> int:
        return len(self.layers)

    @property
    def top(self) -> HiveLayer | None:
        return self.layers[-1] if self.layers else None

    @property
    def bottom(self) -> HiveLayer | None:
        return self.layers[0] if self.layers else None

    @property
    def top_figure(self) -> tuple[str, ...]:
        """整条链最终认为的前景：**下层候选 + 上层补出的链上节点**。

        这里的设计改过三次，每次都因为一个实测数字：

        1. 直接用上层结果 → 0.2833。上层把下层的成果整个丢了，那不是层次是替换。
        2. 上层自由加项 → 精度崩。上层对「什么是一个项」的判断力比下层弱，
           它会把形状文本里的中文碎片当成结构节点。
        3. 上层只剪枝排序 → 0.3886。更差：它把关键项当孤立项剪掉了。

        三次都错，是因为我把上层当成「更好的筛选器」。它不是。
        下层的职责是**挑项**（谁显眼），上层的职责是**补链的结构**（谁连谁）。
        这两件事不能用同一个分数衡量 —— 项目要的关键项恰恰是链上的节点，
        而单层根本看不见「这两个项在同一条链上」。

        所以这里改成互补：下层给候选（可能多、可能杂），上层给**链上节点**。
        关键项 = 被多次读法看见 且 落在上层主干里。
        """
        if not self.layers:
            return ()
        bottom = self.layers[0]
        candidates = list(dict.fromkeys(list(bottom.merge.agreed_figure) + list(bottom.merge.contested)))
        if self.depth == 1:
            return tuple(candidates)

        top = self.layers[-1]
        # 上层主干：关系证据最强的那些项，它们构成整体骨架
        trunk = list(top.merge.agreed_figure)
        support = _visibility(bottom.readings)
        total = max(1, len(bottom.readings))

        # 互补合并：链上节点优先，其余是下层的高支撑候选
        ordered: list[str] = []
        for item in trunk:
            if item not in ordered:
                ordered.append(item)
        for item in candidates:
            if item in ordered:
                continue
            # 非链上项只在支撑度足够高时保留 —— 它们是单次视角的偶然抓取
            if support.get(item, 0) * 2 >= total:
                ordered.append(item)

        # 纯链上项（上层看得见、下层没报）也保留：它们由关系证据支持
        for item in trunk:
            if item not in ordered:
                ordered.append(item)

        return tuple(ordered)

    @property
    def consensus_trace(self) -> list[float]:
        return [layer.merge.consensus for layer in self.layers]

    @property
    def pressure_trace(self) -> list[float]:
        return [layer.merge.pressure for layer in self.layers]

    def as_dict(self) -> dict[str, Any]:
        return {
            "depth": self.depth,
            "consensus_trace": [round(x, 6) for x in self.consensus_trace],
            "pressure_trace": [round(x, 6) for x in self.pressure_trace],
            "top_figure": list(self.top_figure),
            "layers": [layer.as_dict() for layer in self.layers],
        }


def layer_summary(report: LayeredReport) -> str:
    """给人看的一行：这次上升到底改变了什么。"""
    if not report.layers:
        return "一层都没读成"
    parts = []
    for layer in report.layers:
        parts.append(
            f"L{layer.index}: 闭合 {layer.merge.consensus:.2f} "
            f"压力 {layer.merge.pressure:.2f} 前景 {len(layer.merge.agreed_figure)} 项"
        )
    return " → ".join(parts)
