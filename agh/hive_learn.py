"""主动学习回路：用缺口驱动外部知识获取，产生新疑问。

## AGH 的目标定位

AGH 不是要「一次读对一段材料」，是要做 **AGI 的思维链路层**：
靠主动学习外部知识，不断产生新疑问，推动下一轮。

现有的 `run_hive_chain` 已经有 reframe 循环——把共缺口写回下一轮视角重看。
但那个循环只读**同一份材料**，是纯自问自答：

    读 -> 找到缺口 -> 换个看法再读同一份材料 -> 缺口还在 -> 停

缺口永远补不上，因为答案不在这段材料里。

## 这个模块补的是那一步

    读 -> 找到缺口 -> **外部检索** -> 新知识并入材料
       -> **产生新疑问** -> 下一轮读新材料的完整版

三个部件：

- `KnowledgeSource`：协议。给定一个缺口（自然语言问句），返回若干条知识。
  故意做成协议而不是具体实现：现在没有 LLM 也没有检索 API，
  但机制可以先建起来、用确定性源验证，接真模型时只换实现。
- `LearningRound`：一轮的学习记录（缺口 -> 查了什么 -> 拿到什么 -> 新疑问）。
- `run_learning_chain`：把「读 -> 缺口 -> 查 -> 新疑问 -> 再读」串成多轮。

## 一个刻意的设计选择：新疑问必须来自新知识

如果「新疑问」只是重复原来的缺口，那循环会空转（查不到就再查一遍，直到轮数耗尽）。
所以 `LearningRound.new_questions` 只收**由检索到的知识引发的**疑问，
查不到东西就如实记「这轮没学到新东西」，然后停。

这是防止自己骗自己的地方：**空转不是学习。**
`stagnant` 为 True 的轮次会累积，一旦连续没有新知识就终止。

## 边界（必须写清楚）

- 现在**没有真实的外部知识源**。`DictSource` 是确定性的本地字典，
  用来验证回路能跑、缺口能被补上、新疑问能生成。
- 真实检索需要 API key 或本地模型，当前环境两者都没有。
- 这个模块证明的是**机制在跑**，不是**系统能学到真东西**。
  后者要等接上真源。
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Protocol

from .hive import GestaltMerge, HiveConfig, HiveWorker, run_hive_chain
from .hive_gap import filter_gaps

# --------------------------------------------------------------------------
# 知识源
# --------------------------------------------------------------------------


class KnowledgeSource(Protocol):
    """外部知识的入口。一个缺口进去，若干条知识出来。

    实现约定：
    - 查不到就返回空元组，**不要编**。
    - 返回的每条知识应当是陈述句，能被并进材料继续读。
    """

    @property
    def name(self) -> str: ...

    def query(self, question: str, *, limit: int = 3) -> tuple[str, ...]: ...


class DictSource:
    """确定性本地知识源。用于验证回路，不是真检索。

    匹配方式：问题里的任意关键词出现在条目里就算命中。
    故意做得简单——它的作用是「证明机制能跑通」，不是「证明能学到真东西」。
    """

    def __init__(self, entries: Sequence[str], *, name: str = "dict") -> None:
        self._entries = tuple(entries)
        self._name = name

    @property
    def name(self) -> str:
        return self._name

    def query(self, question: str, *, limit: int = 3) -> tuple[str, ...]:
        # 从问句里取长度 >= 2 的中文片段作为关键词
        keys = [k for k in re.split(r"[，。？、；：\s]+", question) if len(k) >= 2]
        out: list[str] = []
        for e in self._entries:
            if any(k in e for k in keys) and e not in out:
                out.append(e)
                if len(out) >= limit:
                    break
        return tuple(out)


class NullSource:
    """什么也查不到的源。用于确认「查不到时循环会停」。"""

    @property
    def name(self) -> str:
        return "null"

    def query(self, question: str, *, limit: int = 3) -> tuple[str, ...]:
        return ()


# --------------------------------------------------------------------------
# 学习轮
# --------------------------------------------------------------------------


@dataclass(frozen=True)
class LearningRound:
    """一轮主动学习：读了什么、缺什么、查了什么、学到什么、想问什么。"""

    round_index: int
    gaps: tuple[str, ...]
    """这轮读出来的共缺口，是检索的输入。"""

    fetched: tuple[str, ...]
    """外部知识源返回的知识条目。空表示没查到——**如实记录，不要编。**"""

    new_questions: tuple[str, ...]
    """由新知识引发的疑问。

    只有 genuinely new 的知识才产生疑问；查不到就没有新疑问。
    这是「空转不是学习」的判据。
    """

    query: str = ""
    """这轮实际拿去检索的查询词。

    记录它是为了让「疑问驱动下一轮」可追溯——否则无法说明
    第二轮的查询是从哪来的。
    """

    followup: str = ""
    """这轮的**疑问**转成的下一轮查询词。

    空表示这轮没产生值得追问的疑问，下一轮退回用缺口检索。
    """

    @property
    def stagnant(self) -> bool:
        """这一轮有没有真的学到东西。"""
        return not self.fetched


@dataclass
class LearningReport:
    """整条学习链的结果。"""

    rounds: list[LearningRound] = field(default_factory=list)
    material: str = ""
    """最终材料（原始 + 累积的外部知识）。"""

    final: GestaltMerge | None = None
    closed_reason: str = ""

    @property
    def learned(self) -> tuple[str, ...]:
        """所有真正学到的知识条目，去重保序。"""
        out: list[str] = []
        for r in self.rounds:
            for k in r.fetched:
                if k not in out:
                    out.append(k)
        return tuple(out)

    @property
    def questions(self) -> tuple[str, ...]:
        """所有产生过的疑问，去重保序。"""
        out: list[str] = []
        for r in self.rounds:
            for q in r.new_questions:
                if q not in out:
                    out.append(q)
        return tuple(out)

    @property
    def gap_trace(self) -> list[int]:
        return [len(r.gaps) for r in self.rounds]


def _followup_from(questions: Sequence[str]) -> str:
    """把疑问转成下一轮的检索词。

    ## 为什么需要这一步

    在它之前，回路是这样的：

        读到缺口 -> 查 -> 产生疑问 -> （疑问只被记下来，没有下一次）

    疑问只是账本上的一行，不影响下一轮查什么。那不叫迭代，叫记录。
    有了这一步，下一轮的查询由**上一轮的好奇心**决定：

        读 -> 缺口 -> 查 -> 疑问 -> 拿疑问去查 -> 新知识 -> 再疑问 ...

    这是「自我迭代」在机制上的最小实现。

    ## 怎么转

    疑问句本身不适合直接当查询词（长、含疑问语气）。
    这里取疑问里的**引号内概念**——那正是「材料里没提的那一环」：

        「代际」材料里没提，而知识说「旧段回收采用 epoch 代际机制」...
        -> 检索词 = 代际

    取不到概念就返回空，下一轮退回用缺口检索。
    **不猜、不硬造**——宁可退回缺口，也不要拿一句问话去撞检索引擎。
    """
    import re

    for q in questions:
        # 概念位是句首「」里的内容
        m = re.match(r"^「([^」]+)」", q.strip())
        if m:
            term = m.group(1).strip()
            if term:
                return term
        # 备用：从「和「X」的理解」里取
        m2 = re.search(r"关于「([^」]+)」", q)
        if m2:
            term = m2.group(1).strip()
            if term:
                return term
    return ""


def _questions_from(knowledge: Sequence[str], gaps: Sequence[str], material: str = "") -> tuple[str, ...]:
    """从新学到的东西里生成疑问。

    ## 走过两条路，第一条基本不触发

    **第一条（保守规则）**：知识含「取决于/需要确认/尚未」这类标记词才算开放点。
    问题是真实检索到的知识**绝大多数是陈述句**，一条标记都没有——
    端到端实测：学到 1 条知识，疑问 **0** 条。

    **第二条（词边界）**：知识里提到、材料里没有的**名词性概念**，
    就是「材料缺的一环」的字面证据。用 `hive_ask`（jieba 分词 + 词性过滤）。

    现在优先走第二条，第一条作为兜底（jieba 没装时用）。
    """
    if material:
        from .hive_ask import available as _ask_available
        from .hive_ask import questions_from_gap

        if _ask_available():
            out = questions_from_gap(material, knowledge, gaps)
            if out:
                return out

    markers = ("取决于", "需要确认", "尚未", "不确定", "视情况", "待定")
    fallback: list[str] = []
    for k in knowledge:
        if k in gaps:
            continue
        opened = "？" in k or "?" in k or any(m in k for m in markers)
        if opened and k not in fallback:
            fallback.append(k)
    return tuple(fallback)


def run_learning_chain(
    material: str,
    workers: Sequence[HiveWorker],
    source: KnowledgeSource,
    *,
    cfg: HiveConfig | None = None,
    max_learn_rounds: int = 3,
    max_stagnant: int = 1,
) -> LearningReport:
    """读 -> 缺口 -> 检索 -> 新疑问 -> 带上新知识再读。

    `max_stagnant` 是防空转的闸：连续这么多轮查不到新知识就停。
    默认 1——查一次没有就停，不反复撞同一堵墙。
    """
    cfg = cfg or HiveConfig()
    report = LearningReport(material=material)
    stagnant_run = 0

    current = material
    # 上一轮疑问转成的查询词。空表示没疑问，退回用缺口检索。
    pending_followup = ""

    for i in range(max_learn_rounds):
        chain = run_hive_chain(current, workers, cfg=cfg)
        final = chain.final
        # 缺口必须过滤再拿去检索。
        #
        # 不过滤的话，检索的是背景噪声：`两版`、`今天`、`目录结构到今天还没定下来`。
        # 拿这些东西去查，查到的是背景事务，不是「机制链上缺的一环」。
        # 详见 `docs/gap-detection-is-wrong.md`。
        raw_gaps = tuple(final.open_gaps)
        gaps = filter_gaps(raw_gaps, current) if raw_gaps else ()

        # 查询词的选择顺序：
        #   1. 上一轮的问疑问（这正是「自我迭代」——上一轮的好奇心决定这一轮查什么）
        #   2. 没有疑问时退回缺口
        # 一次只问一个，避免知识洪水冲淡原有结构。
        query = pending_followup or (gaps[0] if gaps else "")

        fetched: tuple[str, ...] = ()
        if query:
            fetched = source.query(query, limit=3)

        new_q = _questions_from(fetched, gaps, current)
        # 把疑问转成下一轮的检索词。空疑问 -> 空 followup -> 下一轮退回缺口。
        followup = _followup_from(new_q)
        rnd = LearningRound(
            round_index=i,
            gaps=gaps,
            fetched=fetched,
            new_questions=new_q,
            query=query,
            followup=followup,
        )
        report.rounds.append(rnd)
        report.final = final

        if rnd.stagnant:
            stagnant_run += 1
            if stagnant_run >= max_stagnant:
                report.closed_reason = "stagnant: 没有查到新知识"
                break
            # 查不到时清掉 followup，下一轮换回缺口，不要反复撞同一个词
            pending_followup = ""
            continue
        stagnant_run = 0

        # 新知识并入材料，下一轮在**扩充后的材料**上重读
        fresh = [k for k in fetched if k not in current]
        if not fresh:
            report.closed_reason = "no-new-knowledge: 查到的都是已有的"
            break
        current = current + "".join(fresh)
        report.material = current

        pending_followup = followup
    else:
        report.closed_reason = "max-rounds"

    if not report.closed_reason:
        report.closed_reason = "max-rounds"
    return report
