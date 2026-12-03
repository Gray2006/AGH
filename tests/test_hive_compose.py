"""v8 上的组合价值测试 + 库学习。

核心命题：**在关键项分散于两处不同形状列表时，组合（并集）严格优于任何单条规则。**

这是整个项目里第一次有干净的「1+1>2」证据。
"""

from __future__ import annotations

from itertools import combinations

from agh.cases_v8 import CASES_V8, MIN_KEY_LEN, SPLIT_THREE, SPLIT_TWO
from agh.hive_compose import SET_OPS, Pipeline, set_stage, slot_stage
from agh.hive_discover import PREDICATES
from agh.hive_rule import extract_items


def _f1_sets(sets, cases):
    tp = fp = fn = 0
    for got, c in zip(sets, cases, strict=False):
        k = set(c.key_items)
        tp += len(got & k)
        fp += len(got - k)
        fn += len(k - got)
    pr = tp / (tp + fp) if tp + fp else 0.0
    rc = tp / (tp + fn) if tp + fn else 0.0
    return 2 * pr * rc / (pr + rc) if pr + rc else 0.0


def f1_pipe(p, cases):
    return _f1_sets([set(p.extract(c.material)) for c in cases], cases)


def union_pipe(pipes, cases):
    sets = []
    for c in cases:
        u = set()
        for p in pipes:
            u |= set(p.extract(c.material))
        sets.append(u)
    return _f1_sets(sets, cases)


P3 = Pipeline(stages=(slot_stage("三项列表"),))
P2 = Pipeline(stages=(slot_stage("两项列表"),))


# ---------------------------------------------------------------- 契约


def test_v8_case_count() -> None:
    # 从 8 题扩到 20 题：8 题时留一题 8/8 全胜 +0.3185 是小样本高估，
    # 扩到 20 题后变成 11 胜 0 负 9 平、平均 +0.1232（更可信，也更弱）
    assert len(CASES_V8) == 20


def test_v8_keys_long() -> None:
    for c in CASES_V8:
        for k in c.key_items:
            assert len(k) >= MIN_KEY_LEN, f"{c.case_id}: {k} 只有 {len(k)} 字"


def test_v8_each_case_has_two_groups() -> None:
    for c in CASES_V8:
        assert len(c.key_items) == SPLIT_THREE + SPLIT_TWO, f"{c.case_id} 关键项数不对"


def test_v8_keys_extractable() -> None:
    for c in CASES_V8:
        items = set(extract_items(c.material))
        for k in c.key_items:
            assert k in items, f"{c.case_id}: {k} 抽不出"


def test_v8_phrase_rule_dead() -> None:
    """v8 的关键项必须都 >4 字，否则 `短语` 白拿满分、掩盖组合价值。"""
    assert f1_pipe(Pipeline(stages=(slot_stage("短语"),)), CASES_V8) < 0.01


# ---------------------------------------------------------------- 核心命题


def test_single_rules_cannot_reach_ceiling() -> None:
    """单条规则在 v8 上不可能满分——这是组合有意义的**前提**。"""
    s3 = f1_pipe(P3, CASES_V8)
    s2 = f1_pipe(P2, CASES_V8)
    assert s3 < 1.0, f"三项列表 {s3:.4f} 已经满分，v8 设计失败"
    assert s2 < 1.0, f"两项列表 {s2:.4f} 已经满分，v8 设计失败"


def test_union_beats_every_single_rule() -> None:
    """固定两支的并集，严格优于这两支各自单独的表現。

    v8 加噪声后并集不再能拿 1.0000（全收会被噪声惩罚），
    但 `三项列表 | 两项列表` 仍高于单支。

    注意这里只钉「固定这两支」的和。穷举所有单条流水线的最优可能更高
    （`@最短项 → @最长项` 0.5278），真正的并联上限在
    `test_hive_union.py::test_union_beats_all_single_pipelines` 里验证。
    """
    s3 = f1_pipe(P3, CASES_V8)
    s2 = f1_pipe(P2, CASES_V8)
    u = union_pipe([P3, P2], CASES_V8)
    assert u > max(s3, s2) + 0.05, (
        f"并集 {u:.4f} 没有明显超过单条 max({s3:.4f}, {s2:.4f})——"
        "「1+1>2」不成立，要更新 docs"
    )


def test_intersection_is_useless() -> None:
    """交集在两组互斥的关键项上是 0——顺带说明为什么不能靠交集合并。"""
    sets = [
        set(P3.extract(c.material)) & set(P2.extract(c.material))
        for c in CASES_V8
    ]
    assert _f1_sets(sets, CASES_V8) < 0.05


def test_exhaustive_search_finds_union_equivalent() -> None:
    """穷举单条流水线，确认搜索本身达不到并集的水平。

    搜索空间里的任何**单条**流水线都 ≤ 并集的值。
    这说明「组合」不是搜索能替代的，必须真的把两个输出合起来。
    """
    best = 0.0
    for ns in range(1, 3):
        for sl in combinations(list(PREDICATES), ns):
            for nt in range(0, 3):
                for st in combinations(list(SET_OPS), nt):
                    p = Pipeline(stages=tuple([slot_stage(n) for n in sl] + [set_stage(n) for n in st]))
                    best = max(best, f1_pipe(p, CASES_V8))
    u = union_pipe([P3, P2], CASES_V8)
    assert u > best, f"并集 {u:.4f} 没超过穷举单条最好的 {best:.4f}"


# ---------------------------------------------------------------- 库学习


def test_library_learning_helps_when_union_is_needed() -> None:
    """库学习：把「三项列表」当库规则，看以它为前缀能否搜出并集等价的组合。

    诚实预期：**不能**。因为 Pipeline 是串联（过滤再过滤），
    而 v8 需要的是并联（两支各抓一部分再合并）。
    这条测试把这个结构性限制钉下来。
    """
    lib = P3
    # 以三项列表为前缀串联，看能不能补上两项列表那 2 个关键项
    best = 0.0
    for nt in range(0, 3):
        for st in combinations(list(SET_OPS), nt):
            p = Pipeline(stages=lib.stages + tuple(set_stage(n) for n in st))
            best = max(best, f1_pipe(p, CASES_V8))
    union_val = union_pipe([P3, P2], CASES_V8)
    assert best <= f1_pipe(lib, CASES_V8) + 1e-9, (
        f"串联居然提升了（{best:.4f} vs 前缀 {f1_pipe(lib, CASES_V8):.4f}）——"
        "如果隔离/串联真的能补漏，改掉这条测试"
    )
    assert union_val > best, "并集应当赢过任何串联扩展"
