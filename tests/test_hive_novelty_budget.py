"""按新异度加权 foreground 预算的测试。

要钉住三件事：
1. 默认行为不能变（空权重 == 全 1 == 旧逻辑）
2. 权重方向：给 chain 高权重好过给 order 高权重
3. 加权后确实能超过 chain 单格（这是项目里第一次合并赢单视角）
"""

from __future__ import annotations

from agh.cases_v3 import CASES_V3
from agh.hive import Frame, GestaltMerge, merge_readings
from agh.hive_chain import chain_frame
from agh.hive_experiment import score_reading
from agh.hive_rule import MechanicalWorker


def _pair():
    w = MechanicalWorker()
    order = Frame(name="order", principle="次序", figure_hint="x", ground_hint="y", question="z", mode="order")
    return w, chain_frame(), order


def _score(weights: dict[str, int] | None) -> float:
    w, chain, order = _pair()
    total = 0.0
    for c in CASES_V3:
        m = merge_readings([w.read(c.material, chain), w.read(c.material, order)])
        if weights is None:
            got = list(m.foreground)
        else:
            m2 = GestaltMerge(
                n_cells=m.n_cells,
                agreed_figure=m.agreed_figure,
                contested=m.contested,
                open_gaps=m.open_gaps,
                supported=m.supported,
                per_cell=m.per_cell,
                cell_weight=tuple(weights.items()),
            )
            got = list(m2.foreground)
        total += score_reading(got, [], c).score
    return total / len(CASES_V3)


def _chain_alone() -> float:
    w, chain, _order = _pair()
    return sum(score_reading(w.read(c.material, chain).figure, [], c).score for c in CASES_V3) / len(
        CASES_V3
    )


def test_default_behavior_is_unchanged() -> None:
    """空权重必须等于全 1 权重，且等于旧逻辑的结果。

    这条最重要：新机制不能悄悄改变现有行为，否则 v3 上所有历史数字都失效。
    """
    empty = _score(None)
    ones = _score({"chain": 1, "order": 1})
    assert abs(empty - ones) < 1e-9, f"空权重 {empty:.6f} 与全 1 {ones:.6f} 不一致"


def test_default_matches_known_v3_number() -> None:
    """默认两格合并应当是 0.5574（v3 30 题的既有数字）。"""
    assert abs(_score(None) - 0.5574) < 0.002, f"默认值 {_score(None):.4f} 偏离 0.5574"


def test_weight_direction_matters() -> None:
    """给 chain 高权重必须好过给 order 高权重。

    方向来自 Jaccard：chain 0.074（最低，最独特）vs order 0.097。
    压错方向应当明显变差——这证明权重真的在起作用，不是噪声。
    """
    good = _score({"chain": 5, "order": 1})
    bad = _score({"chain": 1, "order": 5})
    assert good > bad + 0.15, f"权重方向无效：chain5 {good:.4f} vs order5 {bad:.4f}"


def test_novelty_weighting_beats_strongest_single_frame() -> None:
    """加权合并必须超过最强单格。

    这是项目里多视角第一次赢过单视角：0.6639 vs chain 单独 0.6160。
    交叉验证（5 折，无泄漏）确认 5/5 胜、平均 +0.0479。

    注意：这个权重是从 v3 30 题学出来的，交叉验证只证明在同一分布的
    新题上有效，不证明跨分布有效。
    """
    weighted = _score({"chain": 5, "order": 1})
    single = _chain_alone()
    assert weighted > single, f"加权 {weighted:.4f} 没有超过 chain 单独 {single:.4f}"


def test_higher_weight_takes_deeper_items() -> None:
    """权重的机制必须是「推进更深」，不是「重复取同一项」。

    我第一版把权重实现成同一深度重复取，结果三列数字完全相同——
    因为预算在 depth=0 就填满了。这条用构造例子钉住正确语义。
    """
    m = GestaltMerge(
        n_cells=2,
        per_cell=(("a", ("a1", "a2", "a3")), ("b", ("b1",))),
        cell_weight=(("a", 3), ("b", 1)),
    )
    fg = list(m.foreground)
    # a 权重高，应当把 a2、a3 也带进来
    assert "a1" in fg
    assert "a2" in fg, f"高权重格子没有推进到第 2 项：{fg}"
    assert len(set(fg)) == len(fg), f"出现重复项：{fg}"
