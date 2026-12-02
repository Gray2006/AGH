"""链图：把材料里的「谁交给谁、谁之后是谁」真的算成一张有向图。

**为什么这是 AGH 缺的那块**

到 v5.2 为止，五个视角都是**局部的计数**：谁出现几次、谁挨着谁、谁在缺口附近。
它们**没有任何一个**在算「这几个项串成一条链」。而 32 道题的 key_items
恰恰**全部是链上的节点**（parse_args → make_context → UsageError → echo）。

所以之前的失败模式是固定的：格子报出一堆高频项和动词残渣（`交给`、`之后`），
关键节点被挤掉。

**这一层做什么**

1. 抽**有向边**：从「A 调用 B」「A 把 X 交给 B」「A 之后 B」这类句式里
   抽出 A → B，A 是主语/前件，B 是宾语/后件
2. 用边建图，算**主干**：入度为 0 的起点出发，取最长可达路径——
   那就是这条材料的主线
3. 主干上的节点直接当前景，且**优先级高于高频项**
4. 主干断了的地方（有出度没入度、或反之）就是缺口

**与既有视角的关系**

这不是第六个格式塔视角，它是**结构运算**——`hive_layers.py` 里
`StructuralWorker` 想做但做不动的事（它只有共现，没有方向）。
链图有方向，所以能回答「谁是起点、谁是终点、中间经过谁」。

**边界**

- 只认材料里**显式写出**的关系词，不做指代消解。写「它」「该模块」的地方会断链。
- 中文没有形态标记，主宾判定靠词序 + 关系词位置，会有错。
  所以主干只作为**优先级提示**，不是硬过滤——报错时不至于把全对的全删掉。
"""

from __future__ import annotations

import itertools
import re
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

__all__ = [
    "CHAIN_RELATIONS",
    "ChainGraph",
    "build_chain_graph",
    "chain_frame",
    "thin_residue",
]


#: 关系词：分三类，方向不同。
#: - forward：A 关系词 B → A 在前，B 在后
#: - backward：A 关系词 B → B 在前（「A 来自 B」「A 由 B 决定」）
#: - 无向共现不进图（那已经有 proximity 视角了）
FORWARD_RELATIONS = (
    "调用",
    "交给",
    "传给",
    "写入",
    "写入到",
    "解析",
    "收集",
    "生成",
    "返回",
    "得到",
    "指向",
    "派发",
    "投递",
    "追加",
    "读取",
    "triggers",
    "calls",
    "writes",
    "sends",
)

BACKWARD_RELATIONS = (
    "来自",
    "由",
    "取决于",
    "来源于",
)

#: 时序词：两侧的项按书写顺序前后相连
#: 时序词：用于判定「这句在列举一个有序序列」。
#: 必须覆盖材料里实际出现的说法——早期只收了「然后/接着/最后」，
#: 而题目写的是「依次是 / 随后 / 依次经过」，导致边数归零、主干全废。
TEMPORAL_RELATIONS = (
    "之后",
    "然后",
    "接着",
    "先",
    "再",
    "最后",
    "依次",
    "依次是",
    "依次经过",
    "随后",
    "末端",
    "接着是",
    "顺序为",
    "→",
    "->",
)

CHAIN_RELATIONS: tuple[str, ...] = FORWARD_RELATIONS + BACKWARD_RELATIONS + TEMPORAL_RELATIONS


#: 动词残渣：抽词器会把「交给」「之后」这类连接词本身当项报出来。
#: 这类词几乎从不承载「少了它整件事就塌」的信息，进图会污染主干。
RESIDUE = frozenset(
    {
        "交给",
        "调用",
        "之后",
        "然后",
        "接着",
        "最后",
        "直接",
        "返回",
        "得到",
        "生成",
        "写入",
        "传给",
        "指向",
        "来自",
        "由",
        "再",
        "先",
        "时",
        "后",
        "前",
        "中",
        "里",
        "上",
        "下",
    }
)


#: 词边缘的虚词/时态标记：带这些开头或结尾的片段多是切分残渣（`时调用`、`门先`）。
_EDGE_NOISE = (
    "时",
    "后",
    "前",
    "先",
    "再",
    "只",
    "都",
    "每",
    "已",
    "被",
    "把",
    "从",
    "向",
    "对",
    "给",
    "和",
    "与",
    "且",
    "而",
    "就",
    "也",
    "还",
    "很",
    "更",
    "最",
    "又",
    "才",
    "并",
    "或",
    "里",
    "上",
    "下",
    "中",
    "的",
    "了",
    "着",
    "过",
    "由",
    "于",
    "之",
)

#: 动词词尾：结尾是这些的多半是「X调用」「X返回」这类动宾残渣，不是实体。
#: 链路句里的连接词残渣：它们出现在主干上纯粹是因为句式，
#: 不承载任何「这件事的承担者」的信息。
_SEQ_NOISE = (
    "依次经",
    "依次是",
    "依次",
    "末端",
    "随后",
    "接着是",
    "接着",
    "顺序为",
    "然后",
    "最后",
    "链路",
    "链路上",
    "先",
    "再",
)

#: 方位字：只有在**词首且片段很短**时才当残渣（见 is_atomic）。
_POSITIONAL = frozenset("上下中里内外前后")

#: 方位字开头/结尾但确实是完整名词的复合词。白名单而非规则：
#: 中文里这类词没有可靠形态特征，硬套规则必然把 `上游`、`路由` 一起拒掉。
#: 虚词/情态词尾巴：以这些结尾的片段是半句，不是承担者。
#: `前必须`、`备份完成`、`能删旧数据` 这类都是抽词把句子切歪的产物——
#: 它们以情态词或副词收尾，说明后面还有话没说完。
#: 名词后缀字：出现在片段**开头**时说明这个片段是从词中间切出来的
#: （`列由`、`器消费`、`送器`、`表写进`）。
_SUFFIX_HEADS = frozenset("器表池端层链站库柜站")

_FUNCTION_TAIL = (
    "必须",
    "才能",
    "才能删",
    "完成",
    "已经",
    "一直",
    "还是",
    "仍然",
    "然后",
    "之后",
    "之前",
    "否则",
    "一旦",
    "就",
    "才",
    "才能",
    "会",
    "要",
    "能",
    "得",
    "着",
    "过",
    "了",
)

_COMPOUND_OK = frozenset(
    {
        "上游",
        "下游",
        "上游池",
        "下游表",
        "中继",
        "中继进程",
        "上下文",
        "路由",
        "路由表",
        "时序库",
        "中间件",
        "内存",
        "外键",
        "后端",
        "前件",
    }
)

_VERB_TAIL = (
    "调用",
    "交给",
    "传给",
    "写入",
    "返回",
    "得到",
    "生成",
    "指向",
    "解析",
    "收集",
    "读取",
    "追加",
    "删除",
    "打印",
    "启动",
    "结束",
    "触顶",
    "下降",
    "倒退",
)


def is_atomic(item: str) -> bool:
    """这个片段看起来是不是一个**完整的原子项**。

    中文没有分词器时，抽出来的片段分两种：
    - 原子项：`验证器`、`回滚`、`分组键`、`折叠` —— 它们能当链上的节点
    - 切分残渣：`时调用`、`调度器每`、`里先读`、`门先` —— 它们只是半句话

    判据（按实测的残渣形状定，不是拍脑袋）：

    1. 不以虚词/时态词开头（`时调用`、`门先`）
    2. 不以虚词结尾（`调度器每`、`由前六项`）
    3. 不以动词结尾（`型调用`、`结果写进`）—— 除非它整段就是那个动词（`回滚`、`变异`）
    4. 不含标点或空格
    5. **长度上限只对中文生效**。ASCII 标识符（`reconstruction_schema`）本来就是
       一个词，没有「太长所以是半句」这回事。这条一开始写错，把最该保留的项全拒了。

    宁可漏掉真项，也不要让残渣进图：残渣会抢走主干位置，
    而主干是用来决定「谁当前景」的，放进去就是灾难。
    """
    text = item.strip()
    if not text or len(text) < 2:
        return False
    if any(ch in text for ch in " \t，,、。；;：:！!？?（）()【】[]"):
        return False

    # 纯 ASCII 标识符一律接受（parse_args、UsageError、reconstruction_schema）
    if all(ord(ch) < 128 for ch in text):
        return len(text) >= 2

    if len(text) > 6:
        return False

    # 整段就是一个已知动词 → 名词化用法，接受（回滚、变异、折叠）
    if text in RESIDUE:
        return False
    if text in _KNOWN_NOMINAL:
        return True

    if text in _SEQ_NOISE:
        return False
    if any(text.startswith(n) and text != n for n in _SEQ_NOISE):
        return False

    # 方位字（上/下/中/里）只在**词首且片段很短**时当残渣。
    # 单字判据太宽：`中继进程`、`上游`、`下游`、`上下文` 都是实词，
    # 却被「首字是方位字」这条全拒了（实测 v2 有 8 个关键项因此丢失）。
    if text in _COMPOUND_OK:
        return True
    # 从词中间切出来的碎片：首字是名词后缀字（`列由`、`器消费`、`表写进`）
    if len(text) >= 2 and text[0] in _SUFFIX_HEADS:
        return False
    # 以情态词/副词收尾 = 半句（`前必须`、`备份完成`）
    if len(text) > 2 and any(text.endswith(t) and text != t for t in _FUNCTION_TAIL):
        return False
    if text[0] in _POSITIONAL and len(text) <= 2:
        return False
    if text[-1] in _EDGE_NOISE:
        return False
    return all(not (text.endswith(tail) and text != tail) for tail in _VERB_TAIL)


#: 名词化的动词：自身就是实体（「回滚」是一个操作，「折叠」是一个步骤）
_KNOWN_NOMINAL = frozenset(
    {
        "变异",
        "回滚",
        "折叠",
        "渲染",
        "过滤",
        "仲裁",
        "打分",
        "验签",
        "熔断",
        "限流",
        "采样",
        "预热",
        "灰度",
        "幂等",
        "重试",
        "超时",
        "背压",
        "死锁",
        "演进",
        "水位",
        "热更新",
        "蓝绿",
        "分片",
        "校验",
        "去重",
        "聚合",
        "抑制",
        "穿透",
        "击穿",
    }
)


def thin_residue(items: Sequence[str]) -> list[str]:
    """只留下原子项。残渣进图会抢走主干位置，而主干决定谁当前景。"""
    out: list[str] = []
    for raw in items:
        if is_atomic(raw) and raw not in out:
            out.append(raw.strip())
    return out


@dataclass(frozen=True)
class ChainGraph:
    """从材料抽出的有向图。节点是项，边是「先于」关系。"""

    nodes: tuple[str, ...] = ()
    edges: tuple[tuple[str, str], ...] = ()
    sources: tuple[str, ...] = ()
    """入度为 0 的节点：链条的起点。"""
    sinks: tuple[str, ...] = ()
    """出度为 0 的节点：链条的终点。"""
    trunk: tuple[str, ...] = ()
    """最长路径：材料的主干。这是链图最重要的输出。"""

    @property
    def n_edges(self) -> int:
        return len(self.edges)

    @property
    def branching(self) -> int:
        """分叉数：出度 > 1 的节点总数。分叉多说明材料不是一条链，是一片网。"""
        out_degree: dict[str, int] = {}
        for a, _ in self.edges:
            out_degree[a] = out_degree.get(a, 0) + 1
        return sum(1 for v in out_degree.values() if v > 1)

    @property
    def broken(self) -> tuple[str, ...]:
        """断链处：既不是起点也不是终点的孤立节点。"""
        on_trunk = set(self.trunk)
        return tuple(n for n in self.nodes if n not in on_trunk)

    def as_dict(self) -> dict[str, Any]:
        return {
            "nodes": list(self.nodes),
            "n_edges": self.n_edges,
            "sources": list(self.sources),
            "sinks": list(self.sinks),
            "trunk": list(self.trunk),
            "branching": self.branching,
        }


def _sentences(material: str) -> list[str]:
    return [p.strip() for p in re.split(r"[。；;！!？?\n]", material) if p.strip()]


def _longest_path(nodes: Sequence[str], edges: Sequence[tuple[str, str]]) -> tuple[str, ...]:
    """DAG 上最长路径（节点数最多）。

    实现要点（前一版错在这里，返回的全是单节点路径）：

    1. **不用记忆化**。图里可能有环，带缓存的 DFS 会把「在环里提前返回」
       的结果缓存成正确答案，之后所有起点都拿到同一个短路径。
    2. **环靠 `seen` 剪枝**，不走回头路，但不因此终止整条搜索。
    3. 起点优先取入度 0 的节点；如果整张图全是环（或没有入度 0 的点），
       退到「所有节点都当起点试一遍」，取最长的那个。

    实测：gc-01 的图有 21 条边、`parse_args → build_parser → Command.make_context`
    是真实存在的三段链，但旧实现只返回 `('CLI',)`。
    """
    adj: dict[str, list[str]] = {}
    indeg: dict[str, int] = dict.fromkeys(nodes, 0)
    for a, b in edges:
        adj.setdefault(a, []).append(b)
        indeg[b] = indeg.get(b, 0) + 1

    order = {n: i for i, n in enumerate(nodes)}

    def walk(node: str, seen: frozenset[str]) -> tuple[str, ...]:
        longest: tuple[str, ...] = (node,)
        for nxt in adj.get(node, []):
            if nxt in seen:
                continue  # 环：不走回头路，但继续试别的分支
            cand = (node, *walk(nxt, seen | {node}))
            if len(cand) > len(longest):
                longest = cand
            elif len(cand) == len(longest) and len(cand) > 1 and order.get(cand[1], 0) < order.get(longest[1], 0):
                # 同长度时按书写顺序取，保证可复现
                longest = cand
        return longest

    starts = [n for n in nodes if indeg.get(n, 0) == 0] or list(nodes)
    overall: tuple[str, ...] = (nodes[0],) if nodes else ()
    for start in starts:
        path = walk(start, frozenset())
        if len(path) > len(overall):
            overall = path
    return overall


def build_chain_graph(material: str, items: Sequence[str] | None = None) -> ChainGraph:
    """从材料建有向图并抽出主干。

    `items` 给了就用它当节点全集（通常是已经抽好的候选），
    没给就现场从材料里找出现在句中的项。给 `items` 更好：
    保证图里的节点和视角看到的候选是同一套。
    """
    from .hive_rule import extract_items

    pool = list(items) if items is not None else extract_items(material)
    pool = thin_residue(pool)
    if not pool:
        return ChainGraph()

    # 只保留在材料里真的出现的节点
    known = [i for i in pool if i in material]
    if not known:
        return ChainGraph(nodes=tuple(pool))

    edges: list[tuple[str, str]] = []
    cross: list[tuple[str, str]] = []
    sents = _sentences(material)

    for sent in sents:
        present = [i for i in known if i in sent]
        if len(present) >= 2:
            edges.extend(_edges_from_sentence(sent, present))

    # **跨句顺接**：材料的主干常常横跨好几个句子（gc-01 的
    # `parse_args` 在第 0 句、`echo` 在第 3 句），而句内关系词只覆盖 17% 的
    # 关键项。这里给「相邻两句」建一条弱边：
    #
    #   上一句最后一个项 → 下一句第一个项
    #
    # 为什么是弱边而不是全连：全连会让图变成一条链上串所有项，
    # 主干就不再是「主线」而是「全部」。只连句际的接口，才保留「链」的语义。
    heads: list[list[str]] = []
    for sent in sents:
        present = sorted([i for i in known if i in sent], key=lambda i: sent.find(i))
        if present:
            heads.append(present)
    strong_sents: list[bool] = [
        any(r in sent for r in FORWARD_RELATIONS) for sent in sents if any(i in sent for i in known)
    ]
    for idx, (prev, nxt) in enumerate(itertools.pairwise(heads)):
        if not prev or not nxt or prev[-1] == nxt[0]:
            continue
        # 只连接**两侧都含强关系词**的相邻句。噪声句会把图连成一团：
        # 实测未加此限制时，gv-01 的主干是「配色 → 四轮 → 讨论配色 → …」，
        # 全是噪声段的词，真正的链路 `缓冲 → 队列 → 消费端` 反而排在后面。
        if idx < len(strong_sents) - 1 and strong_sents[idx] and strong_sents[idx + 1]:
            cross.append((prev[-1], nxt[0]))

    # 去重保序。跨句顺接排在句内边之后：句内关系词是强证据，
    # 跨句顺接只是弱证据，放在后面可以让相同的边优先保留强的那条。
    edges.extend(cross)
    seen: set[tuple[str, str]] = set()
    uniq: list[tuple[str, str]] = []
    for e in edges:
        if e not in seen:
            seen.add(e)
            uniq.append(e)

    nodes = list(dict.fromkeys([n for e in uniq for n in e] + known))
    indeg: dict[str, int] = dict.fromkeys(nodes, 0)
    outdeg: dict[str, int] = dict.fromkeys(nodes, 0)
    for a, b in uniq:
        outdeg[a] = outdeg.get(a, 0) + 1
        indeg[b] = indeg.get(b, 0) + 1

    sources = tuple(n for n in nodes if indeg.get(n, 0) == 0 and outdeg.get(n, 0) > 0)
    sinks = tuple(n for n in nodes if outdeg.get(n, 0) == 0 and indeg.get(n, 0) > 0)
    trunk = _longest_path(nodes, uniq)
    # 主干再筛一遍原子性：路径经过的中间节点可能仍是碎片
    # （节点池已经过滤过，但路径搜索会连到边端点上）。主干决定谁当前景，
    # 混进碎片就等于用一个半句话占掉了关键项的名额。
    trunk = tuple(n for n in trunk if is_atomic(n)) or trunk

    return ChainGraph(
        nodes=tuple(nodes),
        edges=tuple(uniq),
        sources=sources,
        sinks=sinks,
        trunk=trunk,
    )


def _edges_from_sentence(sent: str, present: Sequence[str]) -> list[tuple[str, str]]:
    """从一个句子里抽有向边。

    关键判断：关系词左边有多个项时，谁是主语？

    「parse_args 把 argv 交给 build_parser」——左边是 `parse_args` 和 `argv`。
    如果只取紧邻的 `argv`，就得到 `argv → build_parser`，那条链就断了。
    正确的主语是**句首那个项**（`parse_args`），因为中文是话题优先的，
    句首名词通常是施事。

    所以规则是：左取**句首项**（若句首项与关系词之间还夹着别的项，
    那些是宾语/工具，不是主语），右取**关系词后第一项**。

    「然后」「之后」这类时序词两侧都要连，因为它们是纯粹的次序标记。
    """
    ordered = sorted(present, key=lambda i: sent.find(i))
    if len(ordered) < 2:
        return []

    edges: list[tuple[str, str]] = []
    head = ordered[0]  # 句首项：默认主语

    for rel in FORWARD_RELATIONS:
        pos = sent.find(rel)
        if pos < 0:
            continue
        left = [i for i in ordered if sent.find(i) < pos]
        right = [i for i in ordered if sent.find(i) > pos]
        if not right:
            continue
        # 主语：句首项在左边就用句首项，否则退到最近的左边项
        subject = head if head in left else (left[-1] if left else None)
        if subject is None:
            continue
        edges.append((subject, right[0]))
        # 宾语也连上：`parse_args 把 argv 交给 build_parser` 里 argv 也在链上
        # （它是被传递的数据），但不作为主干的优先依据——它排在主语后面
        for extra in left:
            if extra != subject:
                edges.append((extra, right[0]))

    for rel in BACKWARD_RELATIONS:
        pos = sent.find(rel)
        if pos < 0:
            continue
        left = [i for i in ordered if sent.find(i) < pos]
        right = [i for i in ordered if sent.find(i) > pos]
        if not left or not right:
            continue
        # 「A 来自 B」：B 在前
        edges.append((right[0], left[-1]))

    # 句内时序边。判据不是「有没有关系词」，而是「这句是不是在列举序列」。
    #
    # v2 的链路句写的是「依次是 缓冲、然后 队列、随后 消费端」——
    # 没有调用/交给这类词，只有时序标记。用强关系词做门会全灭（实测边数归零）。
    # 而噪声句里同一个词反复出现，项之间夹着大段修饰语。
    #
    # 序列句的两个特征：
    #   1. 至少两个不同的时序标记
    #   2. 句内没有重复出现的项（噪声就是在重复）
    if sum(1 for r in TEMPORAL_RELATIONS if r in sent) >= 2 and len(set(ordered)) == len(ordered):
        for prev, nxt in itertools.pairwise(ordered):
            if prev != nxt:
                edges.append((prev, nxt))

    return edges


def chain_frame():
    """链图作为一个视角：它不看字面密度，看的是「在不在主干上」。"""
    from .hive import Frame

    return Frame(
        name="chain",
        principle="链",
        figure_hint="主线上的节点：起点、中间环节、终点",
        ground_hint="不在主干上的旁支项",
        question="这条链从哪开始、经过谁、到哪结束？",
        mode="chain",
    )
