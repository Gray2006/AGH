"""用词边界产生疑问：jieba 分词 + 词性过滤。

## 为什么这个模块存在

上一步（v5.10.0）证明了：`_questions_from` 靠「知识含不含取决于/尚未」这类
标记词生成疑问，而真实知识绝大多数是陈述句，**疑问产率是 0**。

改用字符 n-gram 找「知识有、材料没有的术语」也失败：产出
`环形缓冲区写`、`形缓冲区写满` 这样的错位窗口，不是词。

**根因是缺词边界。** 这个模块用 jieba + 词性过滤解决它。

## 关键对比（同一份知识）

    字符滑窗：环形缓冲区写 / 形缓冲区写满 / 缓冲区写满后 / 刷盘协程池按
    jieba  ：缓冲区 / 协程池 / 死信 / 代际 / 补偿 / 队列

后者是词，前者是噪声。

## 边界

jieba 是可选依赖。没装时 `available()` 返回 False，
`questions_from_gap` 走保守规则，不崩——但产率会掉回接近 0。
"""

from __future__ import annotations

import pytest

from agh.hive_ask import (
    NOUN_TAGS,
    STOP_TERMS,
    available,
    new_concepts,
    questions_from_gap,
    terms,
)

needs_jieba = pytest.mark.skipif(not available(), reason="需要 jieba")

MATERIAL = (
    "目录结构改了两版，评审又吵一次。目录结构到今天还没定下来。"
    "写入链路上依次是环形缓冲区、刷盘协程池、旧段回收器，三者串行推进。"
    "缓存写满才轮转，不阻塞前台。合并之前必须先过校验拦截点。"
)
KB = [
    "环形缓冲区写满后，刷盘协程池按段轮转，旧段回收器等待所有读者释放引用",
    "旧段回收采用 epoch 代际机制，回收器只释放代际最小的段",
    "校验拦截点在合并前执行，失败记录进入死信队列，由后台补偿任务重放",
]


@needs_jieba
def test_terms_are_real_words_not_sliding_windows() -> None:
    """**核心回归测试**：抽出的必须是词，不是错位窗口。

    旧实现产出 `环形缓冲区写`、`形缓冲区写满`——同一句话的相邻滑窗。
    jieba 必须给出 `缓冲区`、`协程池` 这样真正的词。
    """
    got = terms(KB[0])
    assert "缓冲区" in got, f"没抽到「缓冲区」：{got}"
    assert "协程池" in got, f"没抽到「协程池」：{got}"
    # 错位窗口不该作为「词」出现
    for bad in ("环形缓冲区写", "形缓冲区写满", "缓冲区写满后"):
        assert bad not in got, f"错位窗口 {bad} 被当成词：{got}"


@needs_jieba
def test_terms_are_nouns_only() -> None:
    """只收名词性词性，动词短语不该进来。"""
    import jieba.posseg as pseg

    got = set(terms(KB[0]))
    for w in got:
        flags = [f for x, f in pseg.cut(w) if x == w]
        if flags:
            f = flags[0]
            assert f in NOUN_TAGS or f.startswith("n"), f"「{w}」词性 {f} 不是名词"


@needs_jieba
def test_stop_terms_filtered() -> None:
    """通用词不该被当成「材料缺的关键概念」。"""
    got = terms("三者东西代价关键时间问题情况")
    assert not (set(got) & STOP_TERMS), f"停用词混进术语：{got}"


@needs_jieba
def test_new_concepts_finds_what_material_lacks() -> None:
    """知识用、材料没用的概念才是「缺的一环」。"""
    got = new_concepts(MATERIAL, KB, limit=8)
    assert got, "没找到任何材料缺的概念"
    assert "代际" in got or "死信" in got or "读者" in got, f"概念不对：{got}"
    # 材料里已有的不该被当成新概念
    for t in got:
        assert t not in MATERIAL, f"「{t}」材料里明明有，被误判为新概念"


@needs_jieba
def test_questions_are_readable_and_anchored() -> None:
    """**产物质量测试**：生成的疑问必须锚定知识原句、人能读懂。"""
    qs = questions_from_gap(MATERIAL, KB, (), limit=4)
    assert qs, "没有生成疑问——这正是上一版的缺陷"
    for q in qs:
        assert "材料里没提" in q, f"疑问没说明「材料里没提」：{q}"
        assert len(q) > 15, f"疑问太短，没有信息量：{q}"


@needs_jieba
def test_questions_mention_real_concepts() -> None:
    """疑问的**概念位**必须是真词，不是碎片。

    注意：引用知识原句的部分（「而知识说「…」」）保留原文，
    里面出现 `环形缓冲区写` 是正常的——那是知识原文，
    不是把滑窗当好概念。所以只检查概念位。
    """
    qs = questions_from_gap(MATERIAL, KB, (), limit=4)
    assert qs
    for q in qs:
        # 概念位在「」里，位于「材料里没提」之前
        head = q.split("材料里没提")[0]
        concept = head.strip("「」")
        assert concept, f"取不到概念位：{q}"
        assert len(concept) <= 12, f"概念位过长，像碎片：{concept}"
        for bad in ("环形缓冲区写", "形缓冲区写满", "缓冲区写满后"):
            assert concept != bad, f"概念位是错位窗口 {bad}：{q}"


def test_questions_fallback_without_jieba(monkeypatch: pytest.MonkeyPatch) -> None:
    """jieba 不可用时不能崩，退回保守规则。"""
    import agh.hive_ask as mod

    monkeypatch.setattr(mod, "_HAS_JIEBA", False)
    assert not mod.available()
    assert mod.terms("环形缓冲区") == [], "没装 jieba 时应返回空，不该退回字符滑窗"
    # 不崩即可；产率会掉回接近 0，这是已知限制
    got = mod.questions_from_gap(MATERIAL, KB, ())
    assert isinstance(got, tuple)


@needs_jieba
def test_gap_related_question_generated() -> None:
    """知识补上了缺口时，应当生成「和原理解是否一致」的疑问。"""
    qs = questions_from_gap(MATERIAL, KB, ("旧段回收",), limit=4)
    assert any("理解一致吗" in q for q in qs), f"没有针对缺口的疑问：{qs}"
