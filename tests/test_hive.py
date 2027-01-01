"""格式塔蜂巢链路：合并规则、链条终止、日志重放、以及三条基线的对照。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from agh.eventlog import EventLog, L1Replay
from agh.hive import (
    CLOSURE_FRAME,
    FRAMES,
    HIVE_INITIAL_STATE,
    Frame,
    GestaltReading,
    HiveConfig,
    RuleWorker,
    hive_reducer,
    material_digest,
    merge_readings,
    run_hive_chain,
)
from agh.hive_cases import CASES, all_key_items, by_id
from agh.hive_experiment import (
    HiveCase,
    hive_arm,
    plain_arm,
    run_hive_experiment,
    score_reading,
    single_arm,
    union_arm,
)
from agh.hive_llm import LlmHiveWorker, ReadingError, build_reading_prompt, reading_schema
from agh.hive_rule import MechanicalWorker, extract_items


def _reading(cell: str, figure=(), ground=(), gaps=(), closure=0.5) -> GestaltReading:
    return GestaltReading(
        cell=cell,
        frame="f",
        principle="测试",
        figure=tuple(figure),
        ground=tuple(ground),
        gaps=tuple(gaps),
        closure=closure,
    )


# --------------------------------------------------------------------------
# 合并规则
# --------------------------------------------------------------------------


def test_merge_requires_at_least_one_reading() -> None:
    with pytest.raises(ValueError):
        merge_readings([])


def test_merge_flags_item_seen_as_both_figure_and_ground() -> None:
    merge = merge_readings(
        [
            _reading("a", figure=("x", "y")),
            _reading("b", figure=("y",), ground=("x",)),
        ]
    )
    assert merge.contested == ("x",)
    assert any("多义" in note for note in merge.notes)
    # 冲突项占全部项的一半，超过 contest_tau=0.34，应当判为多义
    assert merge.ambiguous is True


def test_merge_majority_figure_needs_more_than_half() -> None:
    merge = merge_readings(
        [
            _reading("a", figure=("x",)),
            _reading("b", figure=("x",)),
            _reading("c", figure=("y",)),
        ]
    )
    assert merge.agreed_figure == ("x",)
    assert "y" not in merge.agreed_figure


def test_merge_gap_quorum_uses_ceiling() -> None:
    three = [
        _reading("a", figure=("x",), gaps=("g1",)),
        _reading("b", figure=("x",), gaps=("g1",)),
        _reading("c", figure=("x",), gaps=("g2",)),
    ]
    assert merge_readings(three, gap_quorum=0.5).open_gaps == ("g1",)
    # 2/3 达到 0.5 的配额；1/3 不到
    assert merge_readings(three, gap_quorum=0.34).open_gaps == ("g1",)


def test_merge_pressure_is_zero_when_nothing_open() -> None:
    merge = merge_readings([_reading("a", figure=("x",))])
    assert merge.pressure == 0.0
    assert merge.ambiguous is False


def test_merge_is_ambiguous_when_entropy_high() -> None:
    merge = merge_readings(
        [
            _reading("a", figure=("x",)),
            _reading("b", figure=("y",)),
        ]
    )
    assert merge.ambiguous is True


# --------------------------------------------------------------------------
# 视角
# --------------------------------------------------------------------------


def test_frames_are_fixed_and_constant() -> None:
    assert len(FRAMES) == 5
    assert [f.principle for f in FRAMES] == ["邻近", "相似", "连续", "闭合", "图形/背景"]


def test_reframe_writes_previous_conflict_into_figure_hint() -> None:
    frame = FRAMES[0]
    moved = frame.reframed(round_index=2, contested=("a", "b"), gaps=("g",))
    assert moved.name.endswith("#r2")
    assert "a, b" in moved.figure_hint
    assert "g" in moved.figure_hint


def test_reframe_keeps_principle_unchanged() -> None:
    moved = FRAMES[2].reframed(round_index=1, contested=(), gaps=())
    assert moved.principle == FRAMES[2].principle
    assert moved.question == FRAMES[2].question


# --------------------------------------------------------------------------
# 链条
# --------------------------------------------------------------------------


def test_chain_rejects_empty_workers() -> None:
    with pytest.raises(ValueError):
        run_hive_chain("材料", [])


def test_chain_runs_single_round_when_gaps_and_conflicts_empty() -> None:
    worker = RuleWorker("w", lambda m, f: _reading("w", figure=("x",)))
    report = run_hive_chain("材料", [worker], frames=FRAMES[:1], cfg=HiveConfig(max_rounds=3))
    assert report.closed_reason == "gaps_closed"
    assert len(report.rounds) == 1


def test_chain_stalls_instead_of_looping_forever() -> None:
    worker = RuleWorker("w", lambda m, f: _reading("w", figure=("x", "y"), ground=("x",), gaps=("g",)))
    report = run_hive_chain(
        "材料",
        [worker],
        frames=FRAMES[:1],
        cfg=HiveConfig(max_rounds=8, converge_patience=2),
    )
    assert report.closed_reason == "stalled"
    assert len(report.rounds) <= 3


def test_chain_adds_closure_frame_after_gaps_found(tmp_path: Path) -> None:
    def reader(material: str, frame: Frame) -> GestaltReading:
        gaps = () if frame.principle == "闭合" else ("g",)
        return _reading("w", figure=("x",), gaps=gaps)

    worker = RuleWorker("w", reader)
    log = EventLog(tmp_path / "events.jsonl")
    run_hive_chain("材料", [worker], frames=FRAMES[:1], cfg=HiveConfig(max_rounds=2), log=log)
    reframes = [e for e in log.read() if e.type == "hive.reframe"]
    assert reframes
    names = [name for _, name in reframes[0].payload["frames"]]
    assert any(CLOSURE_FRAME.name.split("#")[0] in n for n in names)


def test_chain_survives_a_failing_cell(tmp_path: Path) -> None:
    def boom(material: str, frame: Frame) -> GestaltReading:
        raise RuntimeError("模型超时")

    good = RuleWorker("good", lambda m, f: _reading("good", figure=("x",)))
    report = run_hive_chain("材料", [RuleWorker("bad", boom), good], frames=FRAMES[:1], cfg=HiveConfig(max_rounds=1))
    assert report.failures
    assert "模型超时" in report.failures[0]
    assert report.reads == 1


def test_chain_with_no_successful_reading_closes_with_reason() -> None:
    def boom(material: str, frame: Frame) -> GestaltReading:
        raise RuntimeError("down")

    report = run_hive_chain("材料", [RuleWorker("b", boom)], frames=FRAMES[:1])
    assert report.closed_reason == "no_reading"
    assert report.rounds == []


# --------------------------------------------------------------------------
# 日志与重放
# --------------------------------------------------------------------------


def test_chain_log_replays_bit_exact(tmp_path: Path) -> None:
    worker = RuleWorker("w", lambda m, f: _reading("w", figure=("a", "b"), ground=("c",), gaps=("g",)))
    log = EventLog(tmp_path / "events.jsonl")
    run_hive_chain("材料", [worker], cfg=HiveConfig(max_rounds=2), log=log)
    log.verify()
    replay = L1Replay(EventLog(tmp_path / "events.jsonl"), hive_reducer, HIVE_INITIAL_STATE).run()
    assert replay.bit_exact
    assert replay.steps > 0


def test_chain_log_records_material_digest(tmp_path: Path) -> None:
    worker = RuleWorker("w", lambda m, f: _reading("w", figure=("x",)))
    log = EventLog(tmp_path / "events.jsonl")
    run_hive_chain("材料 abc", [worker], frames=FRAMES[:1], log=log)
    opened = log.read()[0]
    assert opened.type == "hive.chain.opened"
    assert opened.payload["material_sha256"] == material_digest("材料 abc")


def test_reducer_ignores_unknown_event_types() -> None:
    from agh.eventlog import LogEntry

    entry = LogEntry(seq=0, ts=0, type="something.else", payload={}, prev_hash="", hash="")
    assert hive_reducer(json.loads(json.dumps(HIVE_INITIAL_STATE)), entry) == HIVE_INITIAL_STATE


def test_reducer_aggregates_closures_per_cell() -> None:
    from agh.eventlog import LogEntry

    state = json.loads(json.dumps(HIVE_INITIAL_STATE))
    for closure in (0.2, 0.6):
        entry = LogEntry(
            seq=0,
            ts=0,
            type="hive.cell.read",
            payload={"cell": "w", "closure": closure, "n_gaps": 1},
            prev_hash="",
            hash="",
        )
        state = hive_reducer(state, entry)
    assert state["closures"]["w"] == 0.6
    assert state["reads"] == 2


# --------------------------------------------------------------------------
# 规则格子与题库
# --------------------------------------------------------------------------


def test_extract_items_keeps_identifiers_and_drops_noise() -> None:
    items = extract_items("parse_args 调用 build_parser，然后 这个 需要 处理")
    assert "parse_args" in items
    assert "build_parser" in items
    assert "这个" not in items


def test_mechanical_worker_produces_reading_for_every_frame() -> None:
    worker = MechanicalWorker()
    case = CASES[0]
    for frame in FRAMES:
        reading = worker.read(case.material, frame)
        assert reading.principle == frame.principle
        assert 0.0 <= reading.closure <= 1.0
        assert reading.figure


def test_mechanical_plain_reading_has_no_frame() -> None:
    reading = MechanicalWorker().read_plain(CASES[0].material)
    assert reading.frame == "plain"
    assert reading.figure


def test_cases_have_unique_ids_and_non_empty_keys() -> None:
    ids = [c.case_id for c in CASES]
    assert len(ids) == len(set(ids))
    for case in CASES:
        assert case.key_items
        assert case.material.strip()


def test_case_key_items_appear_literally_in_material() -> None:
    """标注项必须原样出现在材料里，否则判分就是在扣模型看不见的东西。"""
    for case in CASES:
        for item in case.key_items:
            assert item in case.material, f"{case.case_id} 的关键项 {item} 不在材料里"


def test_by_id_roundtrip_and_missing() -> None:
    assert by_id(CASES[0].case_id) is CASES[0]
    with pytest.raises(KeyError):
        by_id("nope")


def test_all_key_items_dedupes() -> None:
    items = all_key_items()
    assert len(items) == len(set(items))


# --------------------------------------------------------------------------
# 判分
# --------------------------------------------------------------------------


def test_score_full_recall_and_precision() -> None:
    case = HiveCase("t", "材料", key_items=("a", "b"))
    score = score_reading(["a", "b"], [], case)
    assert score.recall == 1.0
    assert score.precision == 1.0
    assert score.score == 1.0


def test_score_penalises_over_covering() -> None:
    case = HiveCase("t", "材料", key_items=("a",))
    score = score_reading(["a", "b", "c", "d"], [], case)
    assert score.recall == 1.0
    assert score.precision == 0.25


def test_score_misses_everything_when_figure_empty() -> None:
    case = HiveCase("t", "材料", key_items=("a",))
    score = score_reading([], [], case)
    assert score.recall == 0.0
    assert score.score == 0.0


def test_gap_hit_is_diagnostic_only() -> None:
    case = HiveCase("t", "材料", key_items=("a",), open_gaps=("清理",))
    hit = score_reading(["a"], ["谁负责清理"], case)
    miss = score_reading(["a"], [], case)
    assert hit.gap_recall == 1.0
    assert miss.gap_recall == 0.0
    assert hit.score == miss.score


# --------------------------------------------------------------------------
# 实验臂
# --------------------------------------------------------------------------


def test_experiment_rejects_empty_arms_and_cases() -> None:
    case = HiveCase("t", "材料", key_items=("a",))
    with pytest.raises(ValueError):
        run_hive_experiment([], [case])
    with pytest.raises(ValueError):
        run_hive_experiment([plain_arm("p", MechanicalWorker())], [])


def test_experiment_requires_baseline_arm_present() -> None:
    case = HiveCase("t", "材料", key_items=("a",))
    with pytest.raises(ValueError):
        run_hive_experiment([plain_arm("p", MechanicalWorker())], [case], baseline="nope")


def test_experiment_needs_two_cases_for_a_comparison() -> None:
    case = HiveCase("t", "材料 a b", key_items=("a",))
    worker = MechanicalWorker()
    report = run_hive_experiment([plain_arm("plain", worker), hive_arm("hive", worker)], [case], baseline="plain")
    assert report.comparisons == []
    assert any("样本不足" in n for n in report.notes)


def test_experiment_records_failures_without_aborting() -> None:
    class Broken:
        name = "broken"

        def read(self, material: str, frame: Frame) -> GestaltReading:
            raise RuntimeError("no model")

    case = HiveCase("t", "材料 a b", key_items=("a",))
    report = run_hive_experiment(
        [plain_arm("plain", MechanicalWorker()), hive_arm("hive", Broken())], [case], baseline="plain"
    )
    # 格子失败被链吞掉并记进 HiveChainReport.failures，实验层只拿到 0 分，不抛
    assert any(s.score == 0.0 and s.arm == "hive" for s in report.scores)


def test_plain_arm_requires_read_plain() -> None:
    class NotPlain:
        name = "np"

        def read(self, material: str, frame: Frame) -> GestaltReading:
            return _reading("np", figure=("a",))

    case = HiveCase("t", "材料 a", key_items=("a",))
    report = run_hive_experiment(
        [plain_arm("plain", MechanicalWorker()), plain_arm("bad", NotPlain())],
        [case],
        baseline="plain",
    )
    assert any("没有 read_plain" in n for n in report.notes)


# --------------------------------------------------------------------------
# 机械臂：合并规则必须胜过纯并集
# --------------------------------------------------------------------------


def test_hive_merge_beats_plain_union_on_mechanical_cases() -> None:
    """零 token 对照：格式塔合并比「所有视角拼起来」多出的是筛选，不是信息。"""
    worker = MechanicalWorker()
    report = run_hive_experiment(
        [union_arm("union", worker), hive_arm("hive", worker)],
        list(CASES),
        baseline="union",
        resamples=2_000,
    )
    assert report.means["hive"] > report.means["union"]
    assert report.comparisons
    assert report.comparisons[0].delta.mean > 0


def test_hive_beats_single_frame_on_mechanical_cases() -> None:
    worker = MechanicalWorker()
    report = run_hive_experiment(
        [single_arm("single", worker, FRAMES[0], repeats=5), hive_arm("hive", worker)],
        list(CASES),
        baseline="single",
    )
    assert report.means["hive"] > report.means["single"]
    assert report.comparisons[0].significant


# --------------------------------------------------------------------------
# LLM 适配
# --------------------------------------------------------------------------


def test_llm_prompt_contains_frame_and_material() -> None:
    prompt = build_reading_prompt("材料 X", FRAMES[2])
    assert "材料 X" in prompt
    assert FRAMES[2].principle in prompt
    assert "只输出 JSON" in prompt


def test_llm_worker_parses_valid_reading() -> None:
    payload = json.dumps(
        {
            "figure": ["a", "b"],
            "ground": ["c"],
            "gaps": ["g"],
            "closure": 0.5,
            "features": ["a-b"],
            "summary": "看着像一条链",
        }
    )
    worker = LlmHiveWorker("llm", lambda prompt: payload)
    reading = worker.read("材料 a b c g", FRAMES[0])
    assert reading.figure == ("a", "b")
    assert reading.closure == 0.5
    assert reading.cell == "llm"


def test_llm_worker_clamps_closure_into_range() -> None:
    payload = json.dumps({"figure": ["a"], "closure": 3.5})
    reading = LlmHiveWorker("llm", lambda p: payload).read("材料 a", FRAMES[0])
    assert reading.closure == 1.0


def test_llm_worker_rejects_non_array_figure() -> None:
    payload = json.dumps({"figure": "a", "closure": 0.5})
    with pytest.raises(ReadingError):
        LlmHiveWorker("llm", lambda p: payload).read("材料", FRAMES[0])


def test_llm_worker_rejects_non_numeric_closure() -> None:
    payload = json.dumps({"figure": ["a"], "closure": "很多"})
    with pytest.raises(ReadingError):
        LlmHiveWorker("llm", lambda p: payload).read("材料", FRAMES[0])


def test_llm_worker_raises_on_garbage() -> None:
    with pytest.raises(ReadingError):
        LlmHiveWorker("llm", lambda p: "我不知道").read("材料", FRAMES[0])


def test_reading_schema_shape() -> None:
    schema = reading_schema()
    assert schema["required"] == ["figure", "closure"]
    assert schema["additionalProperties"] is False


# --------------------------------------------------------------------------
# 视角消融
# --------------------------------------------------------------------------


def test_every_frame_declares_a_mode() -> None:
    from agh.hive import ABSTRACTION_FRAMES

    for frame in (*FRAMES, *ABSTRACTION_FRAMES):
        assert frame.mode
    assert len({f.mode for f in FRAMES}) == 5


def test_abstraction_frames_use_different_modes_than_gestalt() -> None:
    """两套视角集必须真的不同，否则「换视角」消融就是假的。"""
    from agh.hive import ABSTRACTION_FRAMES

    gestalt_modes = {f.mode for f in FRAMES}
    abstraction_modes = {f.mode for f in ABSTRACTION_FRAMES}
    assert not (gestalt_modes & abstraction_modes), "abstraction 复用了格式塔的计算策略，换视角消融测不出东西"


def test_rule_worker_dispatches_on_mode_not_principle() -> None:
    """规则格子只认 mode：改名不该改变输出，这是消融可成立的前提。"""
    from agh.hive_rule import MechanicalWorker

    worker = MechanicalWorker()
    case = CASES[0]
    original = FRAMES[0]
    renamed = Frame(
        name="whatever",
        principle="完全不同的名字",
        figure_hint="完全不同的提示",
        ground_hint="",
        question="",
        mode=original.mode,
    )
    a = worker.read(case.material, original)
    b = worker.read(case.material, renamed)
    assert a.figure == b.figure
    assert a.ground == b.ground


def test_shuffled_modes_permutes_but_keeps_names() -> None:
    from agh.hive_ablation import shuffled_modes

    shuffled = shuffled_modes(FRAMES)
    assert [f.name for f in shuffled] == [f.name for f in FRAMES]
    assert [f.mode for f in shuffled] != [f.mode for f in FRAMES]
    assert {f.mode for f in shuffled} == {f.mode for f in FRAMES}


def test_relabel_keeps_strategy_but_changes_wording() -> None:
    from agh.hive_ablation import relabeled

    relabelled = relabeled(FRAMES)
    assert [f.mode for f in relabelled] == [f.mode for f in FRAMES]
    assert [f.principle for f in relabelled] != [f.principle for f in FRAMES]


def test_homogeneous_replicates_one_frame() -> None:
    from agh.hive_ablation import homogeneous

    copies = homogeneous(FRAMES)
    assert len(copies) == len(FRAMES)
    assert len({f.mode for f in copies}) == 1


def test_frame_ablation_reports_layered_verdicts() -> None:
    from agh.hive_ablation import run_frame_ablation

    result = run_frame_ablation(list(CASES), resamples=1_000)
    verdicts = result.verdicts
    assert set(verdicts) == {"换视角", "多样性", "提示文本"}
    # 规则格子不读文本，这两臂必然同分——这是结论，不是巧合
    assert result.means["gestalt"] == result.means["gestalt-relabeled"]


def test_diversity_gradient_is_monotone_on_mechanical_cases() -> None:
    """相同格数下，不同策略越多分越高：多样性是连续起作用的，不是某个妙手。

    只比较**格数相同**的臂。`mix-2`/`mix-3` 是 2 格/3 格，与 5 格臂不可比——
    早期版本的断言把不同格数的臂混在一起比较，测的其实是格数而不是多样性。
    这里固定 5 格，只让「不同策略数」这一个变量动：1 → 2 → 5。
    """
    from agh.hive_ablation import run_frame_ablation

    result = run_frame_ablation(list(CASES), variants=_mix_variants_for_test(), resamples=500)
    means = result.means
    # 三臂都是 5 格，唯一变量是有几种不同策略
    assert means["mix-1x5"] < means["mix-2x5"] < means["mix-5"]


def _mix_variants_for_test():
    from agh.hive import FRAMES as F
    from agh.hive_ablation import AblationArm, homogeneous

    return [
        AblationArm("mix-5", F),
        AblationArm("mix-2x5", (F[0], F[0], F[0], F[3], F[3])),
        AblationArm("mix-1x5", homogeneous(F)),
    ]


def test_homogeneous_against_strongest_cell() -> None:
    """同视角复制用的是 proximity（最弱），可能低估异质性。

    换成最强的格子复制五份再比：差距不缩反扩（+0.1719 vs +0.1395），
    说明多样性结论不是「挑了个弱格子当对照」造成的。
    """
    from agh.hive_ablation import AblationArm, homogeneous, run_frame_ablation

    best = next(f for f in FRAMES if f.name == "similarity")
    result = run_frame_ablation(
        list(CASES),
        variants=[
            AblationArm("hetero", FRAMES),
            AblationArm("homog-best", homogeneous((best,) * 5)),
        ],
        resamples=1000,
    )
    assert result.means["hetero"] > result.means["homog-best"]


def test_default_variants_have_no_duplicate_signatures() -> None:
    """gestalt 就是「五个不同视角」，不该再出现同义的 heterogeneous 臂。

    重复臂会让同一组数字算两次、在多重比较里被重复计入，
    而 verdicts 里若还按旧名字找，就会永远返回「无数据」。
    """
    from agh.hive_ablation import _arm_signature, default_variants

    arms = default_variants()
    sigs = [_arm_signature(a) for a in arms]
    assert len(sigs) == len(set(sigs))
    assert "heterogeneous" not in [a.name for a in arms]


def test_diversity_verdict_is_not_missing() -> None:
    """多样性判定必须真的落在 gestalt vs homogeneous 上，不能悬空。"""
    from agh.hive_ablation import run_frame_ablation

    result = run_frame_ablation(list(CASES), resamples=1000)
    verdicts = result.verdicts
    assert verdicts["多样性"] != "无数据"
    assert "多样性" in verdicts["多样性"] or "无显著" in verdicts["多样性"]


def test_identical_arm_sets_are_computed_once() -> None:
    """相同视角集只跑一次：同名臂的结果必须逐位相等。"""
    from agh.hive_ablation import AblationArm, run_frame_ablation

    result = run_frame_ablation(
        list(CASES),
        variants=[
            AblationArm("a", FRAMES),
            AblationArm("b", FRAMES),
        ],
        resamples=500,
    )
    assert result.means["a"] == result.means["b"]
