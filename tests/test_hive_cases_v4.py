"""v4 题库契约测试 + 跨分布验证。

v4 是用来验证「加权机制不是过拟合」的第二套题库。它必须和 v3
有实质差异（领域、关键项类型），同时保持同样的硬约束。

这里钉住两类东西：
1. 题库自身的硬约束（不满足就不能和 v3 比）
2. 跨分布结论（加权在 v4 上也胜过 chain 单格）
"""

from __future__ import annotations

from agh.cases_v3 import CASES_V3
from agh.cases_v4 import CASES_V4
from agh.hive import FRAMES, Frame, GestaltMerge, merge_readings
from agh.hive_chain import chain_frame
from agh.hive_experiment import score_reading
from agh.hive_order import HARD_ORDER
from agh.hive_rule import MechanicalWorker, extract_items
from agh.hive_select import cell_weights, learn_budget, overlap_scores


def test_case_count() -> None:
    assert len(CASES_V4) == 24


def test_key_items_appear_exactly_once() -> None:
    """关键项必须恰好出现一次。

    v3 当初就是因为关键项出现多次而泄题（纯频次基线 0.5889 打败多视角）。
    这条是防同一个坑。
    """
    for c in CASES_V4:
        for k in c.key_items:
            assert c.material.count(k) == 1, f"{c.case_id}: {k} 出现 {c.material.count(k)} 次"


def test_key_items_are_extractable() -> None:
    """关键项必须能被 extract_items 原样抽出。

    抽不出就不能算「视角看得见」，测试会变成在测抽取器覆盖率。
    """
    for c in CASES_V4:
        items = set(extract_items(c.material))
        missing = [k for k in c.key_items if k not in items]
        assert not missing, f"{c.case_id}: 抽不出 {missing}"


def test_no_key_item_contains_another() -> None:
    """关键项之间不能互相包含，否则计数会重复。"""
    for c in CASES_V4:
        for i, a in enumerate(c.key_items):
            for b in c.key_items[i + 1 :]:
                assert a not in b and b not in a, f"{c.case_id}: {a} / {b} 互相包含"


def test_key_item_count_and_length() -> None:
    for c in CASES_V4:
        assert 4 <= len(c.key_items) <= 6, f"{c.case_id}: {len(c.key_items)} 个关键项"
        assert 150 <= len(c.material) <= 280, f"{c.case_id}: 长度 {len(c.material)}"


def test_every_case_has_order_marker() -> None:
    """每题都要有强制先后标记，否则 order 视角无输入。"""
    for c in CASES_V4:
        assert any(m in c.material for m in HARD_ORDER), f"{c.case_id}: 无 order 标记"


def test_domains_differ_from_v3() -> None:
    """v4 的标识符不能和 v3 重复太多，否则不算独立分布。"""
    v3_ids = {k for c in CASES_V3 for k in c.key_items}
    v4_ids = {k for c in CASES_V4 for k in c.key_items}
    shared = v3_ids & v4_ids
    assert len(shared) <= 2, f"v3/v4 共享了 {len(shared)} 个关键项：{shared}"


def _prep():
    w = MechanicalWorker()
    order = Frame(name="order", principle="次序", figure_hint="x", ground_hint="y", question="z", mode="order")
    chain = chain_frame()
    frames = [*FRAMES, chain, order]
    names = [f.name for f in frames]
    by_name = {f.name: f for f in frames}
    readings = {c.case_id: {n: w.read(c.material, by_name[n]) for n in names} for c in CASES_V4}
    sets = {c.case_id: {n: set(r.figure) for n, r in readings[c.case_id].items()} for c in CASES_V4}
    return readings, sets, names


def _eval(readings, case_of, ids, members, W, budget):
    tot = 0.0
    for cid in ids:
        m = merge_readings([readings[cid][n] for n in members])
        if W:
            m = GestaltMerge(
                n_cells=m.n_cells,
                agreed_figure=m.agreed_figure,
                contested=m.contested,
                open_gaps=m.open_gaps,
                supported=m.supported,
                per_cell=m.per_cell,
                cell_weight=tuple(W.items()),
            )
        fg = list(m.foreground)[:budget] if budget else list(m.foreground)
        tot += score_reading(fg, [], case_of[cid]).score
    return tot / len(ids)


def test_chain_is_most_novel_on_v4_too() -> None:
    """chain 在 v4 上也必须是平均 Jaccard 最低的格子。

    这是加权机制的前提：信号要能识别出「谁最独特」。
    """
    _readings, sets, _names = _prep()
    scores = overlap_scores(list(sets.values()))
    assert scores[0].name == "chain", f"v4 上最独特的不是 chain 而是 {scores[0].name}"


def test_weighted_beats_chain_alone_on_v4() -> None:
    """加权合并在 v4 上必须也超过 chain 单格。

    v3（0.6552 vs 0.4968）和 v4（0.5750 vs 0.2500）都成立，
    这是「机制跨分布有效」的直接证据。
    """
    readings, sets, _names = _prep()
    ids = [c.case_id for c in CASES_V4]
    case_of = {c.case_id: c for c in CASES_V4}
    members = ["chain", "order"]
    W = cell_weights(list(sets.values()), members)
    bud = learn_budget(list(sets.values()))
    weighted = _eval(readings, case_of, ids, members, W, bud)
    single = _eval(readings, case_of, ids, ["chain"], None, None)
    assert weighted > single, f"v4 上加权 {weighted:.4f} 没超过 chain 单独 {single:.4f}"


def test_v3_weights_transfer_to_v4() -> None:
    """在 v3 上学的权重，直接用在 v4 上，仍然要赢。

    这是最硬的跨分布证据：权重不是为某套题调出来的。
    """
    readings, _sets, _names = _prep()
    ids = [c.case_id for c in CASES_V4]
    case_of = {c.case_id: c for c in CASES_V4}
    members = ["chain", "order"]

    # 用 v3 学（必须用全部七格的全局 Jaccard——只给两格时 Jaccard 对称，
    # 算出来都是 1，退化成 equal。这个坑在 v5.10 踩过）
    w = MechanicalWorker()
    order = Frame(name="order", principle="次序", figure_hint="x", ground_hint="y", question="z", mode="order")
    chain = chain_frame()
    all_frames = [*FRAMES, chain, order]
    by_name = {f.name: f for f in all_frames}
    all_names = [f.name for f in all_frames]
    v3_sets = [{n: set(w.read(c.material, by_name[n]).figure) for n in all_names} for c in CASES_V3]
    W3_all = cell_weights(v3_sets)
    W3 = {n: W3_all[n] for n in members}
    b3 = learn_budget(v3_sets)

    weighted = _eval(readings, case_of, ids, members, W3, b3)
    single = _eval(readings, case_of, ids, ["chain"], None, None)
    assert weighted > single, f"v3 权重迁到 v4 后 {weighted:.4f} 没超过 {single:.4f}"
    # 权重应当就是那条稳定的 5:1
    assert W3["chain"] > W3["order"], f"v3 学到的权重方向不对：{W3}"


def test_budget_is_four_on_v4() -> None:
    """v4 上预算也应当是 4（与 v3 一致）。"""
    _readings, sets, _names = _prep()
    assert learn_budget(list(sets.values())) == 4
