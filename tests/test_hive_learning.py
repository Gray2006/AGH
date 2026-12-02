"""视角可学：机制必须对，结论必须诚实。

这里分两类测试：

1. **机制正确性**——学习器本身有没有 bug。用人工构造的、优劣明确的场景验证，
   不能拿真实题目的噪声当作「学习无效」的借口。
2. **结论的诚实性**——留一法测出来的是负结果，就必须把负结果锁进测试，
   防止以后有人「调参调到好看」却不知道原来的结论是什么。
"""

from __future__ import annotations

import pytest

from agh.hive import FRAMES, Frame
from agh.hive_cases import CASES
from agh.hive_learning import (
    STRATEGIES,
    FrameCredit,
    FrameLearner,
    learn_frames,
    leave_one_out,
    select_frames,
)


def _frame(name: str, mode: str = "closure") -> Frame:
    return Frame(name=name, principle=name, figure_hint="", ground_hint="", question="", mode=mode)


# --------------------------------------------------------------------------
# 机制正确性
# --------------------------------------------------------------------------


def test_credit_ranks_high_scorer_first() -> None:
    good, bad = _frame("good"), _frame("bad", "proximity")
    learner = FrameLearner(strategy="credit")
    for _ in range(5):
        learner.observe(good, 0.9)
        learner.observe(bad, 0.1)
    assert [f.name for f in learner.rank([bad, good])] == ["good", "bad"]


def test_uniform_ignores_scores() -> None:
    """uniform 是对照组：它必须完全无视战绩，否则对照就失效。"""
    a, b = _frame("a"), _frame("b", "proximity")
    learner = FrameLearner(strategy="uniform")
    for _ in range(10):
        learner.observe(a, 1.0)
        learner.observe(b, 0.0)
    assert [f.name for f in learner.rank([a, b])] == ["a", "b"]


def test_unexplored_frame_gets_neutral_weight() -> None:
    """没试过的视角给中性值，不能是 0——否则它永远拿不到机会。"""
    learner = FrameLearner(strategy="credit")
    assert learner.weight(_frame("fresh")) == 0.5


def test_bandit_prefers_under_explored_frame() -> None:
    """UCB 的探索项：试得少的视角权重更高，防止早期运气好就霸占名额。"""
    tried, fresh = _frame("tried"), _frame("fresh", "proximity")
    learner = FrameLearner(strategy="bandit", explore=1.0)
    for _ in range(20):
        learner.observe(tried, 0.5)
    learner.observe(fresh, 0.5)
    assert learner.weight(fresh) > learner.weight(tried)


def test_learning_is_reproducible() -> None:
    """带随机性的学习器在 8 道题上无法区分「学到」与「噪声」。"""
    a = learn_frames(list(CASES), _worker(), strategy="credit", k=4, passes=2)
    b = learn_frames(list(CASES), _worker(), strategy="credit", k=4, passes=2)
    assert a.frame_names == b.frame_names


def test_unknown_strategy_rejected() -> None:
    with pytest.raises(ValueError, match="未知策略"):
        FrameLearner(strategy="auto")


def test_select_frames_validates_k() -> None:
    learner = FrameLearner()
    with pytest.raises(ValueError, match="至少是 1"):
        select_frames(learner, list(FRAMES), 0)
    # k 大于池子大小不报错，返回全部
    assert len(select_frames(learner, list(FRAMES), 99)) == len(FRAMES)


def test_frame_credit_mean_safe_on_zero_tries() -> None:
    assert FrameCredit("x").mean == 0.0


def test_strategies_are_declared() -> None:
    assert STRATEGIES == ("uniform", "credit", "bandit")


def _worker():
    from agh.hive_rule import MechanicalWorker

    return MechanicalWorker()


# --------------------------------------------------------------------------
# 结论的诚实性（负结果要锁住）
# --------------------------------------------------------------------------


def test_learning_converges_to_the_best_pair() -> None:
    """k=2 时全量学习稳定选出一对视角，且包含最强单视角。

    这条说明**信号存在**：学习器不是瞎选。
    如果哪天这条红了，要么学习器坏了，要么视角实现变了。
    """
    got = learn_frames(list(CASES), _worker(), strategy="credit", k=2, passes=4)
    assert len(got.frame_names) == 2
    # 32 题上稳定选到 figure-ground（最强单视角）加另一个
    assert "figure-ground" in got.frame_names


def test_learning_generalises_at_k2() -> None:
    """留一法：k=2 时学习**有**泛化增益。

    这是本项目第一个站得住的「技能获取」证据，但成立条件很窄，必须写清楚：

    - **只在小视角集时成立**。k=2 是 +0.1038，k=3 反而是 −0.0192。
      名额越少，「选对视角」的收益越大；名额一多，随便选几个都差不多。
    - **依赖题库规模**。8 道题时 k=2 也是负的（−0.0274），32 道题才转正。
      8 题上的结论是过拟合，不能引用。

    所以正确表述是「在受限预算下，学习比等权分配更会挑视角」，
    不是「学习让蜂巢变强了」。
    """
    r = leave_one_out(list(CASES), _worker(), strategy="credit", k=2, passes=3)
    assert r["delta"] > 0, f"k=2 的泛化增益消失了（{r['delta']:+.4f}），需要重新评估"
    # 留出题上选出的视角集高度一致：学到的是稳定偏好，不是逐题过拟合
    assert r["pick_stability"] < 0.2


def test_learning_does_not_help_at_k3() -> None:
    """反向证据同样要锁住：k=3 时学习没有帮助。

    只报好消息等于自欺。这条测试的存在是为了防止有人把
    「k=2 有效」外推成「学习总是有效」。
    """
    r = leave_one_out(list(CASES), _worker(), strategy="credit", k=3, passes=3)
    assert r["delta"] <= 0.05, f"k=3 出现了意外增益（{r['delta']:+.4f}），结论需要更新"


def test_single_frame_ceiling_and_variance() -> None:
    """最强单视角均值也不高，但它在个别题上很强——这种高方差正是要多视角。

    扩到 32 题后，figure-ground 最好的题到 0.60、similarity 到 0.667，
    但两者均值只有 0.34 / 0.17。也就是说它们**有时很好、有时很差**，
    这正是「不能只挑一个最强视角」的证据。
    """
    from agh.hive_experiment import score_reading
    from agh.hive_rule import MechanicalWorker

    w = MechanicalWorker()
    rows = {f.name: [score_reading(w.read(c.material, f).figure, [], c).score for c in CASES] for f in FRAMES}
    means = {k: sum(v) / len(v) for k, v in rows.items()}
    best = max(means, key=lambda k: means[k])
    assert means[best] < 0.5, f"单视角均值已到 {means[best]:.2f}，学习的前提变了"
    assert max(rows[best]) >= 0.55, "找不到「单视角个别题很强」的证据了"
