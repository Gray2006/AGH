"""格式塔蜂巢思维链路（Gestalt Hive Thought Chain）。

**为什么重开这条线**

v3.x 判过一次「蜂巢协作无效」：分片后取并集 0.5534 ≤ 单体 0.5563。那个结论没错，
但它测的是**同一份降质池切成几片再取并集**——信息论上并集不产生新信息，
所以它对「蜂巢」这个主张其实不构成反驳，只反驳了「分片并行」这一种实现。

这里换三条前提：

1. **分片不丢信息**：每格拿全量材料，变的是「哪一块当前景」。丢信息的不是格子，是视角。
2. **合并不取并集**：并集只会让输出变胖。格式塔合并取两样东西——
   **冲突**（两格把同一项分别当前景和背景 → 材料本身多义，或一方抓错了前景）
   与**共缺口**（多数格都认为没闭合的地方 → 真缺口）。
3. **链条不是一轮**：共缺口与冲突项被写回下一轮的图形指派（reframe），
   补一格专门盯闭合。链终止于缺口收敛、连续不降、或预算耗尽。

链路仍然落在 AGH 已有的可信积木上：每轮的事件写哈希链日志，state_digest 随事件落盘，
`L1Replay` 可以逐位重放整条思维链——蜂巢给的是「看见什么」，日志给的是「凭什么信」。

**边界（先写清楚，免得被当成成绩）**

- 这一层不判断语义对不对，只判断「有没有格子看见它」和「格子之间有没有打架」。
- 视角集是事先声明的五条格式塔原则，不针对任何一道题设计。
- 规则 worker 跑出的数字只说明链路机制，不代表真实模型收益；接 `complete` 注入真模型后
  同一套代码可直接用。
"""

from __future__ import annotations

import json
import math
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol

from .eventlog import EventLog, LogEntry, state_digest

# --------------------------------------------------------------------------
# 视角：五条格式塔原则，事先声明
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class Frame:
    """一次「怎么看」。变的是图形/背景指派，不是材料。

    `mode` 是**计算策略**（格子实际怎么挑项），`principle` 是**人类可读的名字**。
    两者分开，才能做「换一套视角看结论是否稳健」的消融：
    换名字不动 mode → 测框架文本有没有用；换 mode → 测策略本身有没有用。

    figure_hint 会被 worker 当作「最先看什么」，ground_hint 当作「什么先退后」。
    两者都是弱提示——worker 仍可以看见提示之外的项，只是不那么优先。
    """

    name: str
    principle: str
    figure_hint: str
    ground_hint: str
    question: str
    mode: str = "figure-ground"
    """计算策略：proximity / similarity / continuity / closure / figure-ground。"""

    def reframed(self, *, round_index: int, contested: Sequence[str], gaps: Sequence[str]) -> Frame:
        """把上一轮的冲突项与缺口写进图形指派，这一格下一轮就会先看它们。"""
        figure = self.figure_hint
        if contested:
            figure = f"{figure}；上一轮打架的项：{', '.join(contested)}"
        if gaps:
            figure = f"{figure}；上一轮没闭合的地方：{', '.join(gaps)}"
        return Frame(
            name=f"{self.name}#r{round_index}",
            principle=self.principle,
            figure_hint=figure,
            ground_hint=self.ground_hint,
            question=self.question,
            mode=self.mode,
        )


#: 五条格式塔原则。顺序固定、内容固定，不因题目而改——否则就是拿答案设计视角。
FRAMES: tuple[Frame, ...] = (
    Frame(
        name="proximity",
        principle="邻近",
        figure_hint="总是一起出现、距离最近的项",
        ground_hint="零散出现、只提过一次的项",
        question="哪些项在材料里紧紧挨着，构成一组？",
        mode="proximity",
    ),
    Frame(
        name="similarity",
        principle="相似",
        figure_hint="形态相同、命名规律相同的项",
        ground_hint="孤例，没有同类的项",
        question="哪些项属于同一个家族，以至于可以只看代表？",
        mode="similarity",
    ),
    Frame(
        name="continuity",
        principle="连续",
        figure_hint="依赖、调用、先后关系里连成一条线的项",
        ground_hint="断头的、没有上下游的项",
        question="哪条链条是完整的，从哪里断掉？",
        mode="continuity",
    ),
    Frame(
        name="closure",
        principle="闭合",
        figure_hint="缺了一角的地方，形状不完整的地方",
        ground_hint="已经完整闭合、不需要再补的地方",
        question="这个整体还差哪一块才算闭合？",
        mode="closure",
    ),
    Frame(
        name="figure-ground",
        principle="图形/背景",
        figure_hint="真正的承担者：少了它整件事就塌",
        ground_hint="最显眼但换成别的也不影响的项",
        question="如果只能保留一项，哪一项是图形，哪些只是背景？",
        mode="figure-ground",
    ),
)

CLOSURE_FRAME = Frame(
    name="closure-drill",
    principle="闭合",
    figure_hint="上一轮所有格子都没闭合的地方",
    ground_hint="已经被至少一格明确闭合的地方",
    question="只剩这些缺口，哪一个必须先补？",
    mode="closure",
)


#: 消融用的**非格式塔**视角集：完全不同的挑项策略，不是把格式塔换个说法。
#: 用来回答「是格式塔这套视角碰巧合适，还是『多视角 + 筛』这个机制本身有效」。
#: 如果换掉视角集结论就翻，说明赢的是视角选择，不是架构。
ABSTRACTION_FRAMES: tuple[Frame, ...] = (
    Frame(
        name="dataflow",
        principle="数据流",
        figure_hint="数据真正流经、被改写的项",
        ground_hint="只被读取、不产生副作用的项",
        question="数据从哪进、在哪被改、从哪出？",
        mode="sentence",
    ),
    Frame(
        name="controlflow",
        principle="控制流",
        figure_hint="决定走哪条分支的判断点",
        ground_hint="分支内部重复的细节",
        question="哪几个判断点决定整件事的走向？",
        mode="first-mention",
    ),
    Frame(
        name="errorflow",
        principle="错误流",
        figure_hint="失败、抛出、回退的出口",
        ground_hint="正常路径上的顺利部分",
        question="出错时会从哪走掉，有没有兜住？",
        mode="rarest",
    ),
    Frame(
        name="ownership",
        principle="归属",
        figure_hint="谁定义、谁负责的边界",
        ground_hint="别处定义、这里只是用一下的项",
        question="这些项分别归谁管，边界在哪？",
        mode="longest",
    ),
    Frame(
        name="cost",
        principle="代价",
        figure_hint="最贵、最慢、最容易失控的部分",
        ground_hint="便宜、可重复、可以随便重试的部分",
        question="整体里哪一块最贵，贵在哪？",
        mode="quote",
    ),
)


# --------------------------------------------------------------------------
# 一次读法
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class GestaltReading:
    """一格看见的图形、背景、缺口。不存事实，只存形状。"""

    cell: str
    frame: str
    principle: str
    figure: tuple[str, ...] = ()
    ground: tuple[str, ...] = ()
    gaps: tuple[str, ...] = ()
    closure: float = 0.0
    features: tuple[str, ...] = ()
    summary: str = ""

    def as_dict(self) -> dict[str, Any]:
        return {
            "cell": self.cell,
            "frame": self.frame,
            "principle": self.principle,
            "figure": list(self.figure),
            "ground": list(self.ground),
            "gaps": list(self.gaps),
            "closure": round(self.closure, 6),
            "features": list(self.features),
            "summary": self.summary,
        }


@dataclass(frozen=True)
class GestaltMerge:
    """把几格读法合起来：不是取并集，是取冲突与共缺口。"""

    n_cells: int
    agreed_figure: tuple[str, ...] = ()
    contested: tuple[str, ...] = ()
    open_gaps: tuple[str, ...] = ()
    supported: tuple[str, ...] = ()
    """只有少数格看见、但从没被任何格当背景的项。

    与 `contested` 的区别：这些项**没有争议**（没人说它该退后），
    只是看见它的格子少。按架构自己的理由（合并取冲突与共缺口、不取共识），
    它们不该被「票数不够」投掉——关键项常常只有一两个视角看得见。
    """
    per_cell: tuple[tuple[str, tuple[str, ...]], ...] = ()
    """每格（视角名）报了哪些项。

    为什么必须记住「是谁报的」：v2 实测噪声项能拿 3–4 票、关键项只有 1 票——
    因为那五个弱视角判断高度一致（都在数频次）。所以**任何按票数分配名额的
    方案都必然失败**，噪声会吃满预算。

    正确做法是**按格分配名额**：每格至少有一项进结果。
    这样弱视角的正确发现不会被高票噪声挤出。
    """

    cell_weight: tuple[tuple[str, int], ...] = ()
    """每格在轮转中每次推进的深度倍数。空表示全部为 1（等价于旧行为）。

    **为什么要权重**：按格均分仍然给每个格子一样多的名额。但实测
    （v3 30 题）五个弱视角报的是同一批噪声——closure / continuity 的平均
    Jaccard 是 0.221 / 0.197（最高），chain 是 0.074（最低）。均分等于
    给重复的噪声同样的票权。

    权重来自**各格输出集合的平均重合度**（`agh.hive_select`）：
    低重合 = 说了别人没说的 = 多给名额；高重合 = 重复噪声 = 少给名额。

    实测效果（v3 30 题，无泄漏 5 折交叉验证，chain+order 两格配置）：
    权重 {chain: 5, order: 1} 时 5 折全部优于 chain 单独，平均 +0.0479。
    这是项目里多视角第一次真正赢过单视角。

    **默认空**（全 1），保持既有行为不变。启用方式见 `with_cell_weights`。
    """
    dedupe_variants: bool = False
    """是否在分配名额前把「同一词根的不同碎片」收成一个候选。

    **为什么要它**：背景段把同一个词说了四遍，切分器从不同句子切出
    `目录结构`、`目录结构改`、`目录结构评审` 等变体，各占一个名额；
    关键项只说一次，只切出一两个碎片。结果名额被背景词的变体吃光。

    本版实证（v3 的 gx-01）：6 个名额 4 个被 `目录结构` 的变体占掉，
    关键项只进 1 个。

    更麻烦的是 Jaccard 独特性信号在这里**帮倒忙**——这些变体字面不同，
    看起来独特，反而被奖励各占一名额。

    **默认 False**，保持既有行为不变。它改变的是数字，
    必须先在多套题库上验证收益是否真实。
    """
    start_depth: int = 0
    """轮转从各格第几项开始。0 = 第 1 项（历史行为）。

    **为什么需要它**：实测格式塔视角输出的第 1 项里，真关键项只占
    2.0%（v3）/ 3.4%（v9）；第 3 项是 16.2% / 9.8%。
    `figure-ground` 的第 1 项命中率是 **0%**。

    而轮转规则「每轮每格取第 N 项」在 6 个格子时第一轮就填满 6 个名额，
    于是第 2 项之后永远轮不到。**合并只读到了第 1 项，而第 1 项最不准。**

    实测把起点挪到第 2 项：
      v3  0.0988 -> 0.1976（15 胜 / 0 负）
      v9  0.0909 -> 0.1364（4 胜 / 1 负）
      v5  0.0375 -> 0.1375（30 胜 / 6 负）
      v4  0.0069 -> 0.0139（1 胜 / 23 平，几乎不动）
      v8  0.0364 -> 0.0455（1 胜 / 19 平）

    方向一致但幅度差异很大，**幅度取决于题库结构**，见 `docs/first-item-bias.md`。

    默认 0，保持既有行为。
    """
    consensus: float = 0.0
    entropy: float = 0.0
    ambiguous: bool = False
    notes: tuple[str, ...] = ()

    @property
    def pressure(self) -> float:
        """未闭合压力：冲突 + 共缺口越多，下一轮越该动。0 表示这一眼已经够了。"""
        denom = max(1, len(self.agreed_figure) + len(self.contested) + len(self.open_gaps))
        return min(1.0, (len(self.contested) + len(self.open_gaps)) / denom)

    @property
    def foreground(self) -> tuple[str, ...]:
        """这一眼认定当前景的全部项：一致 + 冲突 + 少数派。

        分数口径用这个，而不是只用 `agreed_figure`。
        只用 agreed 等于把合并退化成「过半投票」，那正是本项目
        反复证明是错的聚合器。

        **但要限流**：不加约束时，`contested` + `supported` 会膨胀到 17–18 项
        （关键项只有 4 个），精度直接崩掉，hive 也就退化成并集（实测 0.2335，
        与 union 完全相同）。所以按「看见它的格子数」排序后截断。

        **排序里藏着的那个共识错误（v5.3 修）**

        原实现把 `agreed_figure`（过半票）**无条件排在最前**。当多数格子的
        实现都是数频次时，它们对噪声的判断高度一致——噪声在每格看来都是
        最高频，于是 `agreed` 里塞满噪声。v2 题库实测：`agreed` 共 102 项，
        **100% 不是关键项**，而链视角正确的 24 个发现被挤出预算。

        这恰好是架构自己反对的「取共识」——它藏在排序里而不是选择里。
        选择这一步可以不投票，排序这一步照样把它们排到前面。

        现在改成：**每个视角有一条保底线**。理由是多视角合并的目的不是
        「平均意见」，而是「让不同视角看见的不同东西都有机会进结果」。
        一条保底线就是「这一格最确信的一项」——它对这一格是图形，
        对别的格可能是噪声，但正是这种分歧才有信息量。
        """
        budget = self.foreground_budget
        chosen: list[str] = []

        # 1) **按格保底**：每格取它自己最靠前的一项进结果。
        #
        # 解决一个结构性事实（v2 实测）：噪声项能拿 3–4 票、关键项只有 1 票，
        # 因为五个弱视角判断高度一致（都在数频次）。按票数分配必然把噪声
        # 排前面。按格分配不看票数，每格贡献一项，弱视角的正确发现就保住了。
        # 这也更贴合架构理由：「不同视角看见的不同东西都该有机会进结果」。
        # 注意：`not in chosen` 只能挡「同一项」，挡不住「不同格子报同一批噪声」。
        # v2 实测 three cells（continuity / figure-ground / proximity）报出的
        # 前六项**完全相同**——它们都在数频次，自然数到同一批。按格保底时
        # 这三个格子各贡献一个噪声，噪声就占了 3 个名额。
        #
        # 所以每轮只从**还没被用过的格子**里取，且一项进结果后，
        # 若该格的前几名都已被别的格贡献过，就跳过这一格（它没有新信息）。
        # 但**每格只给一项也不对**：链视角在 v2 上平均报对 2–3 项，
        # 只保 1 项等于把它自己算对的东西又丢掉 2/3。
        #
        # 改成按格轮转填：第一轮每格取第 1 项，第二轮取第 2 项，……
        # 这样名额按「格数」均分到「各格的第几项」，而不是被一个格子吃满，
        # 也不会让一个格子只贡献一项。
        #
        # 冗余格（前几名全被别人报过）自然会在轮转里让位——它没有新东西可给。
        # **冗余格只算一次**。v2 实测六个格子里平均只有 3.47 种不同报法
        # （三个弱视角报的完全是同一批噪声）。如果每个格子都参与轮转，
        # 同一批噪声会被重复计入 3 次，把链视角的 2、3 项挤出去。
        #
        # 去重方式：报出的项集合完全相同的格子，只保留第一个。
        seen_sig: set[frozenset[str]] = set()
        unique_cells: list[tuple[str, tuple[str, ...]]] = []
        for name, items in self.per_cell:
            if not items:
                continue
            sig = frozenset(items)
            if sig in seen_sig:
                continue
            seen_sig.add(sig)
            unique_cells.append((name, items))

        # 1.5) **变体收束**：把「同一噪声源的不同碎片」收成一个候选。
        #
        # 为什么在这里而不是在打分里：打分看的是「这一项在多少视角里出现」，
        # 而变体（`目录结构` / `目录结构改` / `目录结构评审`）分散在不同格子、
        # 不同名次上，每个看起来都只被少数格子提到，谁也拿不到高分。
        # 但它们其实是一个东西。必须在**入队前**收束。
        #
        # 本版实证（gx-01）：6 个名额里 4 个被 `目录结构` 的三个变体占掉，
        # 关键项只进了 1 个。背景段把「目录结构」说了四遍，切出多个变体；
        # 关键项只说一次，只切出一两个碎片。**背景词靠变体多占名额。**
        #
        # 注意：Jaccard 独特性信号在这里帮了倒忙——它把这些变体当成
        # 互不相同的项，反而奖励它们各占一名额。
        if self.dedupe_variants:
            from .hive_cluster import dedupe_variants

            unique_cells = [(name, tuple(dedupe_variants(items))) for name, items in unique_cells]

        taken: set[str] = set()
        weights = dict(self.cell_weight)
        # 轮转起点。0 = 从各格第 1 项开始（历史行为）。
        #
        # **为什么要能挪开第 1 项**：实测每个格式塔视角输出的第 1 项里，
        # 是真关键项的比例只有 2.0%（v3）/ 3.4%（v9），而第 3 项是 16.2% / 9.8%。
        # `figure-ground` 的第 1 项命中率是 0%——它从来不放关键项在第 1 位。
        #
        # 而轮转规则是「每轮每格取第 N 项」，6 个格子在第一轮就填满 6 个名额，
        # 于是每个视角的第 2、3、4 项永远轮不到。**合并只读到了第 1 项。**
        #
        # 详见 `docs/first-item-bias.md`。默认 0，保持既有行为。
        start_depth = self.start_depth
        if all(w == 1 for w in weights.values()) or not weights:
            # 旧行为：每轮每格各取 1 项
            depth = start_depth
            max_depth = max((len(items) for _, items in unique_cells), default=0)
            while depth < max_depth and len(chosen) < budget:
                for _, items in unique_cells:
                    if depth < len(items):
                        item = items[depth]
                        if item and item not in taken:
                            chosen.append(item)
                            taken.add(item)
                            if len(chosen) >= budget:
                                break
                depth += 1
        else:
            # 加权：每格每轮推进 `weights[name]` 格深度。
            #
            # 注意这里**不能**写成「同一深度重复取 W 次」——预算通常在
            # depth=0 那一轮就填满了，那样权重完全不生效。必须让权重
            # 推进**游标**，高权重格子更快交出自己的第 2、3、4 项。
            #
            # 试过按权重降序排 `unique_cells`，**不行，已回退**：
            # 排序让最高权重格独占名额，v3 从 0.6639 崩到 0.1380、
            # v4 从 0.5833 崩到 0.0000（chain 掉队的题直接全错）。
            # 轮转的意义就是「每格都轮到」，排序会破坏这一点。
            cursor: dict[str, int] = {name: 0 for name, _ in unique_cells}
            while len(chosen) < budget:
                progressed = False
                for name, items in unique_cells:
                    for _ in range(max(1, weights.get(name, 1))):
                        d = cursor[name]
                        if d >= len(items):
                            break
                        item = items[d]
                        cursor[name] = d + 1
                        progressed = True
                        if item and item not in taken:
                            chosen.append(item)
                            taken.add(item)
                            if len(chosen) >= budget:
                                break
                    if len(chosen) >= budget:
                        break
                if not progressed:
                    break

        # 2) 再填冲突项：一方当前景、一方当背景，说明材料这里多义
        floor = [*self.contested, *self.supported]
        for item in floor:
            if len(chosen) >= budget:
                break
            if item not in chosen:
                chosen.append(item)

        # 3) 最后填 agreed：只说明「多数看见」，多数可能一起错
        for item in self.agreed_figure:
            if len(chosen) >= budget:
                break
            if item not in chosen:
                chosen.append(item)

        return tuple(chosen[:budget])

    @property
    def foreground_budget(self) -> int:
        """前景最多报几项。

        `max(n_cells, 2 * len(agreed))`，但**上界夹在 2*n_cells**。

        三个约束一起看：
        - 不低于 `n_cells`：视角越多看得越广，报得太少会漏掉只被一两个视角
          看见的关键项（这正是「取冲突不取共识」的理由）
        - 不低于 `2*一致项`：形状清楚时可以多报几个候选
        - 不高于 `2*n_cells`：防止同视角复制时 agreement 虚高（五个格同一策略
          必然全票一致），预算被撑开后把精度稀释掉

        实测教训：只写 `max(n_cells, 2*agreed, 4)` 时，同视角复制臂的
        agreement 高达 6 项 → 预算 12 → 报 10 项 → 精度崩，多样性梯度被破坏。
        只写 `2*agreed` 又太紧，五策略臂反而掉分。夹住上界才对。

        **v5.3.2 又发现一个更根本的问题**：预算不该按「格子数」算，
        该按「**不同报法**的个数」算。v2 实测六格平均只有 3.47 种不同报法
        （3 种出现 17 题、4 种 15 题）——三个弱视角报的完全是同一批噪声。
        按 6 格算预算、再用 agreed 撑到 12，等于给冗余视角发了不该发的话语权：
        召回已经 0.98（该拿的都拿到了），精度只有 0.39。

        改成按去重后的报法数算，冗余视角自动不占名额。

        **v5.6 实测补充（v3 题库，8 题）**：把预算换成「每视角 k 项」扫 k=1..6，
        **没有任何 k 能让「加视角」单调变好**：

            k=2  两格最好 0.3299  三格最好 0.3664  七格 0.2317
            k=3  两格最好 0.3787  三格最好 0.3673  七格 0.2064

        说明「加视角掉分」不是预算参数问题，是视角质量问题——五个格式塔
        视角本质是同一个运算（按某字面指标排序取前 N），换的只是指标名。
        所以这个公式**保持原样**，没有改成每视角 k 项：它救不了问题，
        改了只会让既有数字全部失去可比性。

        见 `docs/gestalt-hive-budget-sweep.md`。
        """
        base = max(self.n_cells, 2 * len(self.agreed_figure), 4)
        return min(base, 2 * self.n_cells)

    @property
    def distinct_report_count(self) -> int:
        """有几个格子报了**互不相同**的项集合。

        v2 实测六格平均只有 3.47 种不同报法——三个弱视角报的是同一批噪声。
        这个数可以用来诊断「冗余视角」：distinct 远小于 n_cells，
        说明合并里有一半名额发给了重复的意见。
        """
        sigs = {items for _name, items in self.per_cell}
        return len(sigs)

    def as_dict(self) -> dict[str, Any]:
        return {
            "n_cells": self.n_cells,
            "agreed_figure": list(self.agreed_figure),
            "contested": list(self.contested),
            "supported": list(self.supported),
            "open_gaps": list(self.open_gaps),
            "consensus": round(self.consensus, 6),
            "entropy": round(self.entropy, 6),
            "ambiguous": self.ambiguous,
            "pressure": round(self.pressure, 6),
            "notes": list(self.notes),
        }


def _entropy_term(votes: int, total: int) -> float:
    if total <= 1 or votes <= 0 or votes >= total:
        return 0.0
    p = votes / total
    return -(p * math.log2(p) + (1 - p) * math.log2(1 - p))


def merge_readings(
    readings: Sequence[GestaltReading],
    *,
    contest_tau: float = 0.34,
    entropy_tau: float = 0.6,
    gap_quorum: float = 0.5,
    dedupe_variants: bool = False,
    start_depth: int = 0,
) -> GestaltMerge:
    """合并规则：

    - 每一项投两次票：被几格当前景、被几格当背景；
    - 同时在前景和背景里出现 → **冲突**（多义或误判）；
    - 过半格把它当前景 → 一致图形；
    - 至少 `gap_quorum` 比例的格都报的缺口 → **共缺口**；
    - 冲突占比或立场熵过高 → 判这条链**多义**，不急着收敛。
    """
    if not readings:
        raise ValueError("至少需要一格读法才能合并")
    n = len(readings)
    figure_votes: dict[str, int] = {}
    ground_votes: dict[str, int] = {}
    gap_votes: dict[str, int] = {}
    for reading in readings:
        for item in set(reading.figure):
            figure_votes[item] = figure_votes.get(item, 0) + 1
        for item in set(reading.ground):
            ground_votes[item] = ground_votes.get(item, 0) + 1
        for gap in set(reading.gaps):
            gap_votes[gap] = gap_votes.get(gap, 0) + 1

    items = set(figure_votes) | set(ground_votes)
    contested = sorted(i for i in items if figure_votes.get(i, 0) and ground_votes.get(i, 0))
    agreed = sorted(i for i, c in figure_votes.items() if c * 2 > n)

    # 少数派：只被少数视角看见、**但从没被任何视角当背景**。
    #
    # v5.1 之前这些项被静默丢弃——只有 `agreed`（过半票）进合并结果。
    # 这是设计缺陷，不是取舍：
    # 架构自己的主张是「合并不是并集，靠冲突筛」。可这些项**没有冲突**
    # （没有任何视角说它该退到背景），却被「票数不够」投掉了。
    # 这恰恰违反了「取冲突与共缺口，而不是取共识」这条最核心的理由——
    # 关键项往往只有一两个视角看得见（closure 只看缺口附近，它抓到的项
    # 其它视角大概率看不见），过半门槛会把它们全投掉。
    #
    # 实测 gc-04：25 个候选里 11 项属于这一类，包含关键项 `验签`。
    #
    # 现在把它们单独报出来，由调用方决定用不用——`HiveChainReport`
    # 的分数口径会把它们计入，而「冲突项」仍然单独可查。
    supported = sorted(i for i, c in figure_votes.items() if c * 2 <= n and not ground_votes.get(i, 0))

    quorum = max(1, math.ceil(gap_quorum * n))
    open_gaps = sorted(g for g, c in gap_votes.items() if c >= quorum)

    consensus = (len(agreed) / len(items)) if items else 0.0
    entropy = sum(_entropy_term(figure_votes.get(i, 0), n) for i in items) / len(items) if items else 0.0
    contested_share = (len(contested) / len(items)) if items else 0.0
    ambiguous = bool(items) and (entropy > entropy_tau or contested_share > contest_tau)

    notes: list[str] = []
    if contested:
        notes.append(f"{len(contested)} 项在不同格里同时当前景和背景：材料本身可能多义")
    if supported:
        notes.append(f"{len(supported)} 项只有少数格看见、但从未被当背景：保留待确认")
    if open_gaps:
        notes.append(f"{len(open_gaps)} 处缺口是多数格都报的，优先补")
    if ambiguous:
        notes.append("判为多义：先 reframe，不在这条读法上收敛")
    if not items:
        notes.append("这轮没有格子报出任何项：材料或视角给错了")

    per_cell = tuple(sorted((r.frame or r.cell, tuple(r.figure)) for r in readings))
    return GestaltMerge(
        n_cells=n,
        agreed_figure=tuple(agreed),
        per_cell=per_cell,
        contested=tuple(contested),
        open_gaps=tuple(open_gaps),
        supported=tuple(supported),
        consensus=consensus,
        entropy=entropy,
        ambiguous=ambiguous,
        notes=tuple(notes),
        dedupe_variants=dedupe_variants,
        start_depth=start_depth,
    )


# --------------------------------------------------------------------------
# 格子
# --------------------------------------------------------------------------


class HiveWorker(Protocol):
    """一个蜂巢格：拿到全量材料 + 一个视角，回一次读法。"""

    @property
    def name(self) -> str: ...

    def read(self, material: str, frame: Frame) -> GestaltReading: ...


@dataclass(frozen=True)
class RuleWorker:
    """规则格子：把「怎么看」写死成函数，用来在零 token 下验证链路机制。"""

    name: str
    fn: Callable[[str, Frame], GestaltReading]

    def read(self, material: str, frame: Frame) -> GestaltReading:
        return self.fn(material, frame)


class WorkerError(RuntimeError):
    """一格崩了不该带走整条链：记下来，继续跑。"""


def _validate_worker_reading(reading: GestaltReading) -> None:
    """Reject broken worker contracts before they can contaminate a merge."""
    if not isinstance(reading, GestaltReading):
        raise WorkerError("worker did not return a GestaltReading")
    if (
        isinstance(reading.closure, bool)
        or not isinstance(reading.closure, (int, float))
        or not math.isfinite(reading.closure)
        or not 0 <= reading.closure <= 1
    ):
        raise WorkerError("worker closure must be a finite number between 0 and 1")
    for name in ("figure", "ground", "gaps", "features"):
        items = getattr(reading, name)
        if not isinstance(items, (tuple, list)) or any(not isinstance(item, str) or not item for item in items):
            raise WorkerError(f"worker {name} must contain strings")


@dataclass
class HiveRound:
    index: int
    readings: list[GestaltReading]
    merge: GestaltMerge
    frames: list[Frame]
    failures: list[str] = field(default_factory=list)

    @property
    def attempted_reads(self) -> int:
        """Number of worker.read invocations (not provider retry count)."""
        return self.successful_reads + self.failed_reads

    @property
    def successful_reads(self) -> int:
        return len(self.readings)

    @property
    def failed_reads(self) -> int:
        return len(self.failures)

    def as_dict(self) -> dict[str, Any]:
        return {
            "round": self.index,
            "readings": [r.as_dict() for r in self.readings],
            "merge": self.merge.as_dict(),
            "frames": [f.name for f in self.frames],
            "attempted_reads": self.attempted_reads,
            "successful_reads": self.successful_reads,
            "failed_reads": self.failed_reads,
            "failures": list(self.failures),
        }


# --------------------------------------------------------------------------
# 重放 reducer
# --------------------------------------------------------------------------


def hive_reducer(state: dict[str, Any], entry: LogEntry) -> dict[str, Any]:
    """只读日志条目，不调模型，因此 L1 可逐位重放整条思维链。"""
    s = json.loads(json.dumps(state, ensure_ascii=False))
    p = entry.payload
    if entry.type == "hive.chain.opened":
        s["material_sha256"] = p["material_sha256"]
        s["frames"] = list(p["frames"])
    elif entry.type == "hive.round.opened":
        s["round"] = int(p["round"])
        s["rounds_ran"] = max(s["rounds_ran"], int(p["round"]) + 1)
    elif entry.type == "hive.cell.read":
        s["reads"] += 1
        s["closures"][p["cell"]] = round(float(p["closure"]), 12)
        s["gap_counts"][p["cell"]] = int(p["n_gaps"])
    elif entry.type == "hive.cell.failed":
        s["failures"].append(f"{p['cell']}:{p['error']}")
    elif entry.type == "hive.merge.reported":
        s["consensus_by_round"][str(p["round"])] = round(float(p["consensus"]), 12)
        s["pressure_by_round"][str(p["round"])] = round(float(p["pressure"]), 12)
        s["open_gaps"] = list(p["open_gaps"])
        s["contested"] = list(p["contested"])
        s["ambiguous_rounds"] = s["ambiguous_rounds"] + [int(p["round"])] if p["ambiguous"] else s["ambiguous_rounds"]
    elif entry.type == "hive.reframe":
        s["frames"] = [f for _, f in p["frames"]]
    elif entry.type == "hive.chain.closed":
        s["closed_reason"] = p["reason"]
    return s


HIVE_INITIAL_STATE: dict[str, Any] = {
    "material_sha256": None,
    "frames": [],
    "round": -1,
    "rounds_ran": 0,
    "reads": 0,
    "closures": {},
    "gap_counts": {},
    "failures": [],
    "consensus_by_round": {},
    "pressure_by_round": {},
    "open_gaps": [],
    "contested": [],
    "ambiguous_rounds": [],
    "closed_reason": None,
}


# --------------------------------------------------------------------------
# 配置与报告
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class HiveConfig:
    """阈值不进冻结层：这一层还在实验态，进冻结层会让锚点测试变成噪音。"""

    max_rounds: int = 3
    contest_tau: float = 0.34
    entropy_tau: float = 0.6
    gap_quorum: float = 0.5
    converge_patience: int = 2
    """连续多少轮共缺口不减少就停：防止 reframe 变成无限自问自答。"""

    dedupe_variants: bool = False
    """是否在分配名额前把「同一词根的不同碎片」收成一个候选。

    默认 False 保持既有行为。理由与实测见 `GestaltMerge.dedupe_variants`。
    """

    start_depth: int = 0
    """轮转从各格第几项开始。0 = 第 1 项（历史行为）。

    默认 0 保持既有行为。理由与实测见 `GestaltMerge.start_depth`。
    """


@dataclass(frozen=True)
class HiveChainReport:
    rounds: list[HiveRound]
    first: GestaltMerge
    final: GestaltMerge
    closed_reason: str
    reads: int
    failures: list[str]
    log_path: str | None = None
    l1_bit_exact: bool | None = None

    @property
    def gap_trace(self) -> list[int]:
        return [len(r.merge.open_gaps) for r in self.rounds]

    @property
    def contested_trace(self) -> list[int]:
        return [len(r.merge.contested) for r in self.rounds]

    @property
    def converged(self) -> bool:
        """Structural convergence, not a claim that a conclusion is true or verified."""
        return bool(
            self.closed_reason == "gaps_closed"
            and self.rounds
            and not self.rounds[-1].failures
            and self.final.foreground
            and not self.final.ambiguous
            and not any(r.gaps for r in self.rounds[-1].readings)
            and not self.final.contested
            and not self.final.open_gaps
        )

    @property
    def successful_reads(self) -> int:
        """Successful worker.read invocations; preserves the legacy reads field."""
        return self.reads

    @property
    def failed_reads(self) -> int:
        return len(self.failures)

    @property
    def attempted_reads(self) -> int:
        """All worker.read attempts, including failures. Not network retries or token counts."""
        return self.successful_reads + self.failed_reads

    def as_dict(self) -> dict[str, Any]:
        return {
            "rounds": [r.as_dict() for r in self.rounds],
            "first": self.first.as_dict(),
            "final": self.final.as_dict(),
            "gap_trace": self.gap_trace,
            "contested_trace": self.contested_trace,
            "closed_reason": self.closed_reason,
            "converged": self.converged,
            "reads": self.reads,
            "attempted_reads": self.attempted_reads,
            "successful_reads": self.successful_reads,
            "failed_reads": self.failed_reads,
            "failures": list(self.failures),
            "log_path": self.log_path,
            "l1_bit_exact": self.l1_bit_exact,
        }


def material_digest(material: str) -> str:
    import hashlib

    return hashlib.sha256(material.encode("utf-8")).hexdigest()


def _reframe_all(frames: Sequence[Frame], *, round_index: int, merge: GestaltMerge) -> list[Frame]:
    """下一轮：每格带着冲突与缺口重看，并补一格专门盯闭合。"""
    out = [f.reframed(round_index=round_index, contested=merge.contested, gaps=merge.open_gaps) for f in frames]
    if merge.open_gaps and not any(frame.name == CLOSURE_FRAME.name for frame in frames):
        out.append(CLOSURE_FRAME.reframed(round_index=round_index, contested=merge.contested, gaps=merge.open_gaps))
    return out


def run_hive_chain(
    material: str,
    workers: Sequence[HiveWorker],
    *,
    frames: Sequence[Frame] | None = None,
    cfg: HiveConfig | None = None,
    log: EventLog | None = None,
    frame_factory: Callable[[Sequence[Frame]], list[Frame]] | None = None,
) -> HiveChainReport:
    """跑一条格式塔蜂巢思维链。

    `workers` 与 `frames` 是两条独立的轴：worker 决定「谁在看」，frame 决定「怎么看」。
    轮与轮之间只改 frame，不换 worker——这样链条的变化可以归因到视角，而不是换了人。
    """
    if not workers:
        raise ValueError("至少需要一个格")
    config = cfg or HiveConfig()
    available_frames = list(frames) if frames is not None else list(FRAMES)
    # The factory defines the selected base set, not just a first-round hint.
    # Reframe it on later rounds; do not quietly restore deselected views.
    base_frames = list(frame_factory(available_frames)) if frame_factory else available_frames
    frames_now = list(base_frames)
    if not frames_now:
        raise ValueError("至少需要一个视角")

    state = json.loads(json.dumps(HIVE_INITIAL_STATE))

    def emit(type_: str, payload: dict[str, Any]) -> None:
        nonlocal state
        # No-log runs do not consume replay state; avoid deep-copying and
        # hashing it for every view when the caller did not request a log.
        if log is None:
            return
        probe = LogEntry(seq=0, ts=0, type=type_, payload=payload, prev_hash="", hash="")
        next_state = hive_reducer(state, probe)
        digest = state_digest(next_state)
        log.append(type_, {**payload, "state_digest": digest})
        state = next_state

    emit(
        "hive.chain.opened",
        {
            "material_sha256": material_digest(material),
            "workers": [w.name for w in workers],
            "frames": [f.name for f in frames_now],
            "max_rounds": config.max_rounds,
        },
    )

    rounds: list[HiveRound] = []
    failures: list[str] = []
    prev_open: int | None = None
    stable = 0
    closed_reason = "max_rounds"
    last_merge: GestaltMerge | None = None

    for index in range(config.max_rounds):
        emit("hive.round.opened", {"round": index, "frames": [f.name for f in frames_now]})
        readings: list[GestaltReading] = []
        round_failures: list[str] = []
        for worker in workers:
            for frame in frames_now:
                try:
                    reading = worker.read(material, frame)
                    _validate_worker_reading(reading)
                except Exception as exc:  # 一格崩了不带走整条链
                    message = f"{worker.name}/{frame.name}: {type(exc).__name__}: {exc}"
                    round_failures.append(message)
                    failures.append(message)
                    emit("hive.cell.failed", {"cell": worker.name, "frame": frame.name, "error": str(exc)})
                    continue
                readings.append(reading)
                emit(
                    "hive.cell.read",
                    {
                        "round": index,
                        "cell": worker.name,
                        "frame": frame.name,
                        "closure": reading.closure,
                        "n_gaps": len(reading.gaps),
                        "n_figure": len(reading.figure),
                    },
                )
        if not readings:
            closed_reason = "no_reading"
            emit(
                "hive.merge.reported",
                {
                    "round": index,
                    "consensus": 0.0,
                    "pressure": 1.0,
                    "open_gaps": [],
                    "contested": [],
                    "ambiguous": True,
                },
            )
            break

        merge = merge_readings(
            readings,
            contest_tau=config.contest_tau,
            entropy_tau=config.entropy_tau,
            gap_quorum=config.gap_quorum,
            dedupe_variants=getattr(config, "dedupe_variants", False),
            start_depth=getattr(config, "start_depth", 0),
        )
        last_merge = merge
        emit(
            "hive.merge.reported",
            {
                "round": index,
                "consensus": merge.consensus,
                "pressure": merge.pressure,
                "open_gaps": list(merge.open_gaps),
                "contested": list(merge.contested),
                "ambiguous": merge.ambiguous,
            },
        )
        rounds.append(HiveRound(index, readings, merge, list(frames_now), round_failures))

        # No common gaps is NOT proof of complete evidence (failed views,
        # minority gaps and high entropy can all hide unresolved issues).
        if not merge.open_gaps and not merge.contested:
            if round_failures:
                closed_reason = "partial_reading"
            elif not merge.foreground:
                closed_reason = "no_evidence"
            elif merge.ambiguous:
                closed_reason = "ambiguous"
            elif any(r.gaps for r in readings):
                closed_reason = "unresolved_gaps"
            else:
                closed_reason = "gaps_closed"
            break
        current_open = len(merge.open_gaps)
        if prev_open is not None and current_open >= prev_open:
            stable += 1
        else:
            stable = 0
        prev_open = current_open
        if stable >= config.converge_patience:
            closed_reason = "stalled"
            break
        if index + 1 >= config.max_rounds:
            break

        frames_now = _reframe_all(base_frames, round_index=index + 1, merge=merge)
        emit(
            "hive.reframe",
            {"round": index, "frames": [[f.principle, f.name] for f in frames_now]},
        )

    successful = sum(len(r.readings) for r in rounds)
    emit(
        "hive.chain.closed",
        {
            "reason": closed_reason,
            "rounds": len(rounds),
            "attempted_reads": successful + len(failures),
            "successful_reads": successful,
            "failed_reads": len(failures),
        },
    )
    if not rounds:  # 一轮都没读成
        empty = GestaltMerge(n_cells=0, ambiguous=True, notes=("没有成功读数",))
        return HiveChainReport([], empty, empty, closed_reason, 0, failures)

    return HiveChainReport(
        rounds=rounds,
        first=rounds[0].merge,
        final=last_merge or rounds[-1].merge,
        closed_reason=closed_reason,
        reads=successful,
        failures=failures,
    )


__all__ = [
    "ABSTRACTION_FRAMES",
    "CLOSURE_FRAME",
    "FRAMES",
    "HIVE_INITIAL_STATE",
    "Frame",
    "GestaltMerge",
    "GestaltReading",
    "HiveChainReport",
    "HiveConfig",
    "HiveRound",
    "HiveWorker",
    "RuleWorker",
    "hive_reducer",
    "material_digest",
    "merge_readings",
    "run_hive_chain",
]
