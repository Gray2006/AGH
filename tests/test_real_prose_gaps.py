"""真实中文散文语料上的缺口检测：钉住已知的失败。

## 为什么要有这个文件

v3 和 v9 都是自造的。此前所有「散文上如何」的结论都没有自然语言证据。
`data/cases_real.jsonl` 是 17 篇网页正文（2026-12-23 抓取，未改写措辞），
跨篇短语覆盖率 6.6%（v3 是 71.7%），是项目里唯一的真实自然语言材料。

**这套语料没有人工标注的关键项**，所以只能测缺口检测，不能算 F1。
测试里不许为了凑数去伪造 key_items。

## 这些测试是「钉住失败」，不是「验证成功」

如果哪天缺口检测在真实散文上真有大改进，这些测试会失败，
届时应当更新测试与 docs/gap-detection-on-real-prose.md，而不是放宽断言。
"""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest

from agh.hive import HiveConfig, run_hive_chain
from agh.hive_gap import filter_gaps, information_density, split_sentences
from agh.hive_rule import MechanicalWorker

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data" / "cases_real.jsonl"
CFG = HiveConfig(max_rounds=3)
W = MechanicalWorker()

#: 语料文件的 sha256（前 16 位）。测试读的是**落盘快照**，不会重新抓网。
#: 若语料被重新抓取或改动，这条会失败——届时确认新语料同样合格后更新。
CORPUS_SHA16 = "2ae451ebc768a70e"


def test_corpus_snapshot_is_fixed() -> None:
    """语料必须是固定快照，不能每次跑测试都去抓网。"""
    import hashlib

    if not DATA.exists():
        pytest.skip(f"缺真实语料 {DATA}，先跑 scripts/fetch_real_prose.py")
    sha = hashlib.sha256(DATA.read_bytes()).hexdigest()[:16]
    assert sha == CORPUS_SHA16, (
        f"语料快照变了（{sha} != {CORPUS_SHA16}）。"
        "确需重抓时，先核对 docs/gap-detection-on-real-prose.md 的数字，再更新这个常量"
    )


def _load() -> list[dict]:
    if not DATA.exists():
        pytest.skip(f"缺真实语料 {DATA}，先跑 scripts/fetch_real_prose.py")
    return [json.loads(ln) for ln in DATA.read_text(encoding="utf-8").splitlines() if ln.strip()]


def _gaps(material: str):
    final = run_hive_chain(material, [W], cfg=CFG).final
    raw = tuple(final.open_gaps)
    kept = filter_gaps(raw, material) if raw else ()
    return raw, kept


def test_corpus_is_real_not_templated() -> None:
    """**语料合法性**：真实散文不能有跨篇复现的模板短语。

    这是上一轮打穿 v3 的判据：v3 的 5 字短语跨篇覆盖 71.7%，
    真实语料 6.6%。如果这条失败，说明语料抓坏了（混进导航/推广语），
    或者有人往里塞了自造材料。
    """
    cases = _load()
    assert len(cases) >= 12, f"只抓到 {len(cases)} 篇，样本太少"

    from collections import defaultdict

    where: dict[str, set[str]] = defaultdict(set)
    for c in cases:
        t = re.sub(r"[^\u4e00-\u9fff]", "|", c["material"])
        for chunk in t.split("|"):
            for i in range(len(chunk) - 4):
                where[chunk[i : i + 5]].add(c["case_id"])

    shared = {p for p, ids in where.items() if len(ids) >= 2}
    total_sents = 0
    covered = 0
    for c in cases:
        for s in re.split(r"[。；！？]", c["material"]):
            if len(s.strip()) < 6:
                continue
            total_sents += 1
            if any(p in s for p in shared):
                covered += 1

    ratio = covered / max(1, total_sents)
    assert ratio < 0.15, (
        f"真实语料的跨篇短语覆盖率 {ratio:.1%}，超过 15%。"
        "v3（自造）是 71.7%，正常真实散文应在 10% 以下。"
        "要么语料混进了站点模板，要么掺了自造材料"
    )


def test_no_fabricated_key_items() -> None:
    """真散文没有人工标注，`key_items` 必须是空的。"""
    for c in _load():
        assert c["key_items"] == [], (
            f"{c['case_id']} 竟然有 key_items。真散文没有人工标注，"
            "伪造标注会让 F1 数字失去意义"
        )
        assert c["source_url"].startswith("http"), f"{c['case_id']} 缺来源 URL"
        assert c["fetched_at"], f"{c['case_id']} 缺抓取时间"


def test_gap_detection_fires_on_real_prose_but_mostly_wrong() -> None:
    """**钉住失败**：真实散文上漏报率不高，但报出来的几乎都不是真缺口。

    实测（17 篇）：
        报出原始缺口 14/17 篇（82%）
        过滤后还剩 7/17 篇（41%），共 22 条
        人眼判定其中真缺口 **0 条**

    这条测试只钉住「规模」，不钉「内容」——内容判真假需要人，
    写进测试会变成又一处自欺。内容层面见 docs/gap-detection-on-real-prose.md。
    """
    cases = _load()
    n_raw = 0
    n_kept = 0
    total_kept = 0
    for c in cases:
        raw, kept = _gaps(c["material"])
        if raw:
            n_raw += 1
        if kept:
            n_kept += 1
            total_kept += len(kept)

    assert n_raw == 14, f"报原始缺口的篇数从 14 变成 {n_raw}，判据变了"
    assert n_kept == 7, f"过滤后还剩缺口的篇数从 7 变成 {n_kept}，判据变了"
    assert total_kept == 22, f"过滤后缺口总数从 22 变成 {total_kept}，判据变了"


def test_density_judge_collapses_on_theme_focused_articles() -> None:
    """**钉住已知缺陷**：`information_density` 会把主题集中的长文整篇判成背景。

    实测 4 篇平均密度 <= 0.022：
        real-e97210c9 0.022 / real-a3737c70 0.000 /
        real-814b30f7 0.001 / real-bd3a3507 0.000

    根因：该判据实际度量「片段跨句复现率」，实测
    跨句复现率与平均密度的相关系数 r = -0.991。
    主题集中的文章，每句都在重复主题词，于是整篇被判背景。

    **这是判据错，不是材料差。** 修它要用真实语料重估，
    不能继续只在 v9 上调参。
    """
    cases = {c["case_id"]: c for c in _load()}
    collapsed = []
    for cid, c in cases.items():
        sents = split_sentences(c["material"])
        if len(sents) < 20:
            continue
        d = information_density(sents)
        if sum(d) / len(d) <= 0.03:
            collapsed.append(cid)

    assert len(collapsed) >= 3, (
        f"整篇被判背景的篇数从 4 变成 {len(collapsed)}：{collapsed}。"
        "若密度判据已被修好，请更新 docs/gap-detection-on-real-prose.md 与本测试"
    )
