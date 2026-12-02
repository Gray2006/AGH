"""题库有效性：关键项不能被「按频次排序」轻易拿到。

**为什么必须锁这条**

v5.2 之前的所有结论都建立在这批题上。后来发现：关键项恰好是材料里
出现次数最多的词，于是「哪个是主线节点」退化成「哪个词出现得多」——
而频次排序是最不需要智能的操作。

实测：纯频次基线（只按 `material.count()` 排前 6）= 0.4757，
与 greedy 基线逐位相同；随机基线 = 0.4535；
关键项在候选池里的中位位置是 4（池子中位 31 个）。

也就是说，随便取前 6 个就能命中一半。这批题测不出任何能力差异。

**判据**

纯频次基线必须显著低于及格线。高的意思只有一个：题目自己在泄题。
"""

from __future__ import annotations

import pytest

from agh.hive_cases import CASES, CASES_V2
from agh.hive_experiment import score_reading
from agh.hive_rule import _item_sentences

#: 纯频次基线允许的上限。超过它就说明「按词频排」能拿到可观分数，
#: 题目奖励的是词频而不是判断。
FREQ_CEILING = 0.30

#: 随机基线允许的上限。随机都高，说明候选池顺序本身就是答案顺序。
RANDOM_CEILING = 0.30


def _freq_score(case, top_k: int = 6) -> float:
    _, items = _item_sentences(case.material)
    if not items:
        return 0.0
    counts = {i: case.material.count(i) for i in items}
    ranked = sorted(items, key=lambda i: (-counts[i], items.index(i)))
    return score_reading(ranked[:top_k], [], case).score


def _random_score(case, top_k: int = 6) -> float:
    _, items = _item_sentences(case.material)
    if not items:
        return 0.0
    return score_reading(items[:top_k], [], case).score


@pytest.mark.xfail(
    strict=True,
    reason="v1 题库已确认失效：关键项就是高频词，纯频次基线 = greedy。"
    "这些测试记录失败的证据，不是待修的 TODO。修法是换 v2 题库（见 test_hive_cases_v2.py）。",
)
def test_pure_frequency_baseline_is_weak() -> None:
    """只按词频排序，拿不到高分。"""
    mean = sum(_freq_score(c) for c in CASES) / len(CASES)
    assert mean < FREQ_CEILING, (
        f"纯频次基线 {mean:.4f} ≥ {FREQ_CEILING}：题目在用词频泄题，"
        "任何「视角有效」的结论都不可信。重写出题规则：主线由关系编码，不由重复次数编码。"
    )


@pytest.mark.xfail(
    strict=True,
    reason="v1 题库的关键项在候选池中位位置是 4（池子 31 个），随便取前 6 就中一半。",
)
def test_random_baseline_is_weak() -> None:
    """按抽取顺序取前几个，也拿不到高分。"""
    mean = sum(_random_score(c) for c in CASES) / len(CASES)
    assert mean < RANDOM_CEILING, f"随机基线 {mean:.4f} ≥ {RANDOM_CEILING}：候选池顺序本身就是答案顺序"


def test_key_items_are_not_the_most_frequent() -> None:
    """关键项不能同时是材料里最高频的那批词。

    逐题检查：每个 key_item 的出现次数，不能**全部**排进该题频次榜前三。
    这不是要求「关键项都低频」，而是要求「频次榜不能直接等于答案表」。
    """
    offenders: list[str] = []
    for case in CASES:
        _, items = _item_sentences(case.material)
        if not items:
            continue
        counts = {i: case.material.count(i) for i in items}
        ranked = sorted(items, key=lambda i: -counts[i])
        top3 = set(ranked[:3])
        hits = sum(1 for k in case.key_items if k in top3)
        # 允许一个关键项撞进前三（避免偶然），不能全撞
        if hits >= len(case.key_items) and hits >= 2:
            offenders.append(f"{case.case_id}({hits}/{len(case.key_items)})")
    assert not offenders, f"这些题的关键项全在频次榜前三：{offenders}"


@pytest.mark.xfail(
    strict=True,
    reason="v1 里背景项出现得比主线项还少，词频本身就是答案。v2 已修好（见下方 v2 断言）。",
)
def test_blank_background_is_repeated_more_than_mainline() -> None:
    """背景项应当比主线项出现得更多——否则词频本身就是主线信号。

    这条是上一条的加强版：不只是「不撞前三」，而是要求
    **背景项的频次中位数 ≥ 关键项的频次中位数**。
    只有做到这一点，压过频次才能算能力。
    """
    import statistics

    bad: list[str] = []
    for case in CASES:
        key_counts = [case.material.count(k) for k in case.key_items]
        if not key_counts:
            continue
        key_med = statistics.median(key_counts)
        # 背景 = 材料里出现但不在 key_items 里的、长度 ≥2 的片段
        _, items = _item_sentences(case.material)
        bg = [case.material.count(i) for i in items if i not in case.key_items]
        if not bg:
            continue
        bg_med = statistics.median(bg)
        if bg_med < key_med:
            bad.append(f"{case.case_id}(key {key_med} > bg {bg_med})")
    assert not bad, f"这些题的背景项出现得比主线项还少，词频即答案：{bad}"


# ---------------------------------------------------------------------------
# v2 题库必须满足上面三条——这才是真正的验收
# ---------------------------------------------------------------------------


def test_v2_frequency_baseline_is_dead() -> None:
    """v2 上纯频次基线必须接近 0（v1 是 0.4757）。"""
    mean = sum(_freq_score(c) for c in CASES_V2) / len(CASES_V2)
    assert mean < FREQ_CEILING, f"v2 频次基线 {mean:.4f} ≥ {FREQ_CEILING}"


def test_v2_random_baseline_is_dead() -> None:
    mean = sum(_random_score(c) for c in CASES_V2) / len(CASES_V2)
    assert mean < RANDOM_CEILING, f"v2 随机基线 {mean:.4f} ≥ {RANDOM_CEILING}"


def test_v2_background_outweighs_mainline() -> None:
    """v2 里背景项必须比主线项重复得多。"""
    import statistics

    bad: list[str] = []
    for case in CASES_V2:
        key_counts = [case.material.count(k) for k in case.key_items]
        _, items = _item_sentences(case.material)
        bg = [case.material.count(i) for i in items if i not in case.key_items]
        if not bg or not key_counts:
            continue
        if statistics.median(bg) < statistics.median(key_counts):
            bad.append(case.case_id)
    assert not bad, f"v2 这些题背景没有压过主线：{bad}"
