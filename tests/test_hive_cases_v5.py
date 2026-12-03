"""v5 题库契约 + 命门结论的回归测试。

v5 是用来检验「机制是否只对链式句式有效」的第三套题库。
结论是**失效**（蜂巢 0.0500 vs 最强单格 0.2750），这里把结论钉死，
防止以后又拿一个虚假的正数当成果。
"""

from __future__ import annotations

from agh.cases_v5 import CASES_V5, FORBIDDEN
from agh.hive import FRAMES, Frame, GestaltMerge, merge_readings
from agh.hive_chain import chain_frame
from agh.hive_experiment import score_reading
from agh.hive_rule import MechanicalWorker, extract_items
from agh.hive_select import cell_weights, learn_budget


def test_case_count() -> None:
    assert len(CASES_V5) == 40


def test_no_order_markers() -> None:
    """v5 的前提：完全没有顺序/链路标记。

    这是它能当「命门」的唯一理由。一旦混进顺序词，chain 就会被喂饱，
    测试失去意义。
    """
    for c in CASES_V5:
        for f in FORBIDDEN:
            assert f not in c.material, f"{c.case_id} 含顺序标记「{f}」"


def test_key_items_appear_once_and_extractable() -> None:
    for c in CASES_V5:
        for k in c.key_items:
            assert c.material.count(k) == 1, f"{c.case_id}: {k} 出现 {c.material.count(k)} 次"
        items = set(extract_items(c.material))
        missing = [k for k in c.key_items if k not in items]
        assert not missing, f"{c.case_id}: 抽不出 {missing}"


def test_hit_counts_have_variance() -> None:
    """每道题的可抽取性必须有变化。

    这条是防 v5 第一版的坑：所有题用同一模板时，figure-ground 每题
    恰好命中 1 个，F1 变成常数 0.2000，标准差 0.0000。
    那不是稳健，是测量退化——我在上面得出过错误的「+0.0333 稳健」。
    """
    w = MechanicalWorker()
    hits = []
    for c in CASES_V5:
        got = set(w.read(c.material, FRAMES[4]).figure)  # figure-ground
        hits.append(len(got & set(c.key_items)))
    assert len(set(hits)) > 1, f"figure-ground 命中数全相同：{hits[:5]}，题库退化"


def test_chain_collapses_without_chain_syntax() -> None:
    """没有顺序标记时，chain 必须接近 0。

    这是「chain 是枚举句式解析器」的直接证据。
    """
    w = MechanicalWorker()
    cf = chain_frame()
    score = sum(score_reading(w.read(c.material, cf).figure, [], c).score for c in CASES_V5) / len(CASES_V5)
    assert score < 0.05, f"chain 在无顺序标记题库上仍有 {score:.4f}，说明 v5 造得不干净"


def test_hive_loses_to_single_frame_on_v5() -> None:
    """核心结论：无链式结构时，蜂巢输给最强单格。

    v3: +0.0479 / v4: +0.0972 / v5: **-0.2250（0/5）**
    这是「机制不通用，只在有强单格时有效」的证据。

    如果以后有人改进了机制、把这条测绿了，那是真进展；
    在那之前，不要引用 v3/v4 的正数当作通用结论。
    """
    w = MechanicalWorker()
    order = Frame(name="order", principle="次序", figure_hint="x", ground_hint="y", question="z", mode="order")
    chain = chain_frame()
    frames = [*FRAMES, chain, order]
    names = [f.name for f in frames]
    by_name = {f.name: f for f in frames}

    sets = [{n: set(w.read(c.material, by_name[n]).figure) for n in names} for c in CASES_V5]
    W = cell_weights(sets)
    bud = learn_budget(sets)

    def hive() -> float:
        tot = 0.0
        for c in CASES_V5:
            m = merge_readings([w.read(c.material, by_name[n]) for n in names])
            m = GestaltMerge(
                n_cells=m.n_cells,
                agreed_figure=m.agreed_figure,
                contested=m.contested,
                open_gaps=m.open_gaps,
                supported=m.supported,
                per_cell=m.per_cell,
                cell_weight=tuple(W.items()),
            )
            tot += score_reading(list(m.foreground)[:bud], [], c).score
        return tot / len(CASES_V5)

    def single(name: str) -> float:
        f = by_name[name]
        return sum(score_reading(w.read(c.material, f).figure, [], c).score for c in CASES_V5) / len(CASES_V5)

    scores = {n: single(n) for n in names}
    best = max(scores, key=lambda k: scores[k])
    assert best != "chain", f"v5 上最强单格居然还是 chain（{best}），题库没造干净"
    assert hive() < scores[best], (
        f"蜂巢 {hive():.4f} 竟然超过了 {best} 单格 {scores[best]:.4f}——"
        "如果这是真的改进，请更新 docs/gestalt-hive-v5-no-chain.md 并重写这条测试"
    )


def test_budget_is_four_on_v5() -> None:
    w = MechanicalWorker()
    order = Frame(name="order", principle="次序", figure_hint="x", ground_hint="y", question="z", mode="order")
    chain = chain_frame()
    frames = [*FRAMES, chain, order]
    names = [f.name for f in frames]
    sets = [{n: set(w.read(c.material, {f.name: f for f in frames}[n]).figure) for n in names} for c in CASES_V5]
    assert learn_budget(sets) == 4
