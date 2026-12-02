"""v2 题库的有效性：词频失效，结构有效。

这套测试是 v1 失效的直接产物。v1 的纯频次基线 0.4757、随机基线 0.4535，
说明那批题奖励的是词频而不是判断。v2 把这两条压到 0 附近，
同时保留「结构运算仍然有效」这一条——否则题目就变成随机噪声了。

三条必须同时成立：

1. **频次失效**：纯频次前 6 ≈ 0
2. **随机失效**：随机前 6 ≈ 0
3. **结构有效**：链视角 >> 0，否则题目只是噪声，谁做都是 0

第 3 条最重要。只压住前两条很容易——把关键项换成谁都猜不到的词就行，
但那不是有效题目，那是随机数。必须有某个**非频次的**读法能拿到分。
"""

from __future__ import annotations

from agh.hive_cases import CASES_V2
from agh.hive_chain import chain_frame
from agh.hive_experiment import score_reading
from agh.hive_rule import MechanicalWorker, _item_sentences

#: 频次/随机基线的上限：压到几乎为零才算把词频线索切断
NOISE_CEILING = 0.05

#: 链视角的下限：题目必须有某个「非频次」的读法能拿分
CHAIN_FLOOR = 0.40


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


def test_v2_has_32_cases() -> None:
    assert len(CASES_V2) == 32
    assert CASES_V2[0].case_id == "gv-01"
    assert CASES_V2[-1].case_id == "gv-32"


def test_v2_frequency_baseline_is_dead() -> None:
    """纯按词频排序，一个关键项都拿不到。

    v1 这里是 0.4757。压到 0 附近的意思是：
    「哪个词出现得多」和「哪个是主线节点」已经彻底解耦。
    """
    mean = sum(_freq_score(c) for c in CASES_V2) / len(CASES_V2)
    assert mean < NOISE_CEILING, f"频次基线 {mean:.4f} ≥ {NOISE_CEILING}，词频线索没切断"


def test_v2_random_baseline_is_dead() -> None:
    """按抽取顺序取前几个，也拿不到分。"""
    mean = sum(_random_score(c) for c in CASES_V2) / len(CASES_V2)
    assert mean < NOISE_CEILING, f"随机基线 {mean:.4f} ≥ {NOISE_CEILING}"


def test_v2_chain_frame_still_works() -> None:
    """链视角仍然拿得到分——否则题目只是噪声，不是有效题目。

    这条和上两条一起才构成「题目有效」：
    词频不管用，但**看结构**管用。
    """
    w = MechanicalWorker()
    f = chain_frame()
    mean = sum(score_reading(w.read(c.material, f).figure, [], c).score for c in CASES_V2) / len(CASES_V2)
    assert mean > CHAIN_FLOOR, f"链视角 {mean:.4f} ≤ {CHAIN_FLOOR}，题目可能只是噪声"


def test_v2_gestalt_frames_are_near_zero() -> None:
    """格式塔五格在 v2 上几乎归零。

    这不是缺陷，是**诊断**：这五格的能力就是数频次。
    剥掉词频线索后它们什么也剩不下——因为它们的实现里没有任何一步
    在算「谁先于谁」，只有计数、邻接、位置。

    这条测试记录的是一个诚实的结论：v1 上「多视角有效」的结论，
    在这个测量下无法复现，因为它测量的是词频。
    """
    from agh.hive import FRAMES

    w = MechanicalWorker()
    for f in FRAMES:
        mean = sum(score_reading(w.read(c.material, f).figure, [], c).score for c in CASES_V2) / len(CASES_V2)
        assert mean < 0.20, (
            f"{f.name} 在 v2 上得了 {mean:.4f}，说明它并非只靠词频——那就要重新审视「前五格只是数频次」这个判断"
        )


def test_v2_key_items_appear_exactly_once_in_chain() -> None:
    """每个关键项只出现 1 次：这是切断词频线索的机制本身。

    如果哪天有人为了「让题目更自然」把关键项重复几次，
    这条会红——因为那正是 v1 失效的原因。
    """
    for case in CASES_V2:
        for k in case.key_items:
            n = case.material.count(k)
            assert n == 1, f"{case.case_id} 的 {k} 出现 {n} 次，频次线索回来了"
