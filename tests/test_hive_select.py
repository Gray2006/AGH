"""无标签视角筛选的测试。

核心要锁住的是**机制方向**：重合度高 = 该被剔除。
这条方向在项目里被搞错过一次（用共识度），所以要有测试钉住。
"""

from __future__ import annotations

from agh.cases_v3 import CASES_V3
from agh.hive import FRAMES, Frame, merge_readings
from agh.hive_chain import chain_frame
from agh.hive_experiment import score_reading
from agh.hive_rule import MechanicalWorker
from agh.hive_select import (
    cell_weights,
    is_close_call,
    jaccard,
    novelty_report,
    overlap_scores,
    select_by_novelty,
)


def _readings_of_v3() -> tuple[list[dict[str, set[str]]], list[Frame]]:
    w = MechanicalWorker()
    order = Frame(name="order", principle="次序", figure_hint="x", ground_hint="y", question="z", mode="order")
    frames = [*FRAMES, chain_frame(), order]
    per_case = [{f.name: set(w.read(c.material, f).figure) for f in frames} for c in CASES_V3]
    return per_case, frames


def test_jaccard_basics() -> None:
    assert jaccard(set(), set()) == 0.0
    assert jaccard({"a"}, {"a"}) == 1.0
    assert jaccard({"a"}, {"b"}) == 0.0
    assert jaccard({"a", "b"}, {"b", "c"}) == 1 / 3


def test_overlap_scores_sorted_ascending() -> None:
    """返回值必须按重合度升序——调用方直接取前 k 个。"""
    readings = [
        {"a": {"x"}, "b": {"x"}, "c": {"y"}},
        {"a": {"p"}, "b": {"p"}, "c": {"q"}},
    ]
    scores = overlap_scores(readings)
    js = [s.mean_jaccard for s in scores]
    assert js == sorted(js), f"没有按升序排列：{js}"
    # a 与 b 完全重合，c 与它们不重合 -> c 的平均重合最低
    assert scores[0].name == "c"


def test_identical_frames_have_full_overlap() -> None:
    """两个输出完全一样的格子，重合度必须是 1.0。

    `continuity` 和 `closure` 在 v3 上的 Jaccard 是 0.814——
    它们本质上是同一个坏视角装了两次。这条测试把这个现象钉住。
    """
    readings = [{"a": {"x", "y"}, "b": {"x", "y"}}]
    scores = overlap_scores(readings)
    assert all(abs(s.mean_jaccard - 1.0) < 1e-9 for s in scores)


def test_select_drops_silent_frames() -> None:
    """从没报过项的格子应当被剔除——它不新异，只是无信息。"""
    readings = [{"a": {"x"}, "b": set(), "c": {"y"}}]
    picked = select_by_novelty(readings, k=2)
    assert "b" not in picked, f"空格子不该被选中：{picked}"


def test_select_respects_k() -> None:
    readings = [{"a": {"x"}, "b": {"y"}, "c": {"z"}}]
    assert len(select_by_novelty(readings, k=1)) == 1
    assert len(select_by_novelty(readings, k=2)) == 2
    assert len(select_by_novelty(readings, k=10)) == 3, "k 超了应当返回全部"


def test_chain_is_the_least_overlapping_on_v3() -> None:
    """chain 必须是平均重合度最低的格子。

    实测 chain 的 Jaccard 是 0.074，七个格子里最低；它的 F1 是 0.616，最高。
    如果这条不成立，说明「重合度低 = 新异」的判断在题库上不成立。
    """
    readings, _frames = _readings_of_v3()
    scores = overlap_scores(readings)
    least = scores[0]
    assert least.name == "chain", f"最独特的不是 chain 而是 {least.name}（{least.mean_jaccard:.3f}）"


def test_closure_or_continuity_is_most_redundant() -> None:
    """最冗余的必须是 closure 或 continuity 之一。

    实测：closure 0.221 / continuity 0.197，两者 Jaccard 互相 0.814。
    它们几乎是同一个格子的两次运行。
    """
    readings, _frames = _readings_of_v3()
    scores = overlap_scores(readings)
    most = scores[-1]
    assert most.name in {"closure", "continuity"}, f"最冗余的是 {most.name}（{most.mean_jaccard:.3f}）"


def test_novelty_signal_beats_declaration_order() -> None:
    """按新异度选出的前 2 个，必须明显好于按声明顺序取前 2 个。

    实测：低重合优先 0.5574 vs 按声明顺序 0.1435。
    这是这个机制存在的理由——声明顺序毫无信息量。
    """
    w = MechanicalWorker()
    readings, frames = _readings_of_v3()
    by_name = {f.name: f for f in frames}

    def score(fs) -> float:
        total = 0.0
        for case in CASES_V3:
            m = merge_readings([w.read(case.material, f) for f in fs])
            total += score_reading(list(m.foreground), [], case).score
        return total / len(CASES_V3)

    picked = select_by_novelty(readings, k=2)
    decl = [f.name for f in frames][:2]

    nov = score([by_name[n] for n in picked])
    dec = score([by_name[n] for n in decl])
    assert nov > dec + 0.20, f"新异度选择 {nov:.3f} 没有明显好过声明顺序 {dec:.3f}"


def test_novelty_selection_finds_that_one_frame_suffices() -> None:
    """k=1 时选出的那一个，必须好于「全都能用」。

    实测：chain 单独 0.4968 > 七格 0.3323。
    这是最有价值的结论——机制自己会说「只留一个就够」。
    如果这条不成立，说明加视角在这个题库上是有收益的，
    那么多视角失败的判断就要重新审视。
    """
    w = MechanicalWorker()
    readings, frames = _readings_of_v3()
    by_name = {f.name: f for f in frames}

    def score(fs) -> float:
        total = 0.0
        for case in CASES_V3:
            m = merge_readings([w.read(case.material, f) for f in fs])
            total += score_reading(list(m.foreground), [], case).score
        return total / len(CASES_V3)

    one = select_by_novelty(readings, k=1)[0]
    one_score = score([by_name[one]])
    all_score = score(frames)
    assert one_score > all_score, f"单格 {one} {one_score:.3f} 没有好过七格 {all_score:.3f}"


def test_novelty_report_is_human_readable() -> None:
    readings, _frames = _readings_of_v3()
    text = novelty_report(readings)
    assert "最独特" in text and "最冗余" in text
    assert "chain" in text


def test_is_close_call_detects_near_tie() -> None:
    """两个视角的重合度接近时，必须报告「不可信」。

    实测：order 0.097 与 proximity 0.118 只差 0.021，
    bootstrap 里这两者会互相顶替，导致 35% 的情况下第 2 名选错。
    信号分不出差距时，应当提示使用者多保留几个，而不是自信地取第一。
    """
    # chain 报 1 项、order 报 1 项且不重合 -> 两者 Jaccard 都是 0，差 0
    near = [{"a": {"x"}, "b": {"y"}}]
    assert is_close_call(near, k=1) is True

    # 差距明显：a 与 b 完全重合（J=1），c 完全独立（J=0）
    apart = [{"a": {"x"}, "b": {"x"}, "c": {"y", "z"}}]
    scores = overlap_scores(apart)
    assert scores[0].mean_jaccard < scores[-1].mean_jaccard
    # 最大的那个与第二大的差距如果够大，就不算 close call
    # a 与 b 重合 -> 两者 J 都是 0.5；c 与它们不重合 -> 0
    # 排序后 c(0) < a(0.5) == b(0.5)，k=1 处差距 0.5 > 0.03
    assert is_close_call(apart, k=1) is False


def test_is_close_call_on_v3_k1_is_close() -> None:
    """v3 上 k=1 就是 close call（chain 0.074 vs order 0.097，差 0.023）。

    这是实际数据的如实反映：最强与次强只差 0.023，
    所以「只留一个」这个决策本身是脆弱的。
    """
    readings, _frames = _readings_of_v3()
    assert is_close_call(readings, k=1) is True


def test_cell_weights_ranked_by_novelty() -> None:
    """权重必须与重合度反向：越独特权重越高。"""
    readings, _frames = _readings_of_v3()
    w = cell_weights(readings)
    # chain 最独特（Jaccard 0.074），应当拿到最高权重
    assert w["chain"] == max(w.values()), f"chain 没拿到最高权重：{w}"
    # closure 最冗余（0.221），应当拿到最低权重
    assert w["closure"] == min(w.values()), f"closure 没拿到最低权重：{w}"


def test_cell_weights_single_or_symmetric_is_all_one() -> None:
    """只有一格、或各格重合度相同（两格时 Jaccard 对称）时，权重必须全 1。

    两格配置下 chain 与 order 的互相重合度当然相同，无法区分谁更独特，
    这时不该硬造出差别——否则是在噪声上做决策。
    """
    assert cell_weights([{"a": {"x"}}]) == {"a": 1}
    assert cell_weights([{"a": {"x"}, "b": {"y"}}]) == {"a": 1, "b": 1}


def test_learn_budget_does_not_grow_with_cell_count() -> None:
    """预算不能随格子数膨胀。

    实测（v3 30 题）b=4 在 2/3/4/6/7 格配置下都是最优。
    原公式 `min(max(n,4), 2n)` 会给七格 7 项，多出的名额被低权重弱视角填，
    报的是噪声（gx-01 上多报 `目录结构改`、`链路上依次`）。
    """
    from agh.hive_select import learn_budget

    readings, _frames = _readings_of_v3()
    all_names = list(readings[0].keys())
    budgets = []
    for n in (2, 3, 4, 6, 7):
        members = all_names[:n]
        sub = [{k: v for k, v in d.items() if k in members} for d in readings]
        budgets.append(learn_budget(sub))
    assert all(b == 4 for b in budgets), f"预算随格子数变化了：{budgets}"
