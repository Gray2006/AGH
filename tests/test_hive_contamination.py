"""结论是否依赖「为了迎合测试而被改过」的题目。

背景：题库扩展时，gc-24 与 gc-32 原本单视角能到 0.80 / 0.75，
触碰了 `test_single_frame_has_a_clear_ceiling` 里「单视角不超过上限」的前提。
当时的处理是把这两道题改简单，而不是改测试。

那个方向有问题：修改的是**数据**，而受益的是「多视角优于单视角」这个**假设**。
所以这里必须显式验证：把这两道题排除，主结论还在不在。

结果：在，而且差距几乎不变（+0.0851 → +0.0779）。
说明结论不依赖那两道题，污染检查通过。这条测试留着，防止以后又有人
「改题去迁就断言」却没人复核。
"""

from __future__ import annotations

from agh.hive_cases import CASES
from agh.hive_experiment import hive_arm, plain_arm, run_hive_experiment, union_arm
from agh.hive_rule import MechanicalWorker


def _hive_delta(cases) -> float:
    w = MechanicalWorker()
    arms = [
        plain_arm("greedy", w),
        plain_arm("sc5", w, repeats=5),
        union_arm("union", w),
        hive_arm("hive", w),
    ]
    r = run_hive_experiment(arms, list(cases), baseline="sc5", resamples=2000)
    return r.means["hive"] - r.means["sc5"]


def test_hive_advantage_does_not_depend_on_adjusted_cases() -> None:
    """排除被调整过的两道题，hive 仍然优于成本对齐基线。"""
    adjusted = {"gc-24", "gc-32"}
    clean = [c for c in CASES if c.case_id not in adjusted]
    assert len(clean) == len(CASES) - 2  # 确认那两道确实存在

    full_delta = _hive_delta(CASES)
    clean_delta = _hive_delta(clean)

    assert clean_delta > 0, f"排除调整题后优势消失（{clean_delta:+.4f}），结论不可信"
    # 两道题不该造成数量级差异
    assert abs(full_delta - clean_delta) < 0.05, (
        f"结论高度依赖被调整的题（全量 {full_delta:+.4f} vs 排除 {clean_delta:+.4f}）"
    )


def test_case_materials_are_not_trivially_aligned() -> None:
    """题目不能「按频次排序就能全中」——那是在测词频，不是在测判断。

    判据不是「关键项出现次数必须不同」（各出现一次很正常），
    而是：**关键项不能同时是最高频的那几个**。
    如果所有 key_item 都在频次榜前排，那 plain 基线必然全中，
    题目就没有区分度。
    """
    from agh.hive_rule import extract_items

    for case in CASES:
        for k in case.key_items:
            assert case.material.count(k) > 0, f"{case.case_id} 的 {k} 在材料里不出现"

        items = extract_items(case.material)
        counts = {i: case.material.count(i) for i in items}
        ranked = sorted(items, key=lambda i: (-counts[i], items.index(i)))
        # 关键项在频次榜上的名次。只统计**抽取器真的抽出来**的那些——
        # 抽不出来的项不存在于候选池，它对「按频次排序能拿多少分」没有影响，
        # 把它算进分母只会让这条断言测到抽取器的覆盖率，而不是题目的区分度。
        positions = [ranked.index(k) for k in case.key_items if k in ranked]
        assert positions, f"{case.case_id} 的 key_items 一个都抽不出来"
        # 至少要有一个关键项排在前面之外——否则纯按频次就全中了
        assert max(positions) >= len(positions), (
            f"{case.case_id} 的 key_items 全部排在频次榜最前（名次 {positions}），按频次即可全中"
        )
