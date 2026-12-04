"""真实知识源：文件知识库 + 缓存，可审计。

## 为什么重要

学习回路（`hive_learn`）之前只跑过 `DictSource` 玩具源和 `NullSource`。
「靠主动学习外部知识推动迭代」这个论点**从未端到端验证过**。
这个模块提供真实现，且**不做网络请求**——
检索由外部完成并落盘，保证「学到了什么」可复核。

详见 `docs/learning-loop-half-works.md`。
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from agh.hive_kb import CachedSource, FileSource, KnowledgeEntry, _keywords, load_entries


def _write_kb(path: Path, entries: list[tuple[str, str]]) -> None:
    with path.open("w", encoding="utf-8") as f:
        for a, s in entries:
            f.write(json.dumps({"q": "测试", "a": a, "src": s}, ensure_ascii=False) + "\n")


@pytest.fixture()
def kb_path(tmp_path: Path) -> Path:
    p = tmp_path / "kb.jsonl"
    _write_kb(
        p,
        [
            ("环形缓冲区写满后，刷盘协程池按段轮转，旧段回收器等待所有读者释放引用", "s1"),
            ("旧段回收采用 epoch 代际机制，回收器只释放代际最小的段", "s2"),
            ("校验拦截点在合并前执行，失败记录进入死信队列由后台补偿任务重放", "s3"),
        ],
    )
    return p


def test_load_entries_from_jsonl(kb_path: Path) -> None:
    es = load_entries(kb_path)
    assert len(es) == 3
    assert es[0].source == "s1"
    assert "环形缓冲区" in es[0].answer


def test_load_entries_plain_text(tmp_path: Path) -> None:
    p = tmp_path / "kb.txt"
    p.write_text("第一条知识\n# 注释行\n\n第二条知识\n", encoding="utf-8")
    es = load_entries(p)
    assert len(es) == 2, f"注释与空行应被跳过：{es}"
    assert es[1].answer == "第二条知识"


def test_load_entries_missing_file(tmp_path: Path) -> None:
    assert load_entries(tmp_path / "nope.jsonl") == []


def test_knowledge_entry_roundtrip() -> None:
    e = KnowledgeEntry("内容", question="问", source="src")
    assert KnowledgeEntry.from_dict(e.to_dict()).answer == "内容"


def test_keywords_do_not_use_whole_sentence() -> None:
    """**这是修过的关键缺陷。**

    原实现把没标点的整句当关键词，导致命中分数恒为 0，检索永远返回空。
    实测 4 个问题里 3 个全为 0。
    """
    q = "校验拦截点失败记录去哪"
    keys = _keywords(q)
    assert keys != [q], "整句被当成唯一关键词，会让检索完全失效"
    assert any("校验拦截点" in k for k in keys), f"没抽出有效关键词：{keys}"
    assert len(keys) <= 12, "关键词太多会稀释匹配分数"


def test_keywords_drop_function_chars() -> None:
    """全是功能字的片段不该进关键词。"""
    keys = _keywords("这个是了")
    assert not any(set(k) <= set("这个是了") for k in keys), f"功能字混进关键词：{keys}"


def test_file_source_finds_by_keyword(kb_path: Path) -> None:
    src = FileSource(kb_path)
    assert src.size == 3

    got = src.query("旧段回收")
    assert got, "该实现应能匹配到知识"
    assert all("旧段" in g for g in got)

    got2 = src.query("校验拦截点失败记录去哪")
    assert got2 and "死信队列" in got2[0], f"检索失败：{got2}"


def test_file_source_respects_limit(kb_path: Path) -> None:
    src = FileSource(kb_path)
    assert len(src.query("旧段回收", limit=1)) <= 1


def test_file_source_returns_empty_for_unrelated(kb_path: Path) -> None:
    """查不到就返回空，**不要编**。"""
    assert FileSource(kb_path).query("量子色动力学") == ()


def test_cached_source_hits_cache(kb_path: Path, tmp_path: Path) -> None:
    """第二次问同一个问题，不该再走上游。"""
    inner = FileSource(kb_path)
    cache = tmp_path / "cache.jsonl"
    cs = CachedSource(inner, cache)

    first = cs.query("旧段回收")
    assert first
    assert cs.hits == 0
    second = cs.query("旧段回收")
    assert second == first
    assert cs.hits == 1, f"没命中缓存，hits={cs.hits}"


def test_cached_source_persists_to_disk(kb_path: Path, tmp_path: Path) -> None:
    """缓存必须落盘，否则「学到了什么」无法复核。"""
    cache = tmp_path / "cache.jsonl"
    cs = CachedSource(FileSource(kb_path), cache)
    cs.query("旧段回收")
    assert cache.exists(), "缓存没有落盘"
    text = cache.read_text(encoding="utf-8")
    assert "旧段" in text


def test_cached_source_records_misses(tmp_path: Path) -> None:
    """查过但没有也要记，避免下次重复检索。"""
    empty = tmp_path / "empty.jsonl"
    empty.write_text("", encoding="utf-8")
    cache = tmp_path / "cache.jsonl"
    cs = CachedSource(FileSource(empty), cache)
    assert cs.query("完全无关的问题") == ()
    assert "__miss__" in cache.read_text(encoding="utf-8")


def test_cached_source_survives_reload(kb_path: Path, tmp_path: Path) -> None:
    """新实例能读回缓存的「无结果」，不会重新问上游。"""
    empty = tmp_path / "empty.jsonl"
    empty.write_text("", encoding="utf-8")
    cache = tmp_path / "cache.jsonl"
    CachedSource(FileSource(empty), cache).query("无关问题")

    again = CachedSource(FileSource(empty), cache)
    assert again.query("无关问题") == ()
    assert again.hits == 1, "重启后应命中缓存里的 miss 记录"
