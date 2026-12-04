"""同义词表：让检索跨过「缓存/缓冲区」这类换名。

## 为什么这么做

上一轮证伪了「换词重叠就能解决同义」：

    字面 in  6/10
    词重叠   6/10   <- 一个没多

    缺口「写满」vs 知识「已满」  -> 两个不同的词，零重叠
    缺口「缓存」vs「缓冲区」    -> 也是不同词

同义需要语义表示。词向量要下载模型、LLM 重排要 API key，当前都没有。
所以先做最笨但立刻可用、完全可审计的一条：手写同义词表。

## 实测效果

    召回：字面 6/10 -> 同义 9/10

    缓存写满  0 -> 1   （展开到「缓冲区已满」）
    写满     0 -> 1
    重放     0 -> 3   （展开到「重试」）
    轮转     0 -> 0   （知识库里就没有对应内容，不是匹配问题）

精度：5 个无关查询（量子色动力学、苹果派的烘焙温度、股票回购计划、
天气预报、李白诗集）全部返回 0，**没有误命中**。
"""

from __future__ import annotations

import json

import pytest

from agh.hive_kb import FileSource
from agh.hive_synonym import DEFAULT_SYNONYMS, SynonymMap

KB = (
    '{"q": "x", "a": "环形缓冲区是固定大小的队列结构，写入指针追上读取指针时表示缓冲区已满", "src": "t"}\n'
    '{"q": "x", "a": "补偿机制指消息处理失败时通过重试等手段重新处理直到成功", "src": "t"}\n'
)


def test_expand_keeps_original_first() -> None:
    """原词必须排第一，展开项跟在后面。"""
    got = SynonymMap().expand("写满")
    assert got[0] == "写满"
    assert "已满" in got


def test_expand_unknown_returns_self_only() -> None:
    """不在表里的词原样返回——**不猜**。"""
    assert SynonymMap().expand("量子色动力学") == ("量子色动力学",)


def test_expand_is_one_directional() -> None:
    """单向：口语/简称 -> 标准术语，反向不扩。

    反向扩会让标准术语去匹配口语，污染结果。
    """
    m = SynonymMap()
    assert "缓存" in m.expand("缓存")[0]
    assert len(m.expand("缓冲区")) == 1, "标准术语不该反向扩回口语"


def test_expand_no_infinite_loop() -> None:
    """A->B、B->A 的表不能死循环。"""
    m = SynonymMap({"a": ("b",), "b": ("a",)})
    assert m.expand("a") == ("a", "b")
    assert m.expand("a", one_hop=False) == ("a", "b")


def test_expand_all_dedupes() -> None:
    """批量展开要保序去重。"""
    got = SynonymMap().expand_all(["写满", "写满"])
    assert len(got) == len(set(got))


def test_load_from_json_file(tmp_path) -> None:
    """同义词表可以从 JSON 加载，便于人工维护而不改代码。"""
    p = tmp_path / "syn.json"
    p.write_text(json.dumps({"甲": ["乙", "丙"]}, ensure_ascii=False), encoding="utf-8")
    m = SynonymMap(path=p)
    assert m.expand("甲") == ("甲", "乙", "丙")


def test_load_rejects_non_object(tmp_path) -> None:
    """格式不对要报错，不能静默吞掉。"""
    p = tmp_path / "bad.json"
    p.write_text("[]", encoding="utf-8")
    with pytest.raises(ValueError):
        SynonymMap(path=p)


def test_synonyms_improve_recall(tmp_path) -> None:
    """**核心测试**：同义扩展把「写满」救回来。"""
    p = tmp_path / "kb.jsonl"
    p.write_text(KB, encoding="utf-8")

    plain = FileSource(p)
    syn = FileSource(p, synonyms=SynonymMap())

    assert plain.query("写满") == (), "前提变了：字面竟然能匹配「写满」"
    got = syn.query("写满")
    assert got, "同义扩展没能救回「写满」"
    assert "缓冲区" in got[0]


def test_synonyms_do_not_break_precision(tmp_path) -> None:
    """**精度测试**：放宽查询不能引入误命中。"""
    p = tmp_path / "kb.jsonl"
    p.write_text(KB, encoding="utf-8")
    syn = FileSource(p, synonyms=SynonymMap())
    for q in ("量子色动力学", "苹果派的烘焙温度", "股票回购计划"):
        assert syn.query(q) == (), f"无关查询「{q}」被误命中"


def test_synonyms_off_by_default(tmp_path) -> None:
    """默认不启用同义扩展——保持纯字面行为，不让人误以为查不到就是没有。"""
    p = tmp_path / "kb.jsonl"
    p.write_text(KB, encoding="utf-8")
    assert FileSource(p).query("写满") == ()


def test_default_table_covers_known_failures() -> None:
    """默认表必须覆盖本项目中实际遇到的同义案例。"""
    m = SynonymMap()
    assert "缓冲区已满" in m.expand("缓存写满")
    assert "重试" in m.expand("重放")
    assert m.size == len(DEFAULT_SYNONYMS)


def test_to_dict_roundtrip() -> None:
    """导出结构能直接写盘再读回。"""
    m = SynonymMap()
    d = m.to_dict()
    again = SynonymMap(dict(d.items()))
    assert again.expand("写满") == m.expand("写满")
