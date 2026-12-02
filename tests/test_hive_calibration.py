"""仪器校准的测试：这些测试守的是「不要再用 ρ 说话」这条结论。"""

from __future__ import annotations

import itertools
import random

import pytest

from agh.hive_calibration import (
    check_recovery,
    instrument_report,
    make_correlated_scores,
    sample_size_curve,
    true_difficulty,
)

# --------------------------------------------------------------------------
# 生成器本身的正确性（这两条是踩坑改出来的）
# --------------------------------------------------------------------------


def test_generator_shares_common_factor_across_frames() -> None:
    """common 必须跨视角共享，否则注入任何 ρ 都估回 0。"""
    rng = random.Random(0)
    matrix = make_correlated_scores(0.9, 60, 5, rng, difficulty=[0.0] * 60)
    # 两个视角的形状应当高度相似
    from agh.hive_rigor import pearson

    rho = pearson(matrix[0], matrix[1])
    assert rho is not None
    assert rho > 0.7


def test_generator_respects_external_difficulty() -> None:
    """外部难度必须真的被用进去：给常难度时视角间相关应显著上升。"""
    from agh.hive_rigor import pearson

    rng = random.Random(0)
    flat = make_correlated_scores(0.0, 60, 5, rng, difficulty=[0.0] * 60)
    rng2 = random.Random(0)
    steep = make_correlated_scores(0.0, 60, 5, rng2, difficulty=[i * 0.1 for i in range(60)])
    rho_flat = pearson(flat[0], flat[1])
    rho_steep = pearson(steep[0], steep[1])
    assert rho_flat is not None and rho_steep is not None
    assert rho_steep > rho_flat + 0.3


def test_generator_rejects_rho_out_of_range() -> None:
    rng = random.Random(0)
    with pytest.raises(ValueError):
        make_correlated_scores(1.0, 10, 3, rng)


def test_generator_rejects_wrong_difficulty_length() -> None:
    rng = random.Random(0)
    with pytest.raises(ValueError):
        make_correlated_scores(0.3, 10, 3, rng, difficulty=[0.0] * 5)


def test_true_difficulty_is_generated_outside_scores() -> None:
    """难度标签必须能独立生成：这是「不可由分数反推」的机制保证。"""
    rng = random.Random(0)
    diff = true_difficulty(50, rng)
    assert len(diff) == 50
    assert len(set(diff)) > 40


# --------------------------------------------------------------------------
# 核心结论：估计量不可用
# --------------------------------------------------------------------------


def test_instrument_is_not_usable_with_difficulty_present() -> None:
    """即便 40 题、重复 120 次，注入 ρ=0 也会被估成约 0.6。

    这条测试存在的意义：防止有人把 ρ 数字当真。仪器不过关，数字无意义。
    """
    report = instrument_report(seed=0)
    assert report["usable"] is False
    assert report["max_abs_bias"] > 0.3
    zero = report["recovery"][0]
    assert zero["target_rho"] == 0.0
    assert zero["recovered_mean"] > 0.4


def test_bias_shrinks_as_injected_rho_grows() -> None:
    """偏差随注入值单调收缩：典型的「被共同因子主导」，不是随机误差。"""
    report = instrument_report(seed=0)
    biases = [abs(r["bias"]) for r in report["recovery"]]
    assert all(a > b for a, b in itertools.pairwise(biases))


def test_instrument_note_says_stop_using_rho() -> None:
    text = instrument_report(seed=0)["note"]
    assert "不可用" in text
    assert "不要再引用" in text or "到此为止" in text


# --------------------------------------------------------------------------
# 为什么错：居中会钉死相关
# --------------------------------------------------------------------------


def test_centering_on_cross_frame_mean_pins_rho() -> None:
    """按题目减去跨视角均值，会让任意两视角相关恒等于 -1/(k-1)。

    k=5 时等于 -0.25。这是数学必然，不是数据性质。
    上一轮把它当成「去掉难度混杂」，是错的。
    """
    from agh.hive_calibration import _mean_pairwise_rho

    rng = random.Random(1)
    for _ in range(5):
        matrix = make_correlated_scores(0.5, 40, 5, rng)
        # 用跨视角均值当「难度」是错的用法
        proxy = [sum(matrix[f][i] for f in range(5)) / 5 for i in range(40)]
        rho = _mean_pairwise_rho(matrix, center=True, difficulty=proxy)
        assert rho is not None
        assert rho == pytest.approx(-0.25, abs=0.01)


def test_centering_is_disabled_without_external_labels() -> None:
    """没有外部标签时 center 不生效，避免误用代理变量。"""
    from agh.hive_calibration import _mean_pairwise_rho

    rng = random.Random(2)
    matrix = make_correlated_scores(0.5, 40, 5, rng)
    with_flag = _mean_pairwise_rho(matrix, center=True, difficulty=None)
    without = _mean_pairwise_rho(matrix, center=False, difficulty=None)
    assert with_flag == without


# --------------------------------------------------------------------------
# 所需题数（副作用结论）
# --------------------------------------------------------------------------


def test_sample_size_curve_is_monotone_in_sd() -> None:
    """题越多，ρ 估计的 sd 越小（大样本下应成立）。"""
    report = sample_size_curve(candidate_n=(8, 20, 40, 80), n_trials=80, seed=0)
    sds = [row["sd"] for row in report.curve if row.get("sd") is not None]
    assert len(sds) >= 3
    assert sds[-1] < sds[0]


def test_sample_size_reports_required_n() -> None:
    report = sample_size_curve(candidate_n=(8, 20, 40, 80), n_trials=80, seed=0)
    assert report.required is not None
    assert "sd" in report.verdict


def test_check_recovery_returns_finite_numbers() -> None:
    rep = check_recovery(0.4, n_cases=30, n_trials=60, seed=0)
    assert rep.n_trials > 0
    assert rep.recovered_sd >= 0


def test_no_sample_size_when_instrument_unusable() -> None:
    """仪器不可用时不该给「需要多少题」——那个数字只对正确的量有意义。

    之前无条件跑曲线，会算出一个误导性的「约 8 题就够」。
    """
    report = instrument_report(seed=0)
    assert report["usable"] is False
    assert report["sample_size"] is None
    assert "不再给" in report["note"]
