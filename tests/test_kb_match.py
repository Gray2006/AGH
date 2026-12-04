"""检索匹配：字面 vs 词重叠。

## 核心事实（负面结果，钉住）

换成 jieba 词重叠**没有提高召回**：

    查询        字面  词重叠
    代际         1  ->  2
    死信         1  ->  2
    补偿         1  ->  2
    缓存写满     0  ->  0    <- 救不回来
    写满         0  ->  0    <- 救不回来
    轮转         0  ->  0    <- 知识库里就没这内容
    重放         0  ->  0    <- 知识库说「重试」

命中数：字面 6/10，词重叠 6/10，**完全一样**。

原因：`写满` 和 `已满` 是两个不同的词，零重叠；
`缓存` 和 `缓冲区` 也是。**这是同义问题，不是分词问题。**

详见 `docs/retrieval-match-not-fixed.md`。
"""

from __future__ import annotations

import pytest

from agh.hive_kb import (
    FileSource,
    _keywords,
    _match_score,
    _overlap_score,
    load_entries,
)

KB_LINES = (
    '{"q": "x", "a": "环形缓冲区是固定大小的队列结构，写入指针追上读取指针时表示缓冲区已满，'
    '此时新写入会覆盖最旧的数据", "src": "t"}\n'
    '{"q": "x", "a": "补偿机制指消息队列中某条消息处理失败时通过重试等手段重新处理，直到成功为止", "src": "t"}\n'
)


@pytest.fixture()
def kb_file(tmp_path):
    p = tmp_path / "kb.jsonl"
    p.write_text(KB_LINES, encoding="utf-8")
    return p


def test_overlap_scores_shared_words_higher(kb_file) -> None:
    """共享词的查询要拿到正分。"""
    entries = load_entries(kb_file)
    text = entries[0].answer
    assert _overlap_score(text, "缓冲区") > 0
    assert _overlap_score(text, "指针") > 0


def test_overlap_returns_zero_for_unrelated(kb_file) -> None:
    """完全无关的查询必须返回 0，不许编。"""
    entries = load_entries(kb_file)
    assert _overlap_score(entries[0].answer, "量子色动力学") == 0


def test_single_char_overlap_does_not_count(kb_file) -> None:
    """单个字的重叠不算命中，太容易误中。"""
    entries = load_entries(kb_file)
    # 「的」是单字，不该让任何查询命中
    assert _overlap_score(entries[0].answer, "的") == 0


def test_synonym_still_fails() -> None:
    """**核心负面测试**：同义表述仍然匹配不上。

    `写满` 与知识里的 `已满` 是两个不同的词。
    如果哪天这条测试失败（即能匹配上了），说明引入了语义匹配，
    应当更新 docs/retrieval-match-not-fixed.md 并放宽这条。
    """
    buf = "环形缓冲区是固定大小的队列结构，写入指针追上读取指针时表示缓冲区已满"
    assert _overlap_score(buf, "缓存写满") == 0, "同义匹配突然生效了？请更新文档"
    assert _overlap_score(buf, "写满") == 0, "「写满」与「已满」不该匹配"


def test_overlap_does_not_improve_recall(kb_file) -> None:
    """字面与词重叠的命中集合必须相同——这就是「没改进」的证据。

    哪些查询命中、哪些不命中，两个判据应当给出一致的结果。
    """
    entries = load_entries(kb_file)
    queries = ["缓冲区", "指针", "重试", "补偿", "缓存写满", "写满", "轮转"]
    for q in queries:
        keys = _keywords(q)
        lit = max((_match_score(e.answer, keys) for e in entries), default=0)
        ov = max((_overlap_score(e.answer, q) for e in entries), default=0)
        assert bool(lit) == bool(ov), (
            f"{q}: 字面命中={lit} 词重叠命中={ov}，"
            "两者判据不一致——若词重叠真的提高了召回，请更新文档"
        )


def test_file_source_query_works_for_exact_terms(kb_file) -> None:
    """精确术语检索仍然有效（这是基础能力，不能因改动退化）。"""
    src = FileSource(kb_file)
    assert src.query("缓冲区")
    assert src.query("重试")


def test_file_source_returns_empty_for_synonym(tmp_path) -> None:
    """同义查询落空——如实钉住知识入口的已知限制。"""
    p = tmp_path / "kb.jsonl"
    p.write_text(KB_LINES, encoding="utf-8")
    assert FileSource(p).query("缓存写满") == ()
