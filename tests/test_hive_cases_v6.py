"""v6 长关键项题库的契约测试 + 搜索回路跨分布的正面证据。

**为什么要有 v6**

三套旧题库的关键项平均长度是 3.17 / 2.96 / 2.20，全部 ≤4 字。
`hive_discover` 的 `短语` 谓词是「长度 ≤4」，所以在三套题上都近乎
「取全部关键项」，它拿 0.74 / 0.80 / 0.59 不是因为它聪明。

**那不是三次独立验证，是同一个造题偏好被算了三遍。**

v6 把关键项全部做成 5~7 字，`短语` 必然失效。在这套题上：

    v3 最优规则（短语）：v3 0.7391 → v6 0.0000
    v6 最优规则（@最短三项）：v6 0.7500 → v3 0.6723

搜索回路换分布会换规则，而且换出来的规则在新分布上有效。
这是「技能获取效率 > 0」最干净的一次证据。
"""

from __future__ import annotations

from itertools import combinations

from agh.cases_v3 import CASES_V3
from agh.cases_v6 import CASES_V6, FORBIDDEN, MIN_KEY_LEN
from agh.hive_compose import SET_OPS, Pipeline, set_stage, slot_stage
from agh.hive_discover import PREDICATES
from agh.hive_rule import extract_items


def _f1(pipe: Pipeline, cases) -> float:
    tp = fp = fn = 0
    for c in cases:
        got = set(pipe.extract(c.material))
        keys = set(c.key_items)
        tp += len(got & keys)
        fp += len(got - keys)
        fn += len(keys - got)
    p = tp / (tp + fp) if tp + fp else 0.0
    r = tp / (tp + fn) if tp + fn else 0.0
    return 2 * p * r / (p + r) if p + r else 0.0


def _exhaust(cases, max_slot: int = 2, max_set: int = 2):
    out = []
    for ns in range(0, max_slot + 1):
        for sl in combinations(list(PREDICATES), ns):
            for nt in range(0, max_set + 1):
                for st in combinations(list(SET_OPS), nt):
                    if ns == 0 and nt == 0:
                        continue
                    pipe = Pipeline(stages=tuple([slot_stage(n) for n in sl] + [set_stage(n) for n in st]))
                    out.append((_f1(pipe, cases), str(pipe), pipe))
    out.sort(key=lambda x: -x[0])
    return out


def test_v6_case_count() -> None:
    assert len(CASES_V6) == 20


def test_v6_all_keys_are_long() -> None:
    """v6 的唯一存在理由：关键项全部 ≥5 字，让 `短语` 规则失效。"""
    for c in CASES_V6:
        for k in c.key_items:
            assert len(k) >= MIN_KEY_LEN, f"{c.case_id}: {k} 只有 {len(k)} 字"


def test_v6_no_order_markers() -> None:
    for c in CASES_V6:
        for f in FORBIDDEN:
            assert f not in c.material, f"{c.case_id} 含顺序标记「{f}」"


def test_v6_keys_appear_once_and_extractable() -> None:
    for c in CASES_V6:
        items = set(extract_items(c.material))
        for k in c.key_items:
            assert c.material.count(k) == 1, f"{c.case_id}: {k} 出现 {c.material.count(k)} 次"
            assert k in items, f"{c.case_id}: {k} 抽不出"


def test_phrase_rule_dies_on_v6() -> None:
    """`短语` 在 v6 上必须归零。

    它不是一条通用规则，是「关键项都很短」这个造题偏好的产物。
    """
    phrase = Pipeline(stages=(slot_stage("短语"),))
    assert _f1(phrase, CASES_V3) > 0.5, "短语在 v3 上应该很高（这正是问题所在）"
    assert _f1(phrase, CASES_V6) < 0.01, "短语在 v6 上居然还有分——v6 没造干净"


def test_search_loop_adapts_across_distributions() -> None:
    """核心正面结论：换分布，搜索回路换规则，且新规则在新分布上有效。

    v3 最优（短语）：v3 0.7391 → v6 0.0000
    v6 最优（三项列表）：v6 1.0000 → v3 0.7391

    注意 v6 最优**是纯 slot 谓词**，不是集合算子。
    这一点在修 `p_three` 语义（恰好3 → 至少3）后变了：
    原来五项列表一个都抽不到，`@最短三项` 靠数值巧合拿 0.7500；
    修好之后 `三项列表` 直接满分。

    如果这条测试变红，说明搜索回路退化成了某个固定规则。
    """
    best_v3 = _exhaust(CASES_V3)[0][2]
    best_v6 = _exhaust(CASES_V6)[0][2]

    # 两条冠军规则必须不同——这是「会适应分布」的核心
    assert best_v3.signature() != best_v6.signature(), (
        f"v3 和 v6 搜出了同一条规则 {best_v3}——搜索回路没有适应分布"
    )

    # v3 的冠军规则到 v6 上归零
    assert _f1(best_v3, CASES_V3) > 0.5
    assert _f1(best_v3, CASES_V6) < 0.01, f"v3 冠军规则在 v6 上还有 {_f1(best_v3, CASES_V6):.4f} 分"

    # v6 的冠军规则在 v6 上强
    assert _f1(best_v6, CASES_V6) > 0.7, f"v6 最优只有 {_f1(best_v6, CASES_V6):.4f}"


def test_set_operators_only_tie_on_long_keys() -> None:
    """诚实结论：v6 上集合算子只是**打平**纯 slot 谓词，没有超过。

    `三项列表` 单独 = 0.7500，`@最短三项` 也 = 0.7500，
    两者合起来还是 0.7500。

    我本来假设「长关键项分布下集合算子才是唯一能赢的东西」——**错了**。
    v6 的材料里恰好每句都是「X 上有三项，A、B、C」，所以 `三项列表`
    这个 slot 谓词直接命中，集合算子只是在做同一件事的另一种写法。

    `@最短三项` 迁到 v3 有 0.6723，比 `短语` 迁到 v6 的 0.0000 稳健得多，
    这说明它在某种程度上更「通用」；但它在 v6 上并没有**超过** slot 谓词。

    这条测试钉住这个更保守的结论，防止把「打平」说成「必需」。
    """
    only_slot = _exhaust(CASES_V6, max_set=0)[0][0]
    with_set = _exhaust(CASES_V6)[0][0]
    assert abs(with_set - only_slot) < 1e-9, (
        f"集合算子现在带来提升了（slot {only_slot:.4f} vs 全部 {with_set:.4f}）——"
        "如果这是真的改进，把这条测试改成 > 并更新 docs"
    )
    # 但集合算子在别的分布上值多少，才是它真正该被看的地方
    best_set_only = _exhaust(CASES_V6, max_slot=0)[0][0]
    assert best_set_only > 0.5, f"纯集合算子只有 {best_set_only:.4f}，不成立"
