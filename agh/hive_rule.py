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
from dataclasses import dataclass

from .hive import Frame, GestaltReading

_IDENT = re.compile(r"[A-Za-z_][A-Za-z0-9_.]{2,}")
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
_GAP_MARKERS = ("缺", "没", "未", "不会", "无法", "跳过", "省略", "下个版本", "待", "空位")


def _sentences(material: str) -> list[str]:
    parts = re.split(r"[。\n；;]", material)
    return [p.strip() for p in parts if p.strip()]


def extract_items(material: str) -> list[str]:
    """把材料里的项抽出来：标识符 + 中文词组，去噪、保序。"""
    seen: list[str] = []
    for match in _IDENT.finditer(material):
        token = match.group(0)
        if token not in seen:
            seen.append(token)
    for match in _CJK.finditer(material):
        token = match.group(0)
        if len(token) < 2 or token in _NOISE or token in seen:
            continue
        # 长中文串会把整句吃进来，按动词切一刀
        for piece in re.split(r"(?:按|把|交给|写入|调用|生成|得到|用|从|到|进|成)", token):
            piece = piece.strip()
            if 2 <= len(piece) <= 8 and piece not in _NOISE and piece not in seen:
                seen.append(piece)
    return seen


def _item_sentences(material: str) -> tuple[list[str], list[str]]:
    sents = _sentences(material)
    items = extract_items(material)
    kept = [i for i in items if any(i in s for s in sents)]
    return sents, kept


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
        else:
            chosen, ground = self._figure_ground(sents, items)
        gaps = self._gaps(sents, items)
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

    def read_plain(self, material: str) -> GestaltReading:
        """没有视角提示的朴素读法：整体出现频次最高的几项当前景。

        这是最诚实的单体基线——真实模型不做格式塔读法时就是这么读的：
        谁显眼抓谁。拿它对比，才能看出「多视角」本身有没有用，
        而不是拿「一个很弱的视角」当靶子。
        """
        sents, items = _item_sentences(material)
        counts = {i: material.count(i) for i in items}
        ranked = sorted(items, key=lambda i: (-counts[i], items.index(i)))
        half = max(1, len(ranked) // 2)
        chosen = ranked[:half]
        ground = ranked[half:]
        gaps = self._gaps(sents, items)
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
            summary=f"无视角：按出现频次挑 {len(chosen)} 项",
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

    def _similarity(self, material: str, items: list[str]) -> tuple[list[str], list[str]]:
        counts = {i: material.count(i) for i in items}
        repeated = [i for i in items if counts[i] >= 2]
        singles = [i for i in items if counts[i] < 2]
        chosen = repeated or items[: self.max_figure]
        return chosen, singles

    def _continuity(self, sents: list[str], items: list[str]) -> tuple[list[str], list[str]]:
        chain_sents = [s for s in sents if any(m in s for m in _CHAIN_MARKERS)]
        chosen: list[str] = []
        for sent in chain_sents:
            for item in items:
                if item in sent and item not in chosen:
                    chosen.append(item)
        ground = [i for i in items if i not in chosen]
        return chosen, ground

    def _closure(self, sents: list[str], items: list[str]) -> tuple[list[str], list[str]]:
        gap_sents = [s for s in sents if any(m in s for m in _GAP_MARKERS)]
        chosen: list[str] = []
        for sent in gap_sents:
            for item in items:
                if item in sent and item not in chosen:
                    chosen.append(item)
        ground = [i for i in items if i not in chosen]
        return chosen, ground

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

    def _gaps(self, sents: list[str], items: list[str]) -> list[str]:
        """缺口语义太强，机械版只报「缺口句里出现、但不在主干里」的项，另加整句短语。"""
        out: list[str] = []
        for sent in sents:
            if not any(m in sent for m in _GAP_MARKERS):
                continue
            for item in items:
                if item in sent and item not in out:
                    out.append(item)
            stripped = sent.strip()
            if 4 <= len(stripped) <= 30 and stripped not in out:
                out.append(stripped)
        return out


__all__ = ["MechanicalWorker", "extract_items"]
