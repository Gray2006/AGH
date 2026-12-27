from __future__ import annotations

import json

import pytest

from agh.eventlog import EventLog, L1Replay
from agh.hive import FRAMES, HIVE_INITIAL_STATE, GestaltReading, HiveConfig, RuleWorker, hive_reducer, run_hive_chain
from agh.hive_adaptive import AdaptiveHiveConfig, run_adaptive_hive
from agh.hive_llm import LlmHiveWorker, ReadingError


def _read(frame, *, figure=("alpha",), ground=(), gaps=(), closure=0.9):
    return GestaltReading("w", frame.name, frame.principle, figure=figure, ground=ground, gaps=gaps, closure=closure)


def _failure(*_args):
    raise RuntimeError("test worker unavailable")


def test_failed_attempts_are_not_convergence_and_remain_audited(tmp_path):
    log = EventLog(tmp_path / "hive.jsonl")
    r = run_hive_chain("alpha", [RuleWorker("dead", _failure)], frames=FRAMES[:2], log=log)
    assert r.closed_reason == "no_reading"
    assert not r.converged
    assert r.attempted_reads == r.failed_reads == 2
    assert r.reads == r.successful_reads == 0
    assert r.as_dict()["converged"] is False
    assert log.read()[-1].payload["attempted_reads"] == 2
    assert L1Replay(log, hive_reducer, HIVE_INITIAL_STATE).run().bit_exact


def test_partial_worker_failures_and_malformed_contract_are_not_convergence():
    r = run_hive_chain(
        "alpha",
        [
            RuleWorker("dead", _failure),
            RuleWorker("broken", lambda *_: None),
            RuleWorker("valid", lambda _, f: _read(f)),
        ],
        frames=FRAMES[:1],
    )
    assert r.closed_reason == "partial_reading"
    assert not r.converged
    assert r.attempted_reads == 3 and r.successful_reads == 1 and r.failed_reads == 2
    assert r.rounds[-1].as_dict()["attempted_reads"] == 3
    assert r.final.foreground == ("alpha",)


def test_empty_and_minority_gaps_do_not_imply_convergence():
    empty = run_hive_chain("alpha", [RuleWorker("empty", lambda _, f: _read(f, figure=()))], frames=FRAMES[:1])
    assert empty.closed_reason == "no_evidence"
    assert not empty.converged

    def worker(_, frame):
        return _read(frame, gaps=("alpha",) if frame == FRAMES[0] else ())

    r = run_hive_chain("alpha", [RuleWorker("w", worker)], frames=FRAMES[:3])
    assert r.final.open_gaps == ()
    assert r.closed_reason == "unresolved_gaps"
    assert not r.converged


def test_ambiguous_without_common_gap_not_converged():
    r = run_hive_chain(
        "alpha beta",
        [RuleWorker("w", lambda _, f: _read(f, figure=("alpha",) if f == FRAMES[0] else ("beta",)))],
        frames=FRAMES[:2],
    )
    assert r.final.ambiguous
    assert not r.converged
    assert r.closed_reason == "ambiguous"


def test_selected_frame_factory_persists_across_rounds():
    visited = []

    def reader(_, frame):
        visited.append(frame.name)
        return _read(frame, gaps=("alpha",), closure=0.4)

    r = run_hive_chain(
        "alpha",
        [RuleWorker("w", reader)],
        frames=FRAMES[:3],
        frame_factory=lambda choices: [choices[1]],
        cfg=HiveConfig(max_rounds=2),
    )
    assert visited == ["similarity", "similarity#r1", "closure-drill#r1"]
    assert r.attempted_reads == 3


@pytest.mark.parametrize(
    "bad",
    [
        {"figure": ["made-up"], "closure": 0.9},
        {"figure": ["alpha", {"bad": True}], "closure": 0.9},
        {"figure": ["alpha"], "ground": ["phantom"], "closure": 0.9},
        {"figure": ["alpha"], "gaps": ["phantom"], "closure": 0.9},
        {"figure": ["alpha"], "features": ["alpha-phantom"], "closure": 0.9},
        {"figure": ["alpha"], "ground": ["alpha"], "closure": 0.9},
        {"figure": ["alpha"], "closure": "NaN"},
        {"figure": ["alpha"], "closure": float("nan")},
        {"figure": ["alpha"], "closure": float("inf")},
        {"figure": ["alpha"], "closure": True},
        {"figure": ["alpha"], "closure": "0.9"},
        {"figure": ["alpha"]},
        {"closure": 0.9},
        {"figure": ["alpha"], "closure": 0.9, "summary": []},
        {"figure": ["alpha"], "closure": 0.9, "ground": None},
        {"figure": ["alpha"], "closure": 0.9, "unknown": []},
        {"figure": ["pha"], "closure": 0.9},
    ],
)
def test_strict_llm_worker_rejects_invalid_shape_or_unanchored_material(bad):
    raw = json.dumps(bad, allow_nan=True)
    worker = LlmHiveWorker("llm", lambda _: raw)
    with pytest.raises(ReadingError) as exc:
        worker.read("alpha beta 未完成 alpha-bridge", FRAMES[0])
    assert exc.value.raw == raw


def test_llm_grounded_chinese_gaps_and_features_remain_valid():
    worker = LlmHiveWorker(
        "llm",
        lambda _: json.dumps(
            {
                "figure": ["alpha", "alpha"],
                "ground": ["beta"],
                "gaps": ["未完成"],
                "features": ["alpha-beta", "alpha-bridge-beta"],
                "closure": 0.4,
            }
        ),
    )
    r = worker.read("alpha beta 未完成 alpha-bridge", FRAMES[0])
    assert r.figure == ("alpha",)
    assert r.gaps == ("未完成",)
    assert r.features == ("alpha-beta", "alpha-bridge-beta")


def test_adaptive_one_view_no_alerts_not_certified():
    calls = []

    def reader(_, f):
        calls.append(f.name)
        return _read(f)

    r = run_adaptive_hive("alpha", RuleWorker("w", reader))
    assert calls == [FRAMES[0].name]
    assert r.attempted_reads == r.successful_reads == 1
    assert r.failed_reads == 0
    assert r.closed_reason == "no_alerts_single_view"
    assert not r.converged


def test_adaptive_low_closure_expands_to_distinct_corroborating_view():
    duplicate = FRAMES[0].reframed(round_index=1, contested=(), gaps=())
    frames = [FRAMES[0], duplicate, FRAMES[1], FRAMES[2]]
    calls = []

    def reader(_, f):
        calls.append(f.name)
        return _read(f, closure=0.5 if len(calls) == 1 else 0.9)

    r = run_adaptive_hive("alpha", RuleWorker("w", reader), frames=frames)
    assert calls == ["proximity", "similarity"]
    assert r.decisions[1].trigger == ("low_reported_closure",)
    assert r.converged
    assert r.attempted_reads == 2


def test_adaptive_gaps_prioritize_closure_but_never_claim_silent_resolution(tmp_path):
    log = EventLog(tmp_path / "adaptive.jsonl")
    calls = []

    def reader(_, frame):
        calls.append(frame.name)
        return _read(frame, gaps=("未完成",) if len(calls) == 1 else ())

    r = run_adaptive_hive(
        "alpha 未完成",
        RuleWorker("w", reader),
        adaptive=AdaptiveHiveConfig(max_reads=3),
        log=log,
    )
    assert calls == ["proximity", "closure", "similarity"]
    assert r.attempted_reads == 3
    assert r.closed_reason == "max_reads"
    assert not r.converged
    assert r.final.open_gaps == ()
    assert "reported_gaps" in r.decisions[-1].signals_after
    assert L1Replay(log, hive_reducer, HIVE_INITIAL_STATE).run().bit_exact
    assert log.read()[-1].payload["attempted_reads"] == r.attempted_reads


def test_adaptive_budget_applies_to_failures_and_no_reading():
    r = run_adaptive_hive("alpha", RuleWorker("w", _failure), adaptive=AdaptiveHiveConfig(max_reads=2))
    assert r.attempted_reads == r.failed_reads == 2 and r.successful_reads == 0
    assert r.closed_reason == "no_reading" and not r.converged


def test_adaptive_failure_then_good_view_still_incomplete():
    calls = 0

    def reader(_, frame):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise RuntimeError("test failure")
        return _read(frame)

    r = run_adaptive_hive(
        "alpha",
        RuleWorker("w", reader),
        adaptive=AdaptiveHiveConfig(max_reads=5, max_rounds=2),
    )
    assert r.attempted_reads == 2
    assert r.successful_reads == r.failed_reads == 1
    assert r.closed_reason == "max_rounds"
    assert not r.converged


def test_adaptive_conflict_extends_until_budget():
    def reader(_, frame):
        if frame == FRAMES[0]:
            return _read(frame, closure=0.5)
        return _read(frame, figure=("beta",), ground=("alpha",))

    r = run_adaptive_hive("alpha beta", RuleWorker("w", reader), adaptive=AdaptiveHiveConfig(max_reads=3))
    assert r.attempted_reads == 3
    assert not r.converged
    assert "alpha" in r.final.contested
    assert "contested" in r.decisions[-1].signals_after


@pytest.mark.parametrize("kwargs", [{"max_reads": 0}, {"max_rounds": True}, {"min_closure": float("nan")}])
def test_adaptive_configuration_rejects_bad_bounds(kwargs):
    with pytest.raises(ValueError):
        AdaptiveHiveConfig(**kwargs)


def test_llm_validates_every_item_even_beyond_output_cap():
    worker = LlmHiveWorker(
        "llm",
        lambda _: '{"figure":["alpha","fake"],"closure":0.9}',
        max_figure=1,
    )
    with pytest.raises(ReadingError):
        worker.read("alpha", FRAMES[0])
    worker = LlmHiveWorker(
        "llm",
        lambda _: '{"figure":["alpha"],"ground":["beta","alpha"],"closure":0.9}',
        max_figure=1,
    )
    with pytest.raises(ReadingError):
        worker.read("alpha beta", FRAMES[0])


def test_llm_rejects_invalid_output_bound():
    with pytest.raises(ValueError):
        LlmHiveWorker("llm", lambda _: "", max_figure=-1)
