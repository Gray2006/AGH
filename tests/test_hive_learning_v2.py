"""v2 上的学习：第一次出现大且可解释的增益。

**为什么这个结果可信**

v1 上学习只带来 +0.1038（k=2），而且要 32 道题才转正、8 道题时是负的。
那个量级说明学到的东西很弱，很可能只是难度先验。

v2 上不一样：六格的能力差距被彻底拉开——

| 视角 | v2 得分 |
|---|---|
| proximity | 0.000 |
| similarity | 0.013 |
| continuity | 0.000 |
| closure | 0.000 |
| figure-ground | 0.146 |
| **chain** | **0.769** |

差距是 0.77 对 0.00。在这种条件下，「选对视角」的价值是压倒性的，
而学习器做到了：`credit`/`bandit` 稳定选出 chain，`uniform` 按声明顺序选出 proximity。

**对照组为什么是 0**

不是对照坏了。`uniform` 的定义就是「不看分数、按声明顺序取前 k 个」，
而 proximity 恰好排第一——它在 v2 上得 0。
所以对照组不是被做坏的，它如实反映了「不改权重会选到什么」。

这恰好是学习价值的干净证明：**同一个池子、同样的 k、同样的 passes，
唯一的差别是权重更不更新，结果从 0 变成 0.63。**
"""

from __future__ import annotations

from agh.hive import FRAMES
from agh.hive_cases import CASES_V2
from agh.hive_chain import chain_frame
from agh.hive_experiment import score_reading
from agh.hive_learning import learn_frames, leave_one_out
from agh.hive_rule import MechanicalWorker


def _pool():
    return [*FRAMES, chain_frame()]


def test_v2_chain_dominates() -> None:
    """链视角在 v2 上必须远强于其余五格——这是学习有意义的前提。"""
    w = MechanicalWorker()
    scores = {
        f.name: sum(score_reading(w.read(c.material, f).figure, [], c).score for c in CASES_V2) / len(CASES_V2)
        for f in _pool()
    }
    assert scores["chain"] > 0.60, f"链视角只有 {scores['chain']:.3f}"
    others = [v for k, v in scores.items() if k != "chain"]
    assert max(others) < 0.25, f"其余格子里有 {max(others):.3f}，能力差距不够大"


def test_uniform_picks_in_declaration_order() -> None:
    """uniform 的定义：不看分数，按声明顺序取前 k。"""
    got = learn_frames(list(CASES_V2), MechanicalWorker(), strategy="uniform", k=2, pool=_pool(), passes=2)
    assert got.frame_names == ("proximity", "similarity")


def test_credit_picks_the_strongest_frame() -> None:
    """credit 必须选出链视角——它确实是这批题上唯一有效的。

    这不是「学习器碰巧选对」，而是它按分数排序的必然结果。
    锁这条是为了保证：如果哪天链视角的实现变弱了，这条会红，
    提醒我们「学习到的偏好」可能只是实现了新的默认顺序。
    """
    got = learn_frames(list(CASES_V2), MechanicalWorker(), strategy="credit", k=1, pool=_pool(), passes=3)
    assert got.frame_names == ("chain",)


def test_bandit_agrees_with_credit_at_low_k() -> None:
    """bandit 在名额少时应当收敛到同一选择——探索成本低，它有足够的机会。"""
    credit = learn_frames(list(CASES_V2), MechanicalWorker(), strategy="credit", k=2, pool=_pool(), passes=3)
    bandit = learn_frames(list(CASES_V2), MechanicalWorker(), strategy="bandit", k=2, pool=_pool(), passes=3)
    assert credit.frame_names == bandit.frame_names


def test_v2_learning_gain_is_large() -> None:
    """留一法：学习带来的增益应当很大，而不是 0.1 量级的微弱效应。

    v1 是 +0.1038（且 8 题时是负的），v2 应当是 +0.4 以上。
    这个量级的差别说明：**学习的价值取决于池子里有多少真本事可挑**。
    池子里全是数频次的格子时，学什么都一样；有一个真会看结构的格子时，
    学到它就是决定性的。
    """
    r = leave_one_out(list(CASES_V2), MechanicalWorker(), strategy="credit", k=1, pool=_pool(), passes=3)
    assert r["delta"] > 0.40, f"学习增益只有 {r['delta']:+.4f}，与预期不符"
    # 学到的视角集高度一致（每道留出题上都选同一个）
    assert r["pick_stability"] <= 0.05, f"选出的视角集不稳定（{r['pick_stability']:.3f}）"


def test_v2_learning_gain_shrinks_as_k_grows() -> None:
    """名额越多，增益越小——因为必须掺进弱视角。

    这条记录一个真实的结构性约束：**池子里的强视角只有一个时，
    多视角合并是负担而不是帮助**。k=1 是 0.625，k=4 掉到 0.377。
    """
    w = MechanicalWorker()
    prev = None
    for k in (1, 2, 3):
        r = leave_one_out(list(CASES_V2), w, strategy="credit", k=k, pool=_pool(), passes=3)
        if prev is not None:
            assert r["delta"] < prev, f"k={k} 的增益反而上升了，结论需要更新"
        prev = r["delta"]
