"""新疑问的来源：用词边界找「材料里没有的关键概念」。

## 之前三次失败

判断「什么是术语」需要词边界。字符 n-gram 不是词，这条路上失败过三次：

1. `hive_discover.slots`：散文上 12 题 10 题返回 0 槽位
2. `hive_mech` 机制零件：`少决定` 和 `令牌桶结构` 一视同仁，
   v3 上孤立零件 363 个只有 6% 跟关键项有关
3. 上一版术语提取：3~6 字滑窗产出 `环形缓冲区写`、`形缓冲区写满`，
   同一句话的错位窗口

## 现在有词边界了

`jieba` + `jieba.posseg` 词性标注。实测同一份知识：

    字符滑窗：环形缓冲区写 / 形缓冲区写满 / 缓冲区写满后 / 刷盘协程池按
    jieba  ：缓冲区 / 协程池 / 死信 / 代际 / 补偿 / 队列

**后者是词，前者是噪声。**

## 疑问怎么生成

不是问「知识含不含开放标记词」——真实知识绝大多数是陈述句，一条标记都没有
（实测：学到 1 条知识，疑问 0 条）。

改成问：**知识里提到了材料没有的概念，这一环是不是缺了？**

    知识：旧段回收采用 epoch 代际机制，回收器只释放代际最小的段
    材料：没提「代际」
    -> 「代际」材料里没提，而知识说「旧段回收采用 epoch 代际机制」，
       这一环是不是缺了

疑问锚定在知识原句上，所以人读得懂、也知道该去查什么。

## 边界

- 词性过滤不完美：材料里仍会出 `三者`、`东西`、`代价` 这类通用词。
  已用停用词表挡掉一部分，挡不干净。
- 只找「材料缺的概念」，不判断「缺了是不是真问题」。
  一个概念没提，可能是因为不重要。
- 产出的疑问仍需人判断价值。本模块给的是**值得查的方向**，不是答案。
- `jieba` 是可选依赖：没装时 `available()` 返回 False，
  上层应退回 `hive_learn._questions_from` 的保守规则，不要崩。
"""

from __future__ import annotations

import re
from collections.abc import Sequence

try:  # jieba 是可选依赖，没装也要能 import 本模块
    import jieba.posseg as _pseg

    _HAS_JIEBA = True
except ImportError:  # pragma: no cover - 取决于环境
    _pseg = None  # type: ignore[assignment]
    _HAS_JIEBA = False

NOUN_TAGS = ("n", "nz", "vn", "nr", "ns", "nt", "eng")
"""名词性词性标记。术语应当落在这些里。"""

STOP_TERMS = frozenset(
    {
        "三者",
        "东西",
        "代价",
        "关键",
        "时间",
        "问题",
        "情况",
        "地方",
        "事情",
        "方式",
        "方法",
        "结果",
        "原因",
        "部分",
        "过程",
        "内容",
        "状态",
        "系统",
        "数据",
        "功能",
        "参数",
    }
)
"""通用词。它们不是「材料缺的关键概念」。"""

_SENT_SPLIT = re.compile(r"[。；;！!？?\n]")

_EN_COMPOUND = re.compile(r"[A-Za-z][A-Za-z0-9]*(?:[-_][A-Za-z0-9]+)+")
"""连字符/下划线连接的英文复合词，如 `epoch-based`。jieba 会把它拆开。"""


def available() -> bool:
    """jieba 装没装。上层据此决定走分词路径还是保守规则。"""
    return _HAS_JIEBA


def terms(text: str, *, min_len: int = 2) -> list[str]:
    """抽名词性术语，按出现顺序去重。

    没装 jieba 时返回空——**不要退回字符滑窗**，那条路已证明是错的。

    ## 修过：英文复合词被拆成单词

    jieba 把 `epoch-based reclamation` 切成 `epoch` / `based` / `reclamation`，
    于是同一个术语被当成三个「材料缺的概念」，疑问里连续出现三次。
    这里先把连字符连接的英文串合并成一个术语。
    """
    if not _HAS_JIEBA or not text:
        return []
    out: list[str] = []
    for whole in _EN_COMPOUND.findall(text):
        if whole not in out:
            out.append(whole)
    compounds = [t for t in out if _EN_COMPOUND.fullmatch(t)]
    for word, flag in _pseg.cut(text):
        w = word.strip()
        if len(w) < min_len or w in STOP_TERMS:
            continue
        if not (flag in NOUN_TAGS or flag.startswith("n")):
            continue
        # 已被合并进英文复合词的单个单词，不要再单独出现
        if any(w != t and w in t for t in compounds):
            continue
        if w not in out:
            out.append(w)
    return out
    for word, flag in _pseg.cut(text):
        w = word.strip()
        if len(w) < min_len or w in STOP_TERMS:
            continue
        if not (flag in NOUN_TAGS or flag.startswith("n")):
            continue
        if w not in out:
            out.append(w)
    return out


def new_concepts(material: str, knowledge: Sequence[str], *, limit: int = 8) -> list[str]:
    """知识里提到、材料里没有的概念。

    这是「材料缺了一环」的字面证据：知识用了一个词，材料整篇没用过。
    """
    known = set(terms(material))
    out: list[str] = []
    for k in knowledge:
        for t in terms(k):
            if t not in known and t not in out:
                out.append(t)
                if len(out) >= limit:
                    return out
    return out


def _sentence_with(text: str, term: str) -> str:
    """找出知识里含该概念的那句，用来给疑问做锚点。"""
    for s in _SENT_SPLIT.split(text):
        if term in s and len(s.strip()) > 6:
            return s.strip()
    return ""


def questions_from_gap(
    material: str,
    knowledge: Sequence[str],
    gaps: Sequence[str] = (),
    *,
    limit: int = 4,
) -> tuple[str, ...]:
    """新知识 -> 值得追问的方向。

    优先级：
    1. 知识补上了某个缺口 -> 问答案和原理解是否一致
    2. 知识里有材料没有的概念 -> 问这一环是不是缺了（锚定知识原句）
    """
    out: list[str] = []

    for g in gaps:
        if not g:
            continue
        for k in knowledge:
            if g in k:
                out.append(f"{k[:26]} —— 这和我原先关于「{g}」的理解一致吗")
                break

    for t in new_concepts(material, knowledge, limit=limit):
        anchor = ""
        for k in knowledge:
            if t in k:
                anchor = _sentence_with(k, t)
                if anchor:
                    break
        if anchor:
            out.append(f"「{t}」材料里没提，而知识说「{anchor[:24]}」，这一环是不是缺了")
        else:
            out.append(f"「{t}」材料里没提，它是不是关键的一环")
        if len(out) >= limit:
            break

    return tuple(out[:limit])


__all__ = [
    "NOUN_TAGS",
    "STOP_TERMS",
    "available",
    "new_concepts",
    "questions_from_gap",
    "terms",
]
