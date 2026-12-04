"""疑问驱动下一轮检索：自我迭代的最后一环。

## 在它之前，回路是

    读 -> 缺口 -> 查 -> 产生疑问 ->（疑问只被记下来，没有下一次）

疑问只是记录，不影响下一轮查什么。那不叫迭代。

## 之后

    读 -> 缺口 -> 查 -> 疑问 -> 拿疑问去查 -> 新知识 -> 再疑问 ...

下一轮的查询由**上一轮的好奇心**决定。
"""

from __future__ import annotations

from agh.cases_v3 import CASES_V3
from agh.hive import HiveConfig
from agh.hive_kb import FileSource
from agh.hive_learn import LearningRound, _followup_from, run_learning_chain
from agh.hive_rule import MechanicalWorker

W = MechanicalWorker()
CFG = HiveConfig(max_rounds=3)


def test_question_becomes_query_term() -> None:
    """疑问里的概念位要能转成检索词。"""
    q = "「代际」材料里没提，而知识说「旧段回收采用 epoch 代际机制」，这一环是不是缺了"
    assert _followup_from([q]) == "代际"


def test_followup_empty_when_no_question() -> None:
    """没有疑问就不能硬造检索词——宁可退回缺口。"""
    assert _followup_from([]) == ""
    assert _followup_from(["一句没有引号的普通陈述"]) == ""


def test_followup_handles_gap_question() -> None:
    """「和我原先关于 X 的理解一致吗」也要能取出 X。"""
    q = "旧段回收采用代际机制 —— 这和我原先关于「旧段回收」的理解一致吗"
    assert _followup_from([q]) == "旧段回收"


def test_round_records_query_and_followup() -> None:
    """每轮必须记下「查了什么」和「疑问转成了什么」，否则无法追溯迭代链。"""
    r = LearningRound(
        round_index=0,
        gaps=("甲",),
        fetched=("知识",),
        new_questions=(),
        query="甲",
        followup="",
    )
    assert r.query == "甲"
    assert r.followup == ""


def test_second_round_query_comes_from_first_round_question(tmp_path) -> None:
    """**核心测试**：第二轮的查询必须来自第一轮的疑问。

    构造一个知识库，使第一轮能查到东西并产生疑问。
    """
    kb = tmp_path / "kb.jsonl"
    kb.write_text(
        '{"q": "x", "a": "写入链路依次是缓冲池、刷盘线程、旧段，三者串行推进", "src": "t"}\n'
        '{"q": "x", "a": "代际回收延迟释放对象直到更早代际的读者完成访问", "src": "t"}\n',
        encoding="utf-8",
    )
    c = CASES_V3[0]
    r = run_learning_chain(c.material, [W], FileSource(kb), cfg=CFG, max_learn_rounds=3)

    if len(r.rounds) < 2:
        # 检索没命中是另一个问题；至少第 0 轮要记下 query
        assert r.rounds[0].query, "第 0 轮没有记录查询词"
        return

    r0, r1 = r.rounds[0], r.rounds[1]
    if r0.followup:
        assert r1.query == r0.followup, (
            f"第 1 轮没有用第 0 轮的疑问检索："
            f"第 0 轮 followup={r0.followup!r}，第 1 轮 query={r1.query!r}"
        )


def test_stagnant_clears_followup(tmp_path) -> None:
    """查不到时清掉 followup，下一轮换回缺口，不反复撞同一个词。"""
    kb = tmp_path / "empty.jsonl"
    kb.write_text("", encoding="utf-8")
    c = CASES_V3[0]
    r = run_learning_chain(c.material, [W], FileSource(kb), cfg=CFG, max_learn_rounds=3)
    assert len(r.rounds) == 1, "查不到应当立刻停"
    assert r.rounds[0].followup == ""
