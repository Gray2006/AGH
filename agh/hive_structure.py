"""上层格子：读「关系形状」，不是读可见度。

**为什么需要它**

第一版层次只是把下层读法压成文本喂给上层，用的是同一个 `MechanicalWorker`。
结果两层比一层差（0.4469 vs 0.5276）。原因不是层次没用，是**上层没有新操作**：
同一套字面匹配器，喂什么材料都在算「谁出现几次、谁挨着谁」，
换成压缩后的文本只是分辨率变低，不是看得更懂。

所以上层必须是另一种运算。下层的操作是**筛选**（从材料里挑出前景项），
上层的操作是**结构化**（把下层报上来的项连成组、找到连通分量、找出孤立项）。

**读什么**

上层不吃原文，只吃 `abstract()` 产出的形状文本。它解析三类线索：

- `同组：A、B、C。` —— 某一次读法把这几项一起当前景，说明它们可能连在一起
- `可见度排行：A 被 4/5 格看见` —— 每项的支撑度
- `多数读法都当前景的：...` —— 已经被下层确认的核心

**算什么**

把「同组」当无向边建图，找连通分量。一个分量就是「下层认为连在一起的一簇」。
然后：

- 最大的分量 = 主干（这几项构成整体的骨架）
- 只出现一次、且不在任何分量里的项 = 孤立项（下层没把它连进任何结构）
- 被多数读法看见、却落在小分量里的项 = **结构冲突**：很显眼，但没归属

这个「结构冲突」是层次能看见、单层看不见的东西。单层只能报「某项被几格看见」，
报不出「某项很显眼但没有归属」——后者是关系判断，需要图。

**边界**

- 这里的「连通」是共现意义上的，不是因果或语义连通。别把它当依赖分析。
- 上层补不回下层漏掉的项：它只在已报出的项之间建图。这是结构天花板。
"""

from __future__ import annotations

import itertools
import re
from collections.abc import Sequence
from dataclasses import dataclass

from .hive import Frame, GestaltReading

__all__ = ["StructuralWorker", "parse_shape_text"]


_GROUP = re.compile(r"^同组：(.+?)。?$")
_VISIBLE = re.compile(r"([^；：]+?) 被 (\d+)/(\d+) 格看见")
_AGREED = re.compile(r"^多数读法都当前景的：(.+?)。?$")
_GAPS = re.compile(r"^多数读法都认为没有闭合的：(.+?)。?$")


@dataclass(frozen=True)
class ShapeFacts:
    """从形状文本里解出来的结构。字段都是下层报过的，上层没引入新事实。"""

    groups: tuple[tuple[str, ...], ...] = ()
    visibility: tuple[tuple[str, int], ...] = ()
    agreed: tuple[str, ...] = ()
    gaps: tuple[str, ...] = ()
    total_reads: int = 0

    def degree(self) -> dict[str, int]:
        out: dict[str, int] = {}
        for group in self.groups:
            for item in group:
                out[item] = out.get(item, 0) + 1
        return out


def _split_items(blob: str) -> tuple[str, ...]:
    parts = re.split(r"[、,，]", blob)
    return tuple(p.strip() for p in parts if p.strip())


def parse_shape_text(text: str) -> ShapeFacts:
    """把 `abstract()` 的输出解回结构。容错：解不出的行直接跳过。"""
    groups: list[tuple[str, ...]] = []
    visibility: list[tuple[str, int]] = []
    agreed: tuple[str, ...] = ()
    gaps: tuple[str, ...] = ()
    total = 0

    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        match = _GROUP.match(line)
        if match:
            items = _split_items(match.group(1))
            if len(items) >= 2:
                groups.append(items)
            continue
        match = _AGREED.match(line)
        if match:
            agreed = _split_items(match.group(1))
            continue
        match = _GAPS.match(line)
        if match:
            gaps = _split_items(match.group(1))
            continue
        for item, count, denominator in _VISIBLE.findall(line):
            item = item.strip()
            # 可见度行可能带前缀（「可见度排行：」），第一个匹配要去掉前缀
            if "：" in item or ":" in item:
                item = re.split(r"[：:]", item)[-1].strip()
            if item.startswith("可见度排行"):
                item = item[len("可见度排行") :].strip(" ：:")
            if item and item not in {v[0] for v in visibility}:
                visibility.append((item, int(count)))
                total = max(total, int(denominator))

    return ShapeFacts(
        groups=tuple(groups),
        visibility=tuple(visibility),
        agreed=agreed,
        gaps=gaps,
        total_reads=total,
    )


def _weighted_edges(
    groups: Sequence[Sequence[str]],
) -> dict[tuple[str, str], int]:
    """把「同组」折成带权的无向边：一对项被多少次读法一起报出来。

    为什么必须带权：机械格每次报 5–6 项，5 个视角的组几乎必然互相重叠，
    不过滤就是一个团——建图等于没建。权重让「反复一起出现」和
    「碰巧同框一次」区分开，这是结构判断和计数判断的区别所在。
    """
    weights: dict[tuple[str, str], int] = {}
    for group in groups:
        unique = list(dict.fromkeys(group))
        for i, a in enumerate(unique):
            for b in unique[i + 1 :]:
                key = (a, b) if a <= b else (b, a)
                weights[key] = weights.get(key, 0) + 1
    return weights


def _components(
    groups: Sequence[Sequence[str]],
    *,
    min_weight: int = 2,
) -> list[list[str]]:
    """按权重建图后找连通分量。低于 `min_weight` 的边视为偶然同框，丢掉。

    顺序稳定（先按大小降序，再按首项字典序），保证逐位重放。
    """
    edges = _weighted_edges(groups)
    parent: dict[str, str] = {}

    def find(x: str) -> str:
        parent.setdefault(x, x)
        while parent[x] != x:
            parent[x] = parent[parent[x]]
            x = parent[x]
        return x

    def union(a: str, b: str) -> None:
        ra, rb = find(a), find(b)
        if ra != rb:
            parent[rb] = ra

    for (a, b), weight in edges.items():
        if weight >= min_weight:
            union(a, b)

    # 没进任何强边的项单独成一个分量，但排在后面
    for group in groups:
        for item in group:
            find(item)

    buckets: dict[str, list[str]] = {}
    for item in parent:
        buckets.setdefault(find(item), []).append(item)

    strong: list[list[str]] = []
    weak: list[list[str]] = []
    for comp in buckets.values():
        comp.sort()
        if len(comp) >= 2:
            strong.append(comp)
        else:
            weak.append(comp)
    strong.sort(key=lambda g: (-len(g), g[0]))
    weak.sort(key=lambda g: g[0])
    return strong + weak


@dataclass(frozen=True)
class StructuralWorker:
    """上层格：在已报出的项之间建图，报主干、孤立项与结构冲突。

    与 `MechanicalWorker` 的根本区别：它不读原文，只读形状文本；
    它的运算不是筛选而是建图。
    """

    name: str = "structural"
    max_figure: int = 6

    def read(self, material: str, frame: Frame) -> GestaltReading:
        facts = parse_shape_text(material)
        components = _components(facts.groups)
        degree = facts.degree()
        support = dict(facts.visibility)

        # 主干：最大的那个连通分量。它就是下层认为「连在一起」的那一簇。
        trunk = components[0] if components else []

        # 结构冲突：被多数读法看见、但落在小分量或没归属的项。
        # 这是单层看不见的判断——它需要图，而不只是计数。
        conflict: list[str] = []
        for item, count in facts.visibility:
            if facts.total_reads and count * 2 >= facts.total_reads and item not in trunk:
                conflict.append(item)

        # 孤立：进了图但只连一条边、且支撑度低的项
        isolated = [
            item for item in degree if degree[item] == 1 and support.get(item, 0) * 2 < max(1, facts.total_reads)
        ]

        figure = list(dict.fromkeys(list(trunk) + conflict))[: self.max_figure]
        ground = [i for i in isolated if i not in figure][: self.max_figure]

        gaps = list(facts.gaps)
        if not trunk and facts.visibility:
            gaps.append("下层报的项之间没有任何共现关系，整体可能不是一条链")
        if conflict:
            gaps.append("显眼但没归属的项：" + "、".join(conflict[:3]))

        denom = max(1, len(figure) + len(gaps))
        return GestaltReading(
            cell=self.name,
            frame=frame.name,
            principle=frame.principle,
            figure=tuple(figure),
            ground=tuple(ground),
            gaps=tuple(gaps[:4]),
            closure=min(1.0, len(figure) / denom),
            features=tuple(f"{a}-{b}" for a, b in itertools.pairwise(trunk)),
            summary=(f"结构视角：{len(components)} 个连通分量，主干 {len(trunk)} 项，结构冲突 {len(conflict)} 项"),
        )

    def read_plain(self, material: str) -> GestaltReading:
        """上层没有「无视角」基线：它的存在本身就是一种视角。"""
        raise NotImplementedError("结构格只在上层使用，没有无视角读法")
