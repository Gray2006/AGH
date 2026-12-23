"""端到端：真实知识 + 同义扩展 + 疑问驱动，能否连出多轮迭代。

## 这是对 AGI 论点最直接的检验

各部件此前单独验证过，但没合起来跑过完整多轮。
合起来跑的结果（docs/kb-real.jsonl 6 条真实知识，同义表启用）：

    gs-01
      第0轮 query='缓存写满'  查1 问1 followup='队列'
      第1轮 query='队列'     查3 问4 followup='补偿'
      第2轮 query='补偿'     查2 问1 followup='监听'
      第3轮 query='监听'     查1 问0 followup=''
      材料 231 -> 414 字，学到 4 条

**每一轮的查询词都来自上一轮的疑问。** 这就是「疑问推动迭代」。

## 但只有部分材料能跑起来

    gs-01  4 轮
    gs-02  1 轮（stagnant）
    gs-03  1 轮（stagnant）
    gs-04  1 轮（stagnant）

原因不是 bug：这几题的原始缺口**全部来自背景句**
（`接口文档没人愿意维护`、`值班安排的表格还没发出来`），
`filter_gaps` 把它们全剔了，剔得对。

它们的机制段没有「未办完」型缺口标记词，而缺口检测只认标记词——
这是已知的能力上限，不是配置问题。
"""

from __future__ import annotations

import pytest

from agh.cases_v9 import CASES_V9
from agh.hive import HiveConfig
from agh.hive_kb import FileSource
from agh.hive_learn import run_learning_chain
from agh.hive_rule import MechanicalWorker
from agh.hive_synonym import SynonymMap

CFG = HiveConfig(max_rounds=3)
W = MechanicalWorker()
KB = "docs/kb-real.jsonl"


def _run(case_index: int, rounds: int = 4):
    src = FileSource(KB, synonyms=SynonymMap())
    return run_learning_chain(
        CASES_V9[case_index].material, [W], src, cfg=CFG, max_learn_rounds=rounds
    )


@pytest.mark.skipif(not __import__("pathlib").Path(KB).exists(), reason="缺真实知识库")
def test_gs01_iterates_more_than_two_rounds() -> None:
    """**核心**：gs-01 必须能连出 2 轮以上真实迭代。

    只有 1 轮说明回路没在转；这是 v5.13.0 的主要成果，不能被无声破坏。
    """
    r = _run(0)
    assert len(r.rounds) >= 2, f"只跑了 {len(r.rounds)} 轮，回路没在转"
    assert len(r.learned) >= 2, f"只学到 {len(r.learned)} 条"


@pytest.mark.skipif(not __import__("pathlib").Path(KB).exists(), reason="缺真实知识库")
def test_material_grows_each_round() -> None:
    """材料必须真的在长——这是「学到东西」的硬证据。"""
    c = CASES_V9[0]
    r = _run(0)
    assert len(r.material) > len(c.material), "材料没有增长，说明没学到任何知识"
    assert len(r.material) - len(c.material) >= 100, (
        f"只增长了 {len(r.material) - len(c.material)} 字，太少"
    )


@pytest.mark.skipif(not __import__("pathlib").Path(KB).exists(), reason="缺真实知识库")
def test_round_two_query_comes_from_round_one_question() -> None:
    """**核心**：第 1 轮的查询必须等于第 0 轮的 followup。

    这条直接钉住「疑问驱动下一轮」——回路的关键机制。
    """
    r = _run(0)
    assert len(r.rounds) >= 2, "轮数不够，无法验证迭代链"
    r0, r1 = r.rounds[0], r.rounds[1]
    assert r0.followup, "第 0 轮没产生 followup"
    assert r1.query == r0.followup, (
        f"第 1 轮没有跟着第 0 轮的疑问走："
        f"followup={r0.followup!r} but query={r1.query!r}"
    )


@pytest.mark.skipif(not __import__("pathlib").Path(KB).exists(), reason="缺真实知识库")
def test_iteration_eventually_stops() -> None:
    """必须会停——无新知识就终止，不能无限转。"""
    r = _run(0, rounds=6)
    assert r.closed_reason, "回路没给出终止原因"
    assert len(r.rounds) <= 6


@pytest.mark.skipif(not __import__("pathlib").Path(KB).exists(), reason="缺真实知识库")
def test_synonyms_enable_first_hit() -> None:
    """启用同义表后，「缓存写满」能更稳地匹配到缓冲区知识。

    注意：知识库扩充后（新增「缓存雪崩」一条），字面匹配也可能命中，
    所以这里不强断言「字面必须返回空」——那取决于知识库里恰好有哪些词。
    只断言同义扩展后能拿到「缓冲区」相关的知识。
    """
    syn = FileSource(KB, synonyms=SynonymMap())
    got = syn.query("缓存写满")
    assert got, "同义扩展后仍查不到「缓存写满」"
    assert any("缓冲区" in g or "已满" in g for g in got), f"没查到缓冲区相关知识：{got[:2]}"


@pytest.mark.skipif(not __import__("pathlib").Path(KB).exists(), reason="缺真实知识库")
def test_background_only_cases_stop_immediately() -> None:
    """**钉住已知上限**：缺口全是背景句的材料，第 0 轮就停。

    gs-02 的原始缺口只有 `接口文档没人愿意维护` 这类背景抱怨，
    `filter_gaps` 全部剔除——剔得对，但这也意味着这类材料跑不动。
    如果哪天它们能跑起来了，说明缺口检测有实质进步，应当更新文档。
    """
    for idx in (1, 2, 3):
        r = _run(idx)
        assert len(r.rounds) == 1, (
            f"gs-0{idx + 1} 突然能迭代 {len(r.rounds)} 轮了？"
            "若缺口检测真有改进，请更新本测试与文档"
        )
        assert "stagnant" in r.closed_reason


@pytest.mark.skipif(not __import__("pathlib").Path(KB).exists(), reason="缺真实知识库")
def test_real_coverage_is_five_of_twelve() -> None:
    """**钉住真实覆盖率**：12 题里 5 题能连出 2 轮以上，正好是有真缺口的 5 题。

    这不是「只能处理 5/12」。查过机制段原文：
    另外 7 题（gs-02/03/04/07/09/11/12）的机制是**完整讲完的**——
    每段都是「零件 A 干什么 → 零件 B 干什么 → 收尾讲整体」，衔接词齐全。
    它们本来就没有缺口，回路正确地停下来了。

    所以 5/12 的含义是：**12 题里有 5 题确实值得去查外部知识，
    回路没有对完整材料过度触发。** 这是想要的保守行为，不是缺陷。

    详见 docs/the-7-cases-have-no-gaps.md。
    """
    works = [i for i in range(12) if len(_run(i).rounds) >= 2]
    assert len(works) == 5, (
        f"能跑起来的是 {len(works)} 题（索引 {works}），不是 5 题。"
        "若确有改进请更新文档与本测试。"
    )
    assert works == [0, 4, 5, 7, 9], f"能跑的题目变了：{works}，请核对后再改这条断言"


def test_cases_that_iterate_are_exactly_the_ones_with_gaps() -> None:
    """**只在 v9 上成立的等价关系**，不是通用能力。

    v9（12 题，自造规整文本）：能迭代的题 == 过滤后有缺口的题，两集合相等。

    **但这不泛化。** 在 v3（30 题真实散文）上实测：

        有真缺口 28 题，能迭代 11 题，漏 17 题

    漏的那些，缺口词是 `出账之前`/`校验之前`/`归档之前`/`派单之前`/
    `入库之前`/`放量之前`/`升级之前`——7 题共用同一个句式模板，
    根本不是机制缺口。另有一些是切坏的前缀（`仓库里三种`）。

    原因：v9 的衔接词是我写进去的（「否则」「不然」「就交给」），
    v3 的散文靠上下文衔接，不靠连接词。缺口检测依赖字面连接词，
    所以在 v9 上能工作，在散文上产出套话碎片。

    详见 docs/precision-on-v9-does-not-generalize.md。
    本测试只钉住 v9 的行为，**不要**据此声称回路判断精确。
    """
    from agh.hive import run_hive_chain
    from agh.hive_gap import filter_gaps

    has_gap = []
    iterates = []
    for i, c in enumerate(CASES_V9):
        final = run_hive_chain(c.material, [W], cfg=CFG).final
        gaps = filter_gaps(tuple(final.open_gaps), c.material) if final.open_gaps else ()
        if gaps:
            has_gap.append(c.case_id)
        if len(_run(i).rounds) >= 2:
            iterates.append(c.case_id)

    assert has_gap == iterates, (
        f"v9 上有缺口的题 {has_gap} 与能迭代的题 {iterates} 不一致。"
        "注意：这个等价只在 v9 上成立，v3 上实测漏 17 题。"
    )


def test_skip_marker_no_longer_produces_gaps() -> None:
    """**钉住 v5.14.1 的修正**：`跳过` 不再算缺口线索。

    含「跳过」的句子 100% 是 `X 之前必须先做 Y，A、B、C 都是跳过 Y 的代价`。
    这类句子说的是**跳过会有什么代价**——机制讲完整了，不是缺口。
    把它当缺口线索，等于把「说清了后果」误读成「没做」。

    实测移除后：v3 报缺口 28 → 19 题，v9 的 5 个真缺口题一个不损。
    详见 `scripts/gapstudy_ablate_gap_markers.py` 与 `docs/gap-detection-is-wrong.md`。
    """
    from agh.cases_v3 import CASES_V3
    from agh.hive import run_hive_chain
    from agh.hive_gap import filter_gaps, split_sentences
    from agh.hive_rule import _GAP_MARKERS

    assert "跳过" not in _GAP_MARKERS, "「跳过」被加回缺口标记了，它会重新引入误伤"

    for c in CASES_V3:
        final = run_hive_chain(c.material, [W], cfg=CFG).final
        gaps = filter_gaps(tuple(final.open_gaps), c.material) if final.open_gaps else ()
        for g in gaps:
            src = next((s for s in split_sentences(c.material) if g in s), "")
            assert "都是跳过" not in src, (
                f"{c.case_id} 又拿「跳过…的代价」这句报缺口了：{g!r} <- {src!r}"
            )


def test_v3_gap_count_is_known() -> None:
    """**钉住 v3 的缺口数量**：19 题有缺口，共 56 条。

    改这条之前先读 `docs/v3-is-not-real-prose.md`：
    v3 是**自造规整题**（不是「真实散文」），它的 30 题共用同一套
    `链路依次是 A、B、C` / `三者串行推进` / `X 之前必须先 Y` 模板。
    所以这 19 题说明的是「在 v3 的造题模板上还剩多少误报」，
    **不能**当成在自然语言上的准确率。

    数量变了说明判据变了，请先确认是哪一侧的问题再改。
    """
    from agh.cases_v3 import CASES_V3
    from agh.hive import run_hive_chain
    from agh.hive_gap import filter_gaps

    with_gap = 0
    total = 0
    for c in CASES_V3:
        final = run_hive_chain(c.material, [W], cfg=CFG).final
        gaps = filter_gaps(tuple(final.open_gaps), c.material) if final.open_gaps else ()
        if gaps:
            with_gap += 1
            total += len(gaps)

    assert (with_gap, total) == (19, 56), (
        f"v3 缺口变成 {with_gap} 题 / {total} 条（原为 19 / 56）。"
        "若判据确有改进，请连同 docs/v3-is-not-real-prose.md 一起更新"
    )
