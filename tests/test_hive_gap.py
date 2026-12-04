"""缺口过滤：背景段的否定句不是缺口。

## 要解决的问题

`_GAP_MARKERS` 抓字面否定词（缺/没/未/待），而中文里说「这事还没办完」
几乎必然含这些字。于是背景段（反复说同一件事的噪声）全被判为缺口。

v9 上实测：按长度降序的前 6 个缺口，**全部是背景句原文**：

    [12] 目录结构到今天还没定下来
    [12] 值班安排的表格还没发出来
    [12] 人事档案的电子化还没做完

而这些是噪声，不是「机制链上缺的一环」。

## 判据

信息密度 = 句子里「只在本文别的句子也出现过」的 3 字片段占比。

实测分布（v9 前 4 题）：
    背景句 0.704 ~ 0.748
    机制句 0.985 ~ 1.000
分界取 0.85。

## 两次失败的判据（已弃用，记下来防止重走）

1. **跨句 2 字片段重合度** —— v3 上背景句与机制句几乎零重合，冗余度全在 0.00~0.09。
   因为背景噪声是句内重复，不是跨句重复。
2. **句内 n 字片段重复次数** —— v3 上有效（120→18），v9 上判出 0 句。
   因为 v9 把同一个词分散在四句里各说一次。

两版的共同盲点：都在看「字面怎么重复」，没看「重复的是什么」。
"""

from __future__ import annotations

from agh.cases_v3 import CASES_V3
from agh.cases_v9 import CASES_V9
from agh.hive import HiveConfig, run_hive_chain
from agh.hive_gap import (
    background_sentences,
    filter_gaps,
    information_density,
    split_sentences,
)
from agh.hive_rule import MechanicalWorker


def test_background_sentences_found_on_v9() -> None:
    """v9 的背景句必须被识别出来。

    v9 每题前 4 句是刻意写的噪声（同一主题说四遍）。
    识别率低说明判据没生效。
    """
    total_bg = total_sent = 0
    for c in CASES_V9:
        total_bg += len(background_sentences(c.material))
        total_sent += len(split_sentences(c.material))
    assert total_bg >= len(CASES_V9), f"只识别出 {total_bg}/{total_sent} 句背景，判据失效"


def test_v9_background_is_the_noise_sentences() -> None:
    """识别出的应当是「目录结构」「值班安排」这类噪声主题句，不是机制句。"""
    c = CASES_V9[0]
    bg = background_sentences(c.material)
    assert bg, "gs-01 一句背景都没识别出来"
    # 机制句不该被判为背景
    mech_keys = ("环形缓冲区", "刷盘协程池", "校验拦截点", "提交位移表")
    for s in bg:
        assert not any(k in s for k in mech_keys), f"机制句被误判为背景：{s}"


def test_mechanism_sentences_have_higher_density() -> None:
    """核心不变式：机制句的信息密度高于背景句。"""
    c = CASES_V9[0]
    sents = split_sentences(c.material)
    dens = information_density(sents)
    pairs = list(zip(sents, dens, strict=True))
    bg = [d for s, d in pairs if "目录结构" in s]
    mech = [d for s, d in pairs if "环形缓冲区" in s or "校验拦截点" in s]
    assert bg and mech
    assert min(mech) > max(bg), f"机制句密度 {mech} 未高于背景句 {bg}"


def test_gap_filtering_cuts_v9_hard() -> None:
    """v9 上过滤应当砍掉绝大部分缺口——因为它们本来就是背景噪声。"""
    w = MechanicalWorker()
    raw = kept = 0
    for c in CASES_V9:
        g = run_hive_chain(c.material, [w], cfg=HiveConfig(max_rounds=3)).final.open_gaps
        raw += len(g)
        kept += len(filter_gaps(g, c.material))
    assert raw > 0, "v9 上一个缺口都没检出，前提变了"
    assert kept < raw * 0.5, f"只砍掉 {raw - kept}/{raw}，过滤没起作用（{raw} -> {kept}）"


def test_filter_drops_short_fragments() -> None:
    """2~3 字碎片无法检索，必须剔除。"""
    kept = filter_gaps(["两版", "今天", "吵一次"], CASES_V9[0].material, min_len=4)
    assert kept == (), f"过短碎片没被剔除：{kept}"


def test_filter_keeps_mechanism_gaps() -> None:
    """机制句里的缺口应当保留——过滤不能变成「全砍」。"""
    c = CASES_V9[0]
    # 手动构造一个来自机制句的缺口
    mech_sent = next(s for s in split_sentences(c.material) if "校验拦截点" in s)
    kept = filter_gaps([mech_sent], c.material)
    assert kept == (mech_sent,), f"机制句的缺口被误删：{kept}"


def test_documented_limitation_on_v3() -> None:
    """v3 上这个判据效果弱——**已知限制，钉住不修**。

    v3 的噪声被堆在单句里（逗号连成一句），句内重复多、跨句重合少，
    所以信息密度不低，判不出来。

    这条测试的作用是：如果哪天 v3 突然能判出来了，说明判据改了，
    应当同步更新 docs/gap-detection-is-wrong.md 里的说明。
    """
    total_bg = sum(len(background_sentences(c.material)) for c in CASES_V3)
    assert total_bg <= 5, (
        f"v3 上识别出 {total_bg} 句背景，超出预期。"
        "若判据改进到能处理「句内堆叠」式的噪声，应当更新文档并放宽这条。"
    )
