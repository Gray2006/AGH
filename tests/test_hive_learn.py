"""主动学习回路：缺口 -> 检索 -> 新知识 -> 新疑问 -> 再读。

## 这是什么

AGH 的目标定位是 AGI 的**思维链路层**：靠主动学习外部知识、产生新疑问，推动迭代。

`run_hive_chain` 已有 reframe 循环，但它只读同一份材料，是纯自问自答：

    读 -> 找到缺口 -> 换个看法再读同一份材料 -> 缺口还在 -> 停

缺口永远补不上，因为答案不在这段材料里。

`run_learning_chain` 补的是外部那一步：

    读 -> 缺口 -> 外部检索 -> 新知识并入材料 -> 新疑问 -> 再读完整版

## 关键设计：空转不是学习

- `max_stagnant` 是防空转闸：连续查不到新知识就停，不反复撞同一堵墙
- `LearningRound.stagnant` 为 True 表示这轮没学到东西
- 新疑问只从**新学到的知识**里生成，不重复原缺口

一个错误的回路比一个不工作的回路更危险，因为它会产生「我们在学习」的错觉。

## 边界

- 没有真实外部知识源。`DictSource` 是确定性本地字典，验证机制用。
- 缺口必须先经 `hive_gap.filter_gaps` 过滤，否则检索的是背景噪声。
- 这个模块证明**机制在跑**，不是**系统能学到真东西**。
"""

from __future__ import annotations

from agh.cases_v3 import CASES_V3
from agh.hive import HiveConfig
from agh.hive_gap import filter_gaps
from agh.hive_learn import (
    DictSource,
    NullSource,
    run_learning_chain,
)
from agh.hive_rule import MechanicalWorker

W = MechanicalWorker()
CFG = HiveConfig(max_rounds=3)


def test_null_source_stops_immediately() -> None:
    """查不到东西必须停，不能空转到轮数耗尽。"""
    c = CASES_V3[0]
    r = run_learning_chain(c.material, [W], NullSource(), cfg=CFG, max_learn_rounds=5)
    assert len(r.rounds) == 1, f"空转了 {len(r.rounds)} 轮"
    assert r.closed_reason.startswith("stagnant")
    assert r.learned == ()


def test_learned_knowledge_enters_material() -> None:
    """查到的知识必须真的并进材料，否则下一轮读的还是旧的。"""
    c = CASES_V3[0]
    gaps = filter_gaps(
        run_learning_chain(c.material, [W], NullSource(), cfg=CFG).rounds[0].gaps,
        c.material,
    )
    assert gaps, "v3 上过滤后没有缺口，测试前提变了"
    src = DictSource([gaps[0] + " 由后台线程统一处理，取决于批次大小"])
    r = run_learning_chain(c.material, [W], src, cfg=CFG, max_learn_rounds=2)
    assert r.learned, "查到了知识却没记进 learned"
    assert len(r.material) > len(c.material), "材料没有扩充"
    assert r.learned[0] in r.material


def test_new_questions_come_from_new_knowledge() -> None:
    """新疑问必须来自新知识，不能是原缺口的复读。"""
    c = CASES_V3[0]
    src = DictSource(["目录结构改 由提交检查点维护，取决于事务是否落盘"])
    r = run_learning_chain(c.material, [W], src, cfg=CFG, max_learn_rounds=2)
    for q in r.questions:
        assert q in r.material, f"疑问 {q} 不是来自学到的知识"
    # 若产生了疑问，它必须含开放标记
    for q in r.questions:
        assert any(m in q for m in ("取决于", "需要确认", "尚未")), f"疑问 {q} 没有开放标记"


def test_stagnant_flag() -> None:
    """`LearningRound.stagnant` 要如实反映有没有学到东西。

    注意：缺口过滤在 v5.8.0 之后变了（不再把已进 figure 的项当缺口），
    所以这里要**先取真实缺口**再构造知识源，不能硬编码词。
    """
    c = CASES_V3[0]
    r = run_learning_chain(c.material, [W], NullSource(), cfg=CFG, max_learn_rounds=3)
    assert all(rr.stagnant for rr in r.rounds)

    gaps = r.rounds[0].gaps if r.rounds else ()
    assert gaps, "v3 上过滤后没有缺口，测试前提变了"
    src = DictSource([gaps[0] + " 由后台线程统一处理"])
    r2 = run_learning_chain(c.material, [W], src, cfg=CFG, max_learn_rounds=2)
    assert r2.rounds[0].fetched, "构造的知识源没匹配上，测试前提变了"
    assert not r2.rounds[0].stagnant, "查到了东西却标记为 stagnant"


def test_gaps_are_filtered_before_query() -> None:
    """传给知识源的缺口必须先过背景过滤。

    v9 上未过滤的缺口全是背景句原文；不过滤就会拿噪声去检索。
    """
    from agh.cases_v9 import CASES_V9

    c = CASES_V9[0]
    r = run_learning_chain(c.material, [W], NullSource(), cfg=CFG, max_learn_rounds=2)
    for rnd in r.rounds:
        for g in rnd.gaps:
            assert len(g) >= 4, f"过滤后仍有过短碎片：{g}"


def test_v9_has_few_clean_gaps() -> None:
    """v9 上的干净缺口极少——**已知限制，钉住**。

    v5.8.0 时是 3 个；修掉「已进 figure 的项仍被当缺口」之后变成 9 个，
    而且质量变好了（出现了 `键怎么切`、`哪些键挤` 这种真疑问）。

    和 v9 的 44 个原始缺口相比仍是极少数——绝大多数原缺口是背景噪声。
    如果哪天这里显著变多，说明缺口检测真的改进了，
    应当更新 docs/gap-detection-is-wrong.md 并放宽这条。
    """
    from agh.cases_v9 import CASES_V9
    from agh.hive import run_hive_chain

    kept = 0
    raw = 0
    for c in CASES_V9:
        g = run_hive_chain(c.material, [W], cfg=CFG).final.open_gaps
        raw += len(g)
        kept += len(filter_gaps(g, c.material))
    assert kept <= 12, f"v9 上保留 {kept} 个缺口，超出预期"
    assert kept < raw * 0.4, f"过滤后仍保留 {kept}/{raw}，说明过滤没起作用"
