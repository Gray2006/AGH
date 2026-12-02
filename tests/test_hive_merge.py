"""合并按格轮转：噪声不能靠票数赢。

背景（见 docs/gestalt-hive-merge-dilution.md）：

v2 上链视角单独 0.9125，六格合并只有 0.3937。根因是 `foreground` 把
`agreed_figure`（过半票）无条件排最前，而多数格子的实现都是数频次，
它们对噪声的判断高度一致——实测 `agreed` 共 102 项，**100% 不是关键项**。

票数是结构性的：噪声 3–4 票，关键项 1 票。所以任何按票数分配的方案
都必然失败。改成按格轮转后 hive6 到 0.5480。

这组测试锁住三件事：
1. 按格轮转确实生效（每格都能贡献）
2. 票数高的噪声不能吃满预算
3. 保留原有的「取冲突不取共识」性质
"""

from __future__ import annotations

from agh.hive import FRAMES, GestaltMerge, merge_readings
from agh.hive_cases import CASES_V2
from agh.hive_chain import chain_frame
from agh.hive_rule import MechanicalWorker


def test_every_cell_can_contribute() -> None:
    """每格至少有一项进前景——弱视角不被完全淹没。"""
    w = MechanicalWorker()
    six = [*FRAMES, chain_frame()]
    contributed_missing = 0
    for case in CASES_V2:
        m = merge_readings([w.read(case.material, f) for f in six])
        fg = set(m.foreground)
        for items in (x[1] for x in m.per_cell):
            if not items:
                continue
            # 该格第一项若不在前景里，说明它被更高票的东西挤掉了
            if items[0] not in fg:
                contributed_missing += 1
    # 允许少数例外（预算被前几轮填满时后面的格子排不进）
    assert contributed_missing < len(CASES_V2) * 2, f"{contributed_missing} 次格子被完全挤掉"


def test_high_vote_noise_does_not_fill_budget() -> None:
    """票数最高的项不能独占预算。

    这条直接对着 v2 的病灶：`agreed` 里全是噪声，票数比关键项高 3–4 倍。
    如果实现又退回「按票数排序」，噪声会立刻吃满 6 个名额。
    """
    # 构造一个合成 merge：3 个格子都报同一批噪声（高票），
    # 1 个格子报关键项（1 票）
    noise = ("噪音甲", "噪音乙", "噪音丙", "噪音丁", "噪音戊")
    keys = ("真项一", "真项二")
    m = GestaltMerge(
        n_cells=4,
        agreed_figure=noise,  # 3 票，过半
        contested=(),
        supported=keys,  # 1 票，少数派
        per_cell=(
            ("noise1", noise),
            ("noise2", noise[:3]),
            ("noise3", noise[:2]),
            ("strong", keys),
        ),
    )
    fg = m.foreground
    # 关键项必须在里面：它是唯一有分歧信号的格子报的
    assert any(k in fg for k in keys), f"少数派被高票噪声挤掉了：{fg}"
    # 噪声不能吃满全部名额
    assert not all(i in noise for i in fg), f"预算被噪声吃满：{fg}"


def test_per_cell_records_who_reported_what() -> None:
    """合并结果必须记得「是谁报的」——没有这条信息就没法按格分配名额。"""
    w = MechanicalWorker()
    six = [*FRAMES, chain_frame()]
    case = CASES_V2[0]
    m = merge_readings([w.read(case.material, f) for f in six])
    assert len(m.per_cell) == len(six)
    names = {name for name, _ in m.per_cell}
    assert "chain" in names
    # 每格的项应当和它自己的读法一致
    for name, items in m.per_cell:
        frame = next(f for f in six if f.name == name)
        assert tuple(items) == w.read(case.material, frame).figure


def test_contested_still_outranks_agreed_when_budget_tight() -> None:
    """预算紧张时，冲突项（有多义信号）应当比「多数一致」优先。"""
    m = GestaltMerge(
        n_cells=4,
        agreed_figure=("大家都同意",),
        contested=("有争议的项",),
        supported=(),
        per_cell=(
            ("a", ("有争议的项",)),
            ("b", ("大家都同意",)),
            ("c", ("大家都同意",)),
            ("d", ("大家都同意",)),
        ),
    )
    fg = m.foreground
    assert "有争议的项" in fg
    # 冲突项排在前
    assert fg.index("有争议的项") <= fg.index("大家都同意")


def test_hive6_beats_all_counting_baselines_on_v2() -> None:
    """端到端：加入链视角的蜂巢必须显著高于所有基于计数的基线。

    这条是整个 v2 工作的核心断言。如果哪天它红了，说明要么链图坏了，
    要么合并又退回了共识聚合。
    """
    from agh.hive_experiment import hive_arm, plain_arm, vote_arm
    from agh.hive_rule import MechanicalWorker

    w = MechanicalWorker()
    six = [*FRAMES, chain_frame()]
    scoring = {
        "greedy": plain_arm("greedy", w),
        "sc5": plain_arm("sc5", w, repeats=5),
        "vote": vote_arm("vote", w),
        "hive6": hive_arm("hive6", w, frames=six),
    }
    means = {k: sum(a.run(c).score for c in CASES_V2) / len(CASES_V2) for k, a in scoring.items()}
    assert means["hive6"] > 0.45, f"hive6 掉到 {means['hive6']:.4f}"
    for name in ("greedy", "sc5", "vote"):
        assert means["hive6"] > means[name] + 0.30, (
            f"hive6 {means['hive6']:.3f} 与 {name} {means[name]:.3f} 差距不够"
        )
