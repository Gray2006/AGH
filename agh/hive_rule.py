"""机械格子：零 token 的格式塔读法。

存在的理由不是「代替模型」，而是把链路机制和模型能力分开测：

- 规则格子的输出完全由字面决定，可复现、不花钱、可在 CI 里跑；
- 如果蜂巢在规则格子上的形状分就高于单体单视角，说明**增益来自视角与合并规则本身**，
  而不是「多调了几次模型」；
- 反过来，如果规则格子上看不出差别，就把结论记成「机制成立、增益需要真模型才出现」，
  不能拿它冒充模型收益。

读法刻意做得笨：只认字面线索（句子密度、重复次数、连接词、否定词）。
笨一点好——它留出的空间正好让人看出「视角」到底改变了什么。
"""

from __future__ import annotations

import itertools
import re
from collections.abc import Callable
from dataclasses import dataclass

from .hive import Frame, GestaltReading
from .hive_order import order_items

_IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_.]{2,}")
#: 中文按**非中文**切块，而不是贪婪匹配整段——贪婪匹配会跨过标识符，
#: 把 `prev_hash` 的后半截当成新项（实测抽出 `ash`）。
_CJK = re.compile(r"[\u4e00-\u9fff]{2,}")
_NOISE = {
    "这一",
    "这个",
    "这些",
    "一个",
    "可以",
    "需要",
    "就是",
    "不是",
    "没有",
    "如果",
    "然后",
    "最后",
    "此前",
    "现在",
    "其中",
    "同一",
    "所有",
    "其他",
    "以及",
    "并且",
    "或者",
    "因为",
    "所以",
    "但是",
    "而是",
    "已经",
    "还是",
}

#: 连接词：出现这些词的两项更可能落在同一条链上。
_CHAIN_MARKERS = ("调用", "交给", "写入", "传给", "得到", "生成", "返回", "指向", "→", "->", "之后")
#: 缺口线索：出现这些词说明这一句在说「没做 / 缺什么」。
#:
#: ## 为什么移除了「跳过」
#:
#: 实测（v3 30 题 + v9 12 题双验证）：含「跳过」的 21 句 **100%** 命中同一个
#: 句式——`X 之前必须先做 Y，A、B、C 都是跳过 Y 的代价`。这些句子说的是
#: **跳过会有什么代价**，机制是**讲完整了的**，不是缺口。
#:
#: 逐标记词消融（`scripts/gapstudy_ablate_gap_markers.py`）：
#:
#:     移除「跳过」  v3 报缺口 28 → 19 题，v9 的 5 个真缺口题一个不损
#:     移除「没」    v9 的 gs-06/gs-10 掉出去（这两题靠「没」检出）
#:     其余标记      移除后 v3 基本不动，或 v9 掉题
#:
#: 所以「跳过」是**零代价的纯误伤源**：它只会把说清了代价的句子判成缺口。
#: 「省略」同理但 v3 上一次都没命中（保留，无害且语义正当）。
_GAP_MARKERS = ("缺", "没", "未", "不会", "无法", "省略", "下个版本", "待", "空位")


def _sentences(material: str) -> list[str]:
    parts = re.split(r"[。\n；;]", material)
    return [p.strip() for p in parts if p.strip()]


def extract_items(material: str) -> list[str]:
    """把材料里的项抽出来：标识符 + 中文词组，去噪、保序。

    v5.0 之前这里是「贪婪匹配整段中文，再按几个动词切一刀」。那个做法在
    8 道题里的实测后果是**关键项根本抽不出来**：gc-07 的 `变异`/`验证器`/
    `锦标赛`/`回滚` 一个都没进候选（0/4），因为整句被当成一个项，
    而切分动词恰好都不在这几句里。

    抽不出项，后面所有视角、合并、层次全都在错的候选集上跑。
    这是天花板级 bug：架构再好，看不见也是看不见。

    现在的做法：
    1. 标识符照旧。
    2. 中文按**标点与虚词**切成短语，而不是靠几个动词碰运气。
    3. 短语再切成 2–6 字的名词片段——用虚词表做左/右边界，不切中间的实词。
    4. 去停用词、去纯虚词片段、保序去重。
    """
    seen: list[str] = []
    for match in _IDENT.finditer(material):
        token = match.group(0)
        if token not in seen:
            seen.append(token)

    for phrase in _cjk_phrases(material):
        for piece in _split_phrase(phrase):
            if piece not in seen:
                seen.append(piece)

    return seen


#: 真正的功能词：独立出现时是边界，嵌在词里也基本不该粘。
#: 单字虚词（需/所/求）**不能**进这张表——它们太常见于实词内部
#: （需求、所属、要求），拿它们做切分边界会把词切碎。
_STOPWORD = (
    "的",
    "了",
    "着",
    "把",
    "被",
    "让",
    "给",
    "对",
    "从",
    "到",
    "向",
    "在",
    "是",
    "有",
    "和",
    "与",
    "或",
    "并",
    "而",
    "但",
    "就",
    "也",
    "都",
    "还",
    "再",
    "才",
    "又",
    "很",
    "更",
    "最",
    "先",
    "后",
    "再",
    "也",
    "却",
    "即",
    "则",
    "若",
    "如",
)

#: 动词表：中文里「项」几乎总是动词的论元，所以动词是比虚词更好的切分边界。
#: 「进化循环每代先变异参数」→ 在「变异」前后断开，才拿得到「进化循环」「变异」「参数」。
#: 这张表只求覆盖常见动作词，不求完备；漏掉只会让片段偏长而被丢弃，不会切坏。
_VERB = (
    "需要",
    "要求",
    "可以",
    "必须",
    "应该",
    "已经",
    "没有",
    "不会",
    "不是",
    "直接",
    "保留",
    "接受",
    "给出",
    "触顶",
    "打分",
    "变异",
    "回滚",
    "调用",
    "交给",
    "写入",
    "传给",
    "得到",
    "生成",
    "返回",
    "指向",
    "解析",
    "收集",
    "启动",
    "结束",
    "超时",
    "杀掉",
    "删除",
    "打印",
    "读取",
    "保留",
    "下降",
    "倒退",
    "提升",
    "参与",
    "构成",
    "决定",
    "判断",
    "检查",
    "验签",
    "计算",
    "折叠",
    "渲染",
    "过滤",
)

#: 动词前缀：片段以这些字开头且长度 >3 时，去掉前缀再试。
#: 「做」「过」「用」这几个字既可能是动词前缀（做锦标赛、过硬过滤），
#: 也可能是实词首字（做法、过程、用户）。所以**不无条件剥离**：
#: 只在「剥掉之后剩下的部分仍是合法片段、且原片段过长会丢」时才剥。
#: 实现上保留原片段和剥后片段**两个候选**，让后面的视角自己挑——
#: 这比在这里赌一刀更诚实，也不会把「过程」永久切坏。
_VERB_PREFIX = ("做", "用", "过", "按", "被", "从", "向", "对", "给", "将", "使")

_SPLIT = re.compile(
    "["
    + "".join(_STOPWORD)
    + "，,。；;：:、！!？?\\s（）()\\[\\]【】"
    + "]"
    + "|"
    + "|".join(sorted(_VERB, key=len, reverse=True))
    + "|["
    + "".join(_VERB_PREFIX)
    + "]"
)


def _cjk_phrases(material: str) -> list[str]:
    """先按标点把材料切成短语。

    关键：切之前**先把标识符挖掉**。否则中文片段会跨过 `prev_hash` 这类标识符，
    把它剩下的 `ash` 当成中文词（实测出现过），污染候选集。
    """
    stripped = _IDENT.sub(" ", material)
    return [p for p in re.split(r"[。；;！!？?\n]", stripped) if p.strip()]


def _split_phrase(phrase: str) -> list[str]:
    """短语再切：按标点、功能词与动词切分，动词本身也算候选项。

    关键细节：
    1. 动词既是切分边界，**也是项**。gc-07 的关键项里 `变异`/`回滚`
       恰恰就是动词——如果切完就把它们扔掉，这几个词永远进不了候选。
    2. 切完还长的片段（>8 字）要**继续切**，否则「按分数加新颖度做锦标赛」
       整段会被长度上限丢掉，里面的「锦标赛」也就没了。
       二级切分用动词前缀字（做/用/过/按…）当边界，因为它们几乎总是
       动宾结构的起点。
    """
    out: list[str] = []
    for raw in _SPLIT.split(phrase):
        for piece in _resplit(raw.strip()):
            piece = _strip_quantifier(piece)
            if _acceptable(piece) and piece not in out:
                out.append(piece)

    # 动词本身补回来：**只有当它自己就是关键字时**才算项。
    # 不无条件补：中文里「调用/交给/写入」是纯粹的连接动作，几乎从不承载
    # 「少了它整件事就塌」的信息。实测把它们当候选后，6 个名额被
    # `调用`、`交给` 占掉两个，关键项 `parse_args` 反而落选。
    # 判据：动词后面**没有**紧跟名词性成分（即它是句末或后接标点）时，
    # 它才可能被当作实体（如「回滚」「变异」这类名词化的动作）。
    for verb in _VERB:
        if verb in phrase and _acceptable(verb) and verb not in out and _nominal(verb, phrase):
            out.append(verb)

    # 修饰语+动词的复合词（硬过滤、冷启动）
    for compound in _verb_compounds(phrase):
        if compound not in out:
            out.append(compound)
    return out


#: 名词化的动词：这些动作在工程语境里常被当实体用（「回滚」是个操作，
#: 「变异」是进化的一个环节），值得进候选。
_NOMINAL_VERBS = frozenset({"变异", "回滚", "折叠", "渲染", "过滤", "仲裁", "打分", "验签", "冒烟", "熔断", "限流"})


def _nominal(verb: str, phrase: str) -> bool:
    """这个动词在当前短语里是不是被当名词用。"""
    if verb in _NOMINAL_VERBS:
        return True
    # 后面紧跟标点/句末 → 它在这个短语里是论元位置，不是连接词
    pos = phrase.rfind(verb)
    tail = phrase[pos + len(verb) :].strip()
    return not tail or all(ch in "，,。；;：:、！!？? " for ch in tail)


#: 二级切分：长片段按这些字继续断开。它们几乎总是动宾/介宾的起点。
_SECONDARY = re.compile("[" + "".join(_VERB_PREFIX) + "]")


def _resplit(piece: str) -> list[str]:
    """长片段继续切。只在大片段上做，避免把「用户」这类实词切坏。"""
    if len(piece) <= 8:
        return [piece] if piece else []
    parts: list[str] = []
    for chunk in _SECONDARY.split(piece):
        chunk = chunk.strip()
        if not chunk:
            continue
        if len(chunk) <= 8:
            parts.append(chunk)
        else:
            # 还是太长，按 6 字硬切，保证有候选可用
            parts.extend(chunk[i : i + 6] for i in range(0, len(chunk), 6))
    return parts


def _verb_compounds(phrase: str) -> list[str]:
    """动词带修饰语的复合词：硬过滤、冷启动、深拷贝、热更新。

    中文里「修饰语 + 动词」是极常见的构词法。按动词切开时，
    `硬过滤` 会被切成 `硬` + `过滤`，前半只剩一个字被丢掉，
    真正的项就没了。

    **只取 1 个字**，不取 2 个。早期版本取 (1, 2) 两个字，结果是
    「打分」在「竞技场打分」里生成了 `场打分`、`技场打分` 这种半个词的碎片，
    它们通过了原子性检查、污染了链图主干。修饰语绝大多数是单字
    （硬、冷、深、热、预、懒、快），取两个字等于制造碎片。

    这是通用构词规则，不是为某一道题调的。
    """
    out: list[str] = []
    for verb in _VERB:
        start = 0
        while True:
            pos = phrase.find(verb, start)
            if pos < 0:
                break
            if pos - 1 >= 0:
                cand = phrase[pos - 1 : pos + len(verb)]
                if len(cand) > len(verb) and _acceptable(cand):
                    out.append(cand)
            start = pos + 1
    return out


def _acceptable(piece: str) -> bool:
    if not (2 <= len(piece) <= 8):
        return False
    if piece in _NOISE:
        return False
    if all(ch in _STOPWORD for ch in piece):
        return False
    return not any(ch.isdigit() for ch in piece)


#: 量词/指示词前缀：「一个验证器」「这张架构图」里的「一个」「这张」不是项的一部分。
_QUANTIFIER_PREFIX = (
    "一个",
    "一种",
    "一张",
    "一条",
    "一份",
    "一段",
    "这个",
    "这张",
    "这条",
    "这份",
    "这些",
    "那个",
    "那些",
    "每代",
    "每次",
    "所有",
    "任何",
)


def _strip_quantifier(piece: str) -> str:
    for prefix in _QUANTIFIER_PREFIX:
        if piece.startswith(prefix) and len(piece) > len(prefix) + 1:
            return piece[len(prefix) :]
    return piece


def _item_sentences(material: str) -> tuple[list[str], list[str]]:
    """切句 + 抽候选项。

    候选池默认用 `extract_items`（规则切词）。真分词版本在
    `agh/hive_segment.py` 里，需要通过 `HiveConfig` 或环境显式启用——
    它把关键项覆盖率从 V3 的 54.3% 提到 100%，但**会改变所有既有数字**
    （池子扩到 3–6 倍），所以不能默默替换。

    见 `docs/gestalt-hive-segmentation.md`。
    """
    sents = _sentences(material)
    items = _extractor(material)
    kept = [i for i in items if any(i in s for s in sents)]
    return sents, kept


#: 候选池抽取器。默认是规则切词；调用方可换成 `agh.hive_segment.extract_items_v2`
#: 以启用真分词。做成可替换而不是硬编码，是因为两种抽取的分数不可混比。
_extractor: Callable[[str], list[str]] = extract_items


def set_extractor(fn: Callable[[str], list[str]]) -> None:
    """替换候选池抽取器。传给 `None` 之外的任何函数都生效。"""
    global _extractor
    _extractor = fn


def reset_extractor() -> None:
    """恢复默认的规则切词。"""
    global _extractor
    _extractor = extract_items


def _density(sents: list[str], items: list[str]) -> list[tuple[str, int]]:
    out: list[tuple[str, int]] = []
    for sent in sents:
        count = sum(1 for i in items if i in sent)
        if count:
            out.append((sent, count))
    return out


@dataclass(frozen=True)
class MechanicalWorker:
    """字面格子：按视角的字面提示挑项，不做任何语义推断。"""

    name: str = "mechanical"
    max_figure: int = 6

    def read(self, material: str, frame: Frame) -> GestaltReading:
        sents, items = _item_sentences(material)
        # 按 frame.mode 分派，不看 principle 的名字——换一套视角集也能跑，
        # 这正是「视角消融」能成立的前提。
        if frame.mode == "proximity":
            chosen, ground = self._proximity(sents, items)
        elif frame.mode == "similarity":
            chosen, ground = self._similarity(material, items)
        elif frame.mode == "continuity":
            chosen, ground = self._continuity(sents, items)
        elif frame.mode == "closure":
            chosen, ground = self._closure(sents, items)
        elif frame.mode == "chain":
            chosen, ground = self._chain(material, sents, items)
        elif frame.mode == "sentence":
            chosen, ground = self._sentence_rank(sents, items)
        elif frame.mode == "first-mention":
            chosen, ground = self._first_mention(sents, items)
        elif frame.mode == "rarest":
            chosen, ground = self._rarest(material, items)
        elif frame.mode == "longest":
            chosen, ground = self._longest(sents, items)
        elif frame.mode == "quote":
            chosen, ground = self._quoted(material, items)
        elif frame.mode == "order":
            # 次序视角：判「谁必须先发生」，判据是强制先后标记（必须先/才能/
            # 一旦/否则），不是频次。它与 chain 的差别不是换个排序，
            # 而是换了个问题：chain 问「主干是哪条路」，order 问「哪一步换了
            # 顺序就崩」。
            #
            # 这个分支曾经加过又丢了——`git stash push agh/hive_rule.py`
            # 回退动词表实验时把它一起带走了，于是 mode="order" 一路落到
            # 下面的 else（_figure_ground）。表现是 order 与 figure-ground
            # 的分数**完全相同**、独占项恒为 0。
            chosen, ground = order_items(material, items)
        else:
            chosen, ground = self._figure_ground(sents, items)
        gaps = self._gaps(sents, items, exclude=set(chosen))
        denom = max(1, len(chosen) + len(gaps))
        closure = len(chosen) / denom
        return GestaltReading(
            cell=self.name,
            frame=frame.name,
            principle=frame.principle,
            figure=tuple(chosen[: self.max_figure]),
            ground=tuple(ground[: self.max_figure]),
            gaps=tuple(gaps[:4]),
            closure=min(1.0, max(0.0, closure)),
            features=tuple(f"{a}-{b}" for a, b in itertools.pairwise(chosen)),
            summary=f"{frame.principle}视角：按字面密度挑 {len(chosen)} 项",
        )

    def read_plain(self, material: str, *, seed: int = 0) -> GestaltReading:
        """没有视角提示的朴素读法：整体出现频次最高的几项当前景。

        这是最诚实的单体基线——真实模型不做格式塔读法时就是这么读的：
        谁显眼抓谁。拿它对比，才能看出「多视角」本身有没有用，
        而不是拿「一个很弱的视角」当靶子。

        `seed` 让重复采样**真的不同**：同一条材料读 N 次，若每次都返回
        完全一样的答案，那 N 倍成本等于 1 倍，成本对齐就假了。
        真模型上温度采样天然有这个性质；规则格子只能显式加扰动来模拟
        ——按 seed 在「频次排序的等分区间内」抖动，模拟采样噪声。
        """
        sents, items = _item_sentences(material)
        counts = {i: material.count(i) for i in items}
        ranked = sorted(items, key=lambda i: (-counts[i], items.index(i)))

        if seed:
            # 稳定伪随机：在**频次并列的段内**打乱，模拟采样噪声。
            # 必须在并列段内动，不能只转尾部——实测前 7 项频次全相同，
            # 只动尾部的话截断到 6 项时结果恒定，N 次采样等于 1 次。
            buckets: dict[int, list[str]] = {}
            for item in ranked:
                buckets.setdefault(counts[item], []).append(item)
            shuffled: list[str] = []
            for count in sorted(buckets, reverse=True):
                group = buckets[count]
                if len(group) > 1:
                    shift = (seed * 3 + count) % len(group)
                    group = group[shift:] + group[:shift]
                shuffled.extend(group)
            ranked = shuffled

        half = max(1, len(ranked) // 2)
        chosen = ranked[:half]
        ground = ranked[half:]
        gaps = self._gaps(sents, items, exclude=set(chosen))
        denom = max(1, len(chosen) + len(gaps))
        return GestaltReading(
            cell=self.name,
            frame="plain",
            principle="无视角",
            figure=tuple(chosen[: self.max_figure]),
            ground=tuple(ground[: self.max_figure]),
            gaps=tuple(gaps[:4]),
            closure=min(1.0, len(chosen) / denom),
            features=tuple(f"{a}-{b}" for a, b in itertools.pairwise(chosen)),
            summary=f"无视角：按出现频次挑 {len(chosen)} 项（seed={seed}）",
        )

    # -- 五个视角的字面实现 ------------------------------------------------

    def _proximity(self, sents: list[str], items: list[str]) -> tuple[list[str], list[str]]:
        ranked = sorted(_density(sents, items), key=lambda x: -x[1])
        chosen: list[str] = []
        for sent, _ in ranked:
            for item in items:
                if item in sent and item not in chosen:
                    chosen.append(item)
            if len(chosen) >= self.max_figure:
                break
        ground = [i for i in items if i not in chosen][: self.max_figure]
        return chosen, ground

    def _chain(self, material: str, sents: list[str], items: list[str]) -> tuple[list[str], list[str]]:
        """链：主干上的节点当前景。

        这是**唯一一个看方向的**读法。其余视角都只数「谁出现几次、谁挨着谁」，
        没有能力回答「谁先于谁」。而 32 道题的关键项**全部是链上的节点**
        （parse_args → make_context → UsageError → echo），
        所以链视角的正中率直接决定蜂巢能不能覆盖住关键项。

        主干由 `hive_chain.build_chain_graph` 算：从关系词抽有向边、
        跨句顺接建接口、取最长路径。随后把主干与「起点」一起报为前景——
        中文材料的主语常是链条起点，而最长路径有时从这里起步却漏掉它。
        """
        from .hive_chain import build_chain_graph

        graph = build_chain_graph(material, items=items)
        chosen: list[str] = list(graph.trunk)
        for src in graph.sources[:2]:
            if src not in chosen:
                chosen.append(src)
        if not chosen:
            # 没抽出任何边时退到句首项：至少不空手
            for sent in sents[: self.max_figure]:
                for item in items:
                    if item in sent and item not in chosen:
                        chosen.append(item)
                        break
        ground = [i for i in items if i not in chosen]
        return chosen[: self.max_figure], ground[: self.max_figure]

    def _similarity(self, material: str, items: list[str]) -> tuple[list[str], list[str]]:
        """相似：同一家族的项当前景，孤例沉下去。

        v5.0 之前这里只数「字符串出现 >= 2 次」，等价于频次视角，
        与 proximity 高度重合（实测两格输出几乎一样，多视角退化成重复采样）。
        现在按**形态家族**判：共享前缀/后缀、或同属标识符命名族的项归一族，
        一族只留代表（出现最多的那个）。这才是「相似原则」该有的操作。
        """
        counts = {i: material.count(i) for i in items}

        def family(item: str) -> str:
            # 下划线/驼峰命名：取最后一段作族名（build_parser / parse_args → 不同族）
            if "_" in item:
                return item.rsplit("_", 1)[0].lower()
            if "." in item:
                return item.split(".", 1)[0].lower()
            # 中文：取前两个字作族名（请求文件/请求目录 → 请求）
            if len(item) >= 3 and all("\u4e00" <= ch <= "\u9fff" for ch in item):
                return item[:2]
            return item.lower()

        groups: dict[str, list[str]] = {}
        for item in items:
            groups.setdefault(family(item), []).append(item)

        chosen: list[str] = []
        ground: list[str] = []
        # 成族的项里取代表；越是「一族只有一个」的孤例，越该沉到背景
        for key in sorted(groups, key=lambda k: (-len(groups[k]), k)):
            members = sorted(groups[key], key=lambda i: (-counts[i], i))
            if len(members) >= 2:
                chosen.append(members[0])
                ground.extend(members[1:])
            else:
                ground.append(members[0])

        # 保底：整篇没有成族的项时（短材料很常见），退到「出现 >= 2 次的项」。
        # 没有这个退路，相似视角在单例材料上会输出 0 项，等于这一格没看——
        # 而 0 项会被合并当成「这一格什么都没看见」，污染冲突信号。
        if not chosen:
            chosen = [i for i in items if counts[i] >= 2][: self.max_figure]
        if not chosen:
            chosen = items[: self.max_figure]
        return chosen[: self.max_figure], ground[: self.max_figure]

    def _continuity(self, sents: list[str], items: list[str]) -> tuple[list[str], list[str]]:
        """连续：连成一条线的项当前景。

        不只认连接词，还要求**同一句里出现多个项**——单句只提一个项的地方
        是断头，不是链。这样它才会和 proximity（看密度）给出不同答案。
        """
        chosen: list[str] = []
        for sent in sents:
            present = [i for i in items if i in sent]
            linked = any(m in sent for m in _CHAIN_MARKERS)
            # 有连接词、或同句里至少三项 —— 都算「连起来了」
            if linked or len(present) >= 3:
                for item in present:
                    if item not in chosen:
                        chosen.append(item)
        ground = [i for i in items if i not in chosen]
        return chosen[: self.max_figure], ground[: self.max_figure]

    def _closure(self, sents: list[str], items: list[str]) -> tuple[list[str], list[str]]:
        """闭合：缺口附近的项当前景——它们是补齐这块形状所需的东西。

        v5.0 之前只挑「缺口句里出现的项」，但缺口句往往一项都不含
        （「但没有给出上界」），于是这一格经常输出 0 项，等于没看。
        现在补一层：缺口句里没有项时，退到**紧邻缺口句的前一句**去找——
        缺口说的是「前一句描述的那件事没做完」，缺的主语在前一句里。
        """
        chosen: list[str] = []
        for idx, sent in enumerate(sents):
            if not any(m in sent for m in _GAP_MARKERS):
                continue
            nearby = [sent]
            if idx > 0:
                nearby.insert(0, sents[idx - 1])
            for src in nearby:
                for item in items:
                    if item in src and item not in chosen:
                        chosen.append(item)
        ground = [i for i in items if i not in chosen]
        return chosen[: self.max_figure], ground[: self.max_figure]

    def _figure_ground(self, sents: list[str], items: list[str]) -> tuple[list[str], list[str]]:
        density = _density(sents, items)
        weights: dict[str, float] = dict.fromkeys(items, 0.0)
        for sent, count in density:
            for item in items:
                if item in sent:
                    weights[item] += 1.0 / max(count, 1)
        ranked = sorted(items, key=lambda i: -weights[i])
        half = max(1, len(ranked) // 2)
        return ranked[:half], ranked[half:]

    # -- 非格式塔策略：给消融用，证明「换一套完全不同的挑法」会发生什么 ------

    def _sentence_rank(self, sents: list[str], items: list[str]) -> tuple[list[str], list[str]]:
        """按句首位置排：句子越靠前的项越当前景（文档结构视角）。"""
        order: list[str] = []
        for sent in sents:
            for item in items:
                if item in sent and item not in order:
                    order.append(item)
        half = max(1, len(order) // 2)
        return order[:half], order[half:]

    def _first_mention(self, sents: list[str], items: list[str]) -> tuple[list[str], list[str]]:
        """严格按首次出现位置排，取前一半——最朴素的时序遍历。"""
        material_order = sorted(items, key=lambda i: sents[0].find(i) if i in sents[0] else 10**6)
        first: list[str] = []
        for sent in sents:
            for item in material_order:
                if item in sent and item not in first:
                    first.append(item)
        half = max(1, len(first) // 2)
        return first[:half], first[half:]

    def _rarest(self, material: str, items: list[str]) -> tuple[list[str], list[str]]:
        """最冷门的项当前景：出现次数越少越优先（反常视角）。"""
        ranked = sorted(items, key=lambda i: (material.count(i), items.index(i)))
        half = max(1, len(ranked) // 2)
        return ranked[:half], ranked[half:]

    def _longest(self, sents: list[str], items: list[str]) -> tuple[list[str], list[str]]:
        """名字最长的项当前景（标识符长度视角）。"""
        ranked = sorted(items, key=lambda i: (-len(i), items.index(i)))
        half = max(1, len(ranked) // 2)
        return ranked[:half], ranked[half:]

    def _quoted(self, material: str, items: list[str]) -> tuple[list[str], list[str]]:
        """带引号/反引号/括号的项当前景（被刻意标记的视角）。"""
        marked = set(re.findall(r"[`\"「『(（]([A-Za-z_][A-Za-z0-9_.]{2,})", material))
        chosen = [i for i in items if i in marked]
        ground = [i for i in items if i not in chosen]
        return (chosen or items[:1]), ground

    def _gaps(self, sents: list[str], items: list[str], *, exclude: set[str] | None = None) -> list[str]:
        """缺口语义太强，机械版只报「缺口句里出现、但不在主干里」的项，另加整句短语。

        ## 修过两个缺陷

        1. **句子级去重**：同一句可能被多个视角各读一遍，
           原来只对产出项去重，句子没去重，导致同一批词重复出现在结果里
           （实测其中一题 `make_context` 出现 5 次）。
        2. **不报已经在 figure 里的项**：`items` 是全量候选，
           原来把「出现在缺口句里的所有项」都报出来，包括已经被选为图形主体、
           根本没缺的那些。缺口应当只报「缺的」。

        注意这里仍然只做字面判断：真缺口需要判断「机制链缺了哪一环」，
        那是 `hive_gap` 与后续模块的事，不在这一层。
        """
        out: list[str] = []
        seen_sent: set[str] = set()
        skip = exclude or set()
        for sent in sents:
            if not any(m in sent for m in _GAP_MARKERS):
                continue
            stripped = sent.strip()
            if stripped in seen_sent:
                continue
            seen_sent.add(stripped)
            for item in items:
                # 只报「缺口句里出现、且不是图形主体」的项
                if item in sent and item not in out and item not in skip:
                    out.append(item)
            if 4 <= len(stripped) <= 30 and stripped not in out:
                out.append(stripped)
        return out


__all__ = ["MechanicalWorker", "extract_items"]
