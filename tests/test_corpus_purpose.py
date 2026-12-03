"""题库「测什么」的测试。

## 为什么需要

v5.21 把 CLI 默认题库从 V1（作废）改成 v8（权威）后，
`agh hive --compare` 报出蜂巢 0.0000。

查下来不是蜂巢坏了，是 **v8 根本没在测蜂巢**：
它的关键项在 `甲单上有三项，A、B、C` 这种结构化列表里，
而格式塔视角（邻近/相似/连续/闭合/图形-背景）读的是散文式的重复表述。
五个视角的输出全是开头填充句的碎词，一个关键项都碰不到。

这个区别必须被测试钉住，否则以后有人拿 v8 的成绩说
「蜂巢架构表现差」，那就是误读。
"""

from __future__ import annotations

from agh.cases_v3 import CASES_V3
from agh.cases_v8 import CASES_V8
from agh.corpora import CORPORA, by_name
from agh.hive import FRAMES
from agh.hive_rule import MechanicalWorker


def _frame_f1(cases, frame, limit: int = 8) -> float:
    """单视角在某题库前 N 题上的平均 F1。"""
    w = MechanicalWorker()
    tot = 0.0
    for c in cases[:limit]:
        fig = set(w.read(c.material, frame).figure)
        ks = set(c.key_items)
        if not ks:
            continue
        tp = len(fig & ks)
        p = tp / len(fig) if fig else 0.0
        r = tp / len(ks)
        tot += 2 * p * r / (p + r) if p + r > 0 else 0.0
    return tot / min(len(cases), limit)


def test_every_corpus_declares_what_it_probes() -> None:
    """每套题库必须说明它在测什么。留空等于以后没人知道用途。"""
    for c in CORPORA:
        assert c.probes and c.probes != "unspecified", f"{c.name} 没声明 probes"


def test_v8_gestalt_frames_are_blind() -> None:
    """v8 上格式塔视角基本无效——这正是它不该用来评价蜂巢的原因。

    断言「很低」而不是「等于 0」，留一点余量；
    但如果哪天这个数字涨上去了，说明 v8 结构变了，
    届时要重新审视它的用途。
    """
    scores = {f.name: _frame_f1(CASES_V8, f) for f in FRAMES}
    best = max(scores.values())
    assert best < 0.15, (
        f"v8 上格式塔视角的最优值是 {best:.4f}（{scores}），"
        "预期应当很低。若变高了，v8 的结构可能被改动过，需重新确认它的用途。"
    )


def test_v3_gestalt_frames_do_work() -> None:
    """对照：v3 是散文材料，格式塔视角在上面确实有区分度。

    这与 v8 的「全瞎」形成对比——同一套视角，换题库就从有效变无效，
    说明测量工具的选择决定了能测出什么。
    """
    scores = {f.name: _frame_f1(CASES_V3, f) for f in FRAMES}
    best = max(scores.values())
    assert best > 0.10, f"v3 上格式塔视角最优只有 {best:.4f}（{scores}），预期应当有区分度"


def test_v8_probes_text_says_extraction() -> None:
    """v8 的 probes 必须写明它是列表抽取题库，不是格式塔题库。"""
    v8 = by_name("v8")
    assert "列表抽取" in v8.probes
    assert "不可用来评价蜂巢" in v8.probes or "格式塔视角在此基本为 0" in v8.probes


def test_v1_is_not_pickable_as_authoritative() -> None:
    """V1 泄题，绝不能成为默认题库。

    历史遗留：`cli.py` 曾硬编码用 V1 出 `--compare` 的数字。
    """
    from agh.corpora import authoritative

    assert authoritative().name != "V1"
    assert by_name("V1").status == "invalid"
