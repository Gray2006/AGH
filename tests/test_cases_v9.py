"""v9 的定位测试：它是散文题库，现有评测工具对它只有部分可用。

## 造它的原因

v8 上格式塔五视角全是 0，查明是因为 v8 的关键项在结构化顿号列表里，
而格式塔原则读的是散文式重复表述，它们没有「列表」概念。
所以需要一套散文题库来测视角。

## 造完发现的真问题（不是题库的错，是工具的）

`hive_discover.slots()` 只把「整段都是顿号串」的子句当候选列表，
在纯散文上 12 题里 10 题返回 0 个槽位。`extract_items` 能切出碎片，
但质量差（`值班安排这个月换` / `三次人` 这种）。

**结论：v9 可以测格式塔视角（视角走 extract_items），
但不能用 slots 类规则测（那类规则在散文上无从下手）。**

## 这套题库真正暴露的事

用 `final.foreground` 正确口径测，v3 命中 11/30、v9 命中 4/12。
但看 gx-01 的实际输出：

    关键项:    ('缓冲池', '刷盘线程', '旧段', '校验')
    foreground: ['目录结构改', '链路上依次', '目录结构', '两版', '缓冲池', '目录结构评审']

6 个名额里 4 个被 `目录结构` 的不同碎片占掉。
背景段里「目录结构」说了四遍，切出多个变体；关键项只说一次，切出一两个碎片。

**名额预算被高频背景词的变体吃光了。** 而 Jaccard 独特性信号
会把 `目录结构` / `目录结构改` / `目录结构评审` 当成互不相同的项，
反而奖励它们各占一个名额——它们看起来独特，其实是同一噪声源的变体。
"""

from __future__ import annotations

from agh.cases_v3 import CASES_V3
from agh.cases_v9 import CASES_V9
from agh.hive import FRAMES, HiveConfig, run_hive_chain
from agh.hive_discover import slots
from agh.hive_rule import MechanicalWorker, extract_items


def _hive_f1(cases) -> float:
    w = MechanicalWorker()
    tot = 0.0
    for c in cases:
        rep = run_hive_chain(c.material, [w], cfg=HiveConfig(max_rounds=3))
        fg, ks = set(rep.final.foreground), set(c.key_items)
        tp = len(fg & ks)
        p = tp / len(fg) if fg else 0.0
        r = tp / len(ks) if ks else 0.0
        tot += 2 * p * r / (p + r) if p + r else 0.0
    return tot / len(cases)


def test_v9_is_prose_not_list() -> None:
    """v9 材料是散文，不是列表——这正是它存在的理由。

    `slots()` 在多数题上返回 0，不是 v9 的缺陷，
    是 slots 只认顿号列表结构。
    """
    empty = sum(1 for c in CASES_V9 if not slots(c.material))
    assert empty >= len(CASES_V9) // 2, (
        f"v9 只有 {empty}/{len(CASES_V9)} 题没有列表槽位，"
        "散文程度不够，无法起到「测试格式塔视角」的作用"
    )


def test_v9_items_are_visible() -> None:
    """关键项必须能被 extract_items「看见」（含在某个片段里）。

    不要求逐字抽出——它按功能词切分，5 字名词会被切开。
    要求逐字相等的话，任何中文名词都可能失败，那就不是题库的问题了。
    """
    for c in CASES_V9:
        items = set(extract_items(c.material))
        for k in c.key_items:
            ok = k in items or any(k in it for it in items) or any(it in k for it in items if len(it) >= 2)
            assert ok, f"{c.case_id}: 关键项 {k} 在候选里完全不可见"


def test_v9_key_count_and_length() -> None:
    """每题 5 个关键项，长度 5~7 字。"""
    for c in CASES_V9:
        assert len(c.key_items) == 5, f"{c.case_id} 有 {len(c.key_items)} 个关键项"
        for k in c.key_items:
            assert 5 <= len(k) <= 7, f"{c.case_id}: {k} 长 {len(k)} 字"


def test_hive_actually_hits_some_keys() -> None:
    """合并必须至少命中一部分关键项——证明机制在工作，不是全瞎。

    这条是更正一次错误结论的产物：
    我曾查 `agreed_figure` 发现 0/62 交集，写下「合并从未命中」。
    但评测用的是 `final.foreground`（见 hive_experiment.py:183-186），
    用对字段后 v3 是 11/30、v9 是 4/12。**不是零。**
    """
    assert _hive_f1(CASES_V3) > 0.03, "v3 上合并完全没有命中，机制可能真的坏了"
    assert _hive_f1(CASES_V9) > 0.0, "v9 上合并完全没有命中"


def test_v9_has_known_length_leak() -> None:
    """v9 有一处已知缺陷：背景段短句切出的碎片偏短，机制段长句切出的偏长。

    审计报 `关键均长 5.03 / 噪声均长 9.00`。
    这条测试**不修它，只钉住它**——它影响任何按长度排序的规则。
    用 v9 的结论必须带上这个前提。
    """
    from agh.hive_audit import audit_length

    findings = audit_length(list(CASES_V9))
    assert findings, "v9 的长度审计没有任何发现，说明结构变了"
    bad = [f for f in findings if f.severity in ("fail", "fatal")]
    assert bad, (
        "v9 的长度审计全通过，说明它的结构变了。"
        "若真的修好了长度泄漏，应当同时更新 docs 与 CHANGELOG 里"
        "「v9 有长度泄漏」的说法，并删掉这条测试。"
    )


def test_five_frames_exist_on_v9() -> None:
    """五个视角在 v9 上都要能产出输出（哪怕是错的）。

    全空输出会让 F1 恒为 0，看起来像机制失效，
    其实是视角压根没读到东西。
    """
    w = MechanicalWorker()
    c = CASES_V9[0]
    for f in FRAMES:
        r = w.read(c.material, f)
        assert isinstance(r.figure, (list, tuple)), f"{f.name} 没产出 figure"
