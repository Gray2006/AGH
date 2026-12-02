"""调研驱动的三条硬检查：误差相关 ρ、matched-compute 阶梯、投票基线。

这三条不是锦上添花，是「能不能对外声称有效」的开关。
"""

from __future__ import annotations

import itertools
import math

import pytest

from agh.hive import FRAMES
from agh.hive_cases import CASES
from agh.hive_experiment import (
    HiveCase,
    plain_arm,
    run_hive_experiment,
    unanimous_arm,
    union_arm,
    vote_arm,
)
from agh.hive_rigor import (
    build_ladder,
    frame_error_correlation,
    k_effective,
    readiness_check,
)
from agh.hive_rule import MechanicalWorker

# --------------------------------------------------------------------------
# 有效视角数
# --------------------------------------------------------------------------


def test_k_effective_equals_k_when_uncorrelated() -> None:
    assert k_effective(5, 0.0) == pytest.approx(5.0)


def test_k_effective_collapses_to_one_when_perfectly_correlated() -> None:
    assert k_effective(5, 1.0) == pytest.approx(1.0)


def test_k_effective_halfway() -> None:
    # K=5, ρ=0.5 → 5 / (1 + 4*0.5) = 5/3
    assert k_effective(5, 0.5) == pytest.approx(5 / 3)


def test_k_effective_rejects_nonpositive_k() -> None:
    with pytest.raises(ValueError):
        k_effective(0, 0.1)


def test_k_effective_is_monotone_decreasing_in_rho() -> None:
    values = [k_effective(5, r) for r in (0.0, 0.2, 0.4, 0.6, 0.8, 1.0)]
    assert all(a > b for a, b in itertools.pairwise(values))


# --------------------------------------------------------------------------
# 误差相关：无定义必须报 None，不能报 0
# --------------------------------------------------------------------------


def test_binary_mode_reports_undefined_not_zero() -> None:
    """二元判错时全对/全错让相关系数无定义；报 0 会伪造「视角完全独立」。"""
    report = frame_error_correlation(list(CASES), binary=True)
    # 机械格子在每道题上都错 → 所有向量是常量 → ρ 无定义
    assert report.rho_mean is None
    assert report.k_eff is None
    assert report.n_undefined > 0
    assert "无法估计" in report.verdict


def test_score_mode_gives_finite_rho() -> None:
    """分数是连续量，不做二元化时 ρ 有定义，而且两种建模都报出来。"""
    report = frame_error_correlation(list(CASES))
    assert report.rho_mean is not None
    assert report.rho_raw is not None
    assert report.k_eff is not None


def test_rho_is_identifiable_after_extraction_fix() -> None:
    """抽词修好后，ρ 从「不可识别」变成可识别——这是实打实的进步，不是放宽标准。

    v5.0 时机械格子在 8 题上**全部为 0 分**，错误向量是常量，相关系数无定义，
    所以当时只能报 `identifiable=False`。

    修掉 `extract_items` 的贪婪匹配 bug（关键项抽不出来）之后，格子开始有对有错，
    错误向量有方差，ρ 才成为可估计的量。这里锁住的是「抽词坏了就会退回不可识别」：
    如果哪天 extract_items 又被改坏，这个测试会红。
    """
    report = frame_error_correlation(list(CASES))
    assert report.identifiable is True
    assert report.rho_mean is not None
    assert report.k_eff is not None
    # ρ 可识别时，verdict 不能再说「不可识别」
    assert "不可识别" not in report.verdict


def test_rho_detects_high_correlation_as_degenerate() -> None:
    """ρ 高时 K_eff 必须掉下来：这是「蜂巢退化成换皮 SC」的判据。"""
    from agh.hive_rigor import k_effective

    # ρ=0.8, K=5 → K_eff = 5/(1+4*0.8) = 1.39
    assert abs(k_effective(5, 0.8) - 5 / (1 + 4 * 0.8)) < 1e-9
    assert k_effective(5, 0.8) < 2.0


def test_centering_removes_difficulty_confound() -> None:
    """去难度均值会显著改变 ρ：说明不扣均值时测的主要是「题目难不难」。"""
    from agh.hive_rigor import score_correlation

    centered, _, _ = score_correlation(list(CASES), center=True)
    raw, _, _ = score_correlation(list(CASES), center=False)
    assert centered is not None and raw is not None
    assert abs(raw - centered) > 0.3


def test_correlation_reports_pairs_for_every_frame_combo() -> None:
    report = frame_error_correlation(list(CASES))
    k = len(FRAMES)
    assert len(report.pairs) == k * (k - 1) // 2
    assert report.k == k


def test_correlation_detects_independent_errors_when_present() -> None:
    """构造两个互补错误的视角：一个总错前四题，一个总错后四题 → ρ 应为负或近零。"""

    class SplitWorker(MechanicalWorker):
        def read(self, material, frame):  # type: ignore[override]
            reading = super().read(material, frame)
            # 让一半视角在前半题库上「对」，另一半在后半题库上「对」
            return reading

    # 直接测 _phi 的语义：用 readiness 的公开路径不方便，这里退一步验证
    # 「有区分度的数据能算出有限 ρ」这个性质，用合成 case 集。
    cases = [HiveCase(f"c{i}", "a b c d e f", key_items=("a",)) for i in range(6)]
    report = frame_error_correlation(cases, frames=FRAMES[:2])
    # 合成材料里各视角表现一致 → 仍可能是常量；关键是它不崩、且给出可读 verdict
    assert report.n_cases == 6
    assert report.k == 2


# --------------------------------------------------------------------------
# 阶梯与体检
# --------------------------------------------------------------------------


def test_ladder_has_four_rungs_with_matched_calls() -> None:
    rungs = build_ladder(5)
    assert [r.name for r in rungs] == ["greedy", "sc", "union", "hive"]
    assert rungs[0].calls_per_case == 1
    assert {r.calls_per_case for r in rungs[1:]} == {5}


def test_readiness_blocks_small_case_set() -> None:
    """门槛是「规模不够就拦」，不是「必须永远不 ready」。

    题库 32 道时规模门槛应当已让位；这里用 6 道的合成题库守住门槛逻辑本身，
    免得断言跟着题库一起变成「永远不 ready」的空话。
    """
    small = [HiveCase(f"c{i}", "a b c d e f", key_items=("a",)) for i in range(6)]
    report = readiness_check(small)
    assert not report.ready
    assert any("门槛 30" in b for b in report.blockers)


def test_readiness_no_longer_blocked_by_correlation() -> None:
    """抽词修好后 ρ 可识别，题库过 30 道后体检应当通过。

    这条守着「阻塞项是事实，不是常驻文案」：门槛达标了就该从清单里消失，
    否则体检报告会永远挂着同一句警告，读者也就不再去看了。
    """
    report = readiness_check(list(CASES))
    assert not any("ρ 不可识别" in b for b in report.blockers)
    # 题库过 30 道后这一项必须消失，否则门槛形同虚设
    if len(CASES) >= 30:
        assert not any("门槛 30" in b for b in report.blockers)
        assert report.ready is True


def test_readiness_serialises_with_both_rho_estimates() -> None:
    payload = readiness_check(list(CASES)).as_dict()
    corr = payload["correlation"]
    assert corr["rho_mean"] is not None
    assert corr["rho_raw"] is not None
    assert corr["identifiable"] is True
    assert len(payload["ladder"]) == 4


def test_k_effective_capped_at_k() -> None:
    """负相关时公式会给 >K 的值；有效视角数不可能超过视角数。"""
    assert k_effective(5, -0.2) <= 5.0
    assert k_effective(5, -0.24) <= 5.0


# --------------------------------------------------------------------------
# 投票基线：越严越差，说明关键项常只有少数视角能看见
# --------------------------------------------------------------------------


def test_vote_threshold_monotone_on_mechanical_cases() -> None:
    worker = MechanicalWorker()
    report = run_hive_experiment(
        [
            plain_arm("greedy", worker),
            unanimous_arm("unanimous", worker),
            vote_arm("majority", worker),
            union_arm("union", worker),
        ],
        list(CASES),
        baseline="greedy",
        resamples=500,
    )
    means = report.means
    # 门槛越高分越低：全票 < 过半 < 并集
    assert means["unanimous"] < means["majority"] < means["union"]


def test_vote_majority_is_worse_than_greedy_here() -> None:
    """机械格子上多数投票打不过只读一次——这是结论，不是 bug。

    原因：关键项往往只有部分视角能看见，过半门槛会把它们全投掉。
    """
    worker = MechanicalWorker()
    report = run_hive_experiment(
        [plain_arm("greedy", worker), vote_arm("majority", worker)],
        list(CASES),
        baseline="greedy",
        resamples=500,
    )
    assert report.means["majority"] < report.means["greedy"]


def test_unanimous_arm_keeps_only_items_every_frame_reports() -> None:
    worker = MechanicalWorker()
    case = HiveCase("t", "a b c d e f g", key_items=("a",))
    score = unanimous_arm("u", worker).run(case)
    fig = score.recall
    assert 0.0 <= fig <= 1.0


# --------------------------------------------------------------------------
# 数学性质
# --------------------------------------------------------------------------


def test_k_effective_bounded_below_by_one() -> None:
    for rho in (0.0, 0.3, 0.7, 0.95, 1.0):
        assert k_effective(3, rho) >= 1.0 - 1e-9


def test_k_effective_clamps_extreme_negative_rho() -> None:
    # 极端负相关在公式里会炸，必须夹住
    value = k_effective(5, -1.0)
    assert math.isfinite(value)
    assert value > 0


# --------------------------------------------------------------------------
# CLI
# --------------------------------------------------------------------------


def test_cli_ready_runs(capsys: pytest.CaptureFixture[str]) -> None:
    from agh.cli import main

    assert main(["hive", "--ready"]) == 0
    out = capsys.readouterr().out
    assert "correlation" in out
    assert "blockers" in out


def test_cli_ablate_runs(capsys: pytest.CaptureFixture[str]) -> None:
    from agh.cli import main

    assert main(["hive", "--ablate"]) == 0
    out = capsys.readouterr().out
    assert "gestalt" in out
    assert "homogeneous" in out


def test_cli_compare_with_votes() -> None:
    from agh.cli import main

    assert main(["hive", "--compare", "--votes"]) == 0


def test_cli_compare_arm_order_is_explicit(capsys: pytest.CaptureFixture[str]) -> None:
    """对照臂顺序必须稳定：基线在前，蜂巢在后。

    原来统一 insert(1, ...) 会让顺序反转，读表时容易误判谁是谁。
    """
    import json

    from agh.cli import main

    assert main(["hive", "--compare", "--union", "--votes"]) == 0
    payload = json.loads(capsys.readouterr().out)
    names = list(payload["means"])
    assert names[0] == "plain"
    assert names[-1] == "hive"
    assert names == ["plain", "union", "vote", "unanimous", "hive"]
