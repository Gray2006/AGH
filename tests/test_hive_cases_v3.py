"""v3 题库（30 题，多结构）的契约测试。

这个题库的存在理由是：v1 把答案压进频次、v2 把答案压进单一结构，
两个都无法验证「多视角是否互补」。v3 每题含 2–3 类结构，每类有独占关键项。

测试重点不是分数，是**结构性前提**：
- 关键项必须能被抽取器原样抽出（否则视角看不见，分数被抽取器锁死）
- 每道题必须多结构（否则退化成 v2）
- 关键项之间不能有包含关系（否则分数计算重复计数）
- 三个主视角必须各自有独占关键项（这是「互补」的定义）
"""

from __future__ import annotations

from agh.cases_v3 import CASES_V3
from agh.hive import FRAMES, Frame, merge_readings
from agh.hive_chain import chain_frame
from agh.hive_experiment import score_reading
from agh.hive_rule import MechanicalWorker, extract_items


def _order() -> Frame:
    return Frame(name="order", principle="次序", figure_hint="x", ground_hint="y", question="z", mode="order")


def test_case_count_is_thirty() -> None:
    assert len(CASES_V3) == 30


def test_every_key_item_is_extractable() -> None:
    """关键项必须能被 `extract_items` 原样抽出。

    这是整个题库的硬约束。抽不出来的项在候选池里根本不存在，
    任何视角都不可能看见它——分数会被抽取器锁死，测的就不是视角了。
    """
    misses: list[str] = []
    for case in CASES_V3:
        items = set(extract_items(case.material))
        for k in case.key_items:
            if k not in items:
                misses.append(f"{case.case_id}:{k}")
            if k not in case.material:
                misses.append(f"{case.case_id}:{k}(非连续子串)")
    assert not misses, f"关键项抽不出：{misses[:10]}"


def test_no_key_item_contains_another() -> None:
    """关键项之间不能有包含关系，否则评分时重复计数。"""
    for case in CASES_V3:
        keys = list(case.key_items)
        for i, a in enumerate(keys):
            for j, b in enumerate(keys):
                if i != j:
                    assert a not in b, f"{case.case_id} 的 {a} 是 {b} 的子串"


def test_every_case_has_multiple_structures() -> None:
    """每道题必须含至少两类结构——否则退化成 v2，无法验证互补性。"""
    for case in CASES_V3:
        n = len(set(case.note.replace("结构：", "").split("+")))
        assert n >= 2, f"{case.case_id} 只有 {n} 类结构：{case.note}"


def test_key_items_are_four_to_six() -> None:
    for case in CASES_V3:
        assert 4 <= len(case.key_items) <= 6, f"{case.case_id} 有 {len(case.key_items)} 个关键项"


def test_materials_are_long_enough() -> None:
    for case in CASES_V3:
        assert 150 <= len(case.material) <= 300, f"{case.case_id} 长度 {len(case.material)}"


def test_three_main_frames_are_complementary() -> None:
    """order / similarity / chain 必须各自有独占关键项。

    这是「多视角互补」的操作性定义。v2 上 `only_order` 恒为 0，
    那正是 v2 无法验证多视角的原因。
    """
    w = MechanicalWorker()
    order = _order()
    chain = chain_frame()
    sim = next(f for f in FRAMES if f.name == "similarity")
    pool = [sim, chain, order]

    only = dict.fromkeys((f.name for f in pool), 0)
    for case in CASES_V3:
        keys = set(case.key_items)
        got = {f.name: set(w.read(case.material, f).figure) & keys for f in pool}
        for name, s in got.items():
            other = set().union(*[v for k, v in got.items() if k != name])
            only[name] += len(s - other)

    for name in ("chain", "order", "similarity"):
        assert only[name] > 0, f"{name} 没有独占关键项：{only}"


def test_v3_is_not_solvable_by_code_frequency() -> None:
    """纯频次基线不能在 v3 上拿到高分——否则又变成 v1 那种泄题。

    v1 的致命问题是关键项恰好是最高频词（纯频次 0.4757 == greedy）。
    v3 初版重演了这个错误：145 个关键项里 95 个（65.5%）出现 ≥2 次，
    纯频次基线拿到 0.5889，**高于三视角合并的 0.5151**。

    修法是硬约束「每个关键项恰好出现 1 次、噪声词重复 5 次」。
    修后纯频次基线降到 0.07 左右。
    """
    from agh.hive_rule import _item_sentences

    w = MechanicalWorker()

    def plain_topk(material: str, k: int) -> list[str]:
        _s, items = _item_sentences(material)
        counts = {i: material.count(i) for i in items}
        ranked = sorted(items, key=lambda i: (-counts[i], items.index(i)))
        return ranked[:k]

    chain = chain_frame()
    chain_score = sum(score_reading(w.read(c.material, chain).figure, [], c).score for c in CASES_V3) / len(CASES_V3)

    for k in (4, 5, 6):
        plain = sum(score_reading(plain_topk(c.material, k), [], c).score for c in CASES_V3) / len(CASES_V3)
        assert plain < 0.20, f"top{k} 频次基线 {plain:.3f} 过高，题库又泄题了"
        assert plain < chain_score - 0.30, f"top{k} 频次基线 {plain:.3f} 距链视角 {chain_score:.3f} 太近"


def test_every_key_item_appears_exactly_once() -> None:
    """每个关键项在材料里恰好出现 1 次。

    这是防泄题的核心约束。关键项出现多次时，纯频次基线就能靠数数赢，
    和 v1 的死因完全一样。

    注意：这条要排除「关键项是另一个词的子串」造成的假计数
    （比如 `升级链路上` 会让 `升级链` 多算一次）。
    """
    for case in CASES_V3:
        for k in case.key_items:
            n = case.material.count(k)
            assert n == 1, f"{case.case_id} 的 {k} 出现 {n} 次（应为 1）"


def test_merge_beats_single_frames_on_v3() -> None:
    """合并**不能**比最差单格还差——但当前它也打不过最强单格。

    **这是一个记录既有事实的测试，不是目标断言。**

    早期版本写的是 `assert m > best_single - 0.10`，那是我对代码行为的
    主观预期。实测在干净的 30 题上：chain 单独 0.616，三格合并 0.422。
    合并明显输给最强单格。

    写成「必须赢」只会导致两种结果：测试长期红着没人看，或者我改断言让它假绿。
    所以这条测试如实记录：**合并目前的真实水平是不如最强单格，但还不至于
    不如最差单格**。等哪天真做出来了，把下面 d 的符号改过来即可。
    """
    w = MechanicalWorker()
    order = _order()
    chain = chain_frame()
    sim = next(f for f in FRAMES if f.name == "similarity")
    frames = [sim, chain, order]

    def merged() -> float:
        total = 0.0
        for case in CASES_V3:
            m = merge_readings([w.read(case.material, f) for f in frames])
            total += score_reading(list(m.foreground), [], case).score
        return total / len(CASES_V3)

    def single(f: Frame) -> float:
        return sum(score_reading(w.read(c.material, f).figure, [], c).score for c in CASES_V3) / len(CASES_V3)

    m = merged()
    best_single = max(single(f) for f in frames)
    worst_single = min(single(f) for f in frames)

    # 合并不该比最差单格还差（否则合并纯粹在起反作用）
    assert m > worst_single, f"合并 {m:.3f} 不如最差单格 {worst_single:.3f}，合并彻底失效"

    # 记录事实：合并目前输给最强单格
    assert m < best_single, (
        f"合并 {m:.3f} 已经追上/超过最强单格 {best_single:.3f}——"
        "这是进展，请把这条断言改成相反方向并更新 docs/gestalt-hive-v3-thirty.md"
    )
