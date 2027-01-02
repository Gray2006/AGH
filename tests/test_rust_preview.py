from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest

from agh.decision_single import _evidence_state
from agh.rust_preview import compare_schedule, shadow


def test_scoped_failure_and_restore(monkeypatch):
    native = pytest.importorskip("agh_evidence")
    task = SimpleNamespace(id="t", depends_on=())
    with shadow() as outer:
        compare_schedule([task], [task])
        with ThreadPoolExecutor(1) as pool:
            assert pool.submit(_evidence_state, {}).result() == ({}, ())
        with shadow() as inner:
            monkeypatch.setattr(native, "schedule", lambda _: [2])
            compare_schedule([task], [task])
            assert inner.differences == 1
            monkeypatch.setattr(native, "aggregate", lambda *args: 1 / 0)
            assert _evidence_state({}) == ({}, ())
            assert inner.errors == 1
        assert outer.schedules == 1 and not outer.evidence and not outer.differences
    compare_schedule([task], [task])
    assert outer.schedules == 1


def test_replay_rejects_extra_calls():
    native = pytest.importorskip("agh_evidence")
    with pytest.raises(ValueError):
        native.replay_tasks(["a"], [("a", "complete", 0)], (1, 0, 0), 0, "completed")
    assert native.replay_tasks(["a"], [], (1, 0, 0), 0, "call_budget") == (1, 0, 0)


def test_native_bad_schedule_never_dispatches_unchecked(monkeypatch):
    native = pytest.importorskip("agh_evidence")
    from agh.rust_preview import dispatch, rust_runtime
    tasks = (SimpleNamespace(id="a", depends_on=()), SimpleNamespace(id="b", depends_on=("a",)))
    with rust_runtime() as runtime:
        assert dispatch("schedule", tasks) == tasks
        monkeypatch.setattr(native, "schedule", lambda _: [1, 0])
        assert dispatch("schedule", tasks) is None
        assert runtime.fallbacks == 1
    assert dispatch("schedule", tasks) is None


def test_cycle_does_not_disable_native():
    pytest.importorskip("agh_evidence")
    from agh.rust_preview import dispatch, rust_runtime
    a = SimpleNamespace(id="a", depends_on=("b",))
    b = SimpleNamespace(id="b", depends_on=("a",))
    with rust_runtime() as runtime:
        assert dispatch("schedule", (a, b)) is None
        b.depends_on = ()
        assert dispatch("schedule", (a, b)) == (b, a)
        assert runtime.cycles == 1 and runtime.fallbacks == 0


def test_live_cursor_and_append_contract(tmp_path):
    native = pytest.importorskip("agh_evidence")
    from agh.eventlog import EventLog
    from agh.rust_preview import rust_runtime, worker_slots

    cursor = native.TaskCursor(2, 4, 1, 10, 1)
    assert cursor.reserve() == (0, 0, 9, "")
    with pytest.raises(ValueError):
        cursor.reserve()
    cursor.settle(0, 0, 3, True)
    with pytest.raises(ValueError):
        cursor.settle(0, 0, 3, True)
    assert cursor.reserve() == (0, 1, 6, "")
    cursor.settle(0, 1, 6, False)
    assert cursor.reserve() == (1, 0, 0, "token_budget")
    cfg = SimpleNamespace(max_calls=3, max_retries=1, max_tokens=8)
    attempts = []
    with rust_runtime() as runtime:
        slots = worker_slots(["a", "b"], cfg, 2, attempts)
        assert next(slots) == ("a", 0, 6, "")
        attempts.append(SimpleNamespace(status="retry", used_tokens=1))
        assert next(slots) == ("a", 1, 5, "")
        attempts.append(SimpleNamespace(status="complete", used_tokens=2))
        assert next(slots) == ("b", 0, 3, "call_budget")
        assert runtime.reservations == 3 and not runtime.fallbacks
    for use_native in (False, True):
        from contextlib import nullcontext
        path = tmp_path / str(use_native)
        with rust_runtime() if use_native else nullcontext() as status:
            EventLog(path, clock=lambda: 1).append("task", {"id": "甲"})
            path.write_bytes(path.read_bytes().rstrip(b"\n"))
            EventLog(path, clock=lambda: 2).append("task", {"id": "乙"})
            EventLog(path).verify()
            if use_native:
                assert status.writes == 2
    assert (tmp_path / "True").read_bytes() == (tmp_path / "False").read_bytes()


def test_write_failure_is_not_retried(tmp_path, monkeypatch):
    native = pytest.importorskip("agh_evidence")
    from agh.eventlog import EventLog
    from agh.rust_preview import rust_runtime

    log = EventLog(tmp_path / "events", clock=lambda: 1)
    def lost_ack(file, data):
        file.write(data)
        file.flush()
        raise OSError("ack lost")
    with rust_runtime(), monkeypatch.context() as patch:
        patch.setattr(native, "append_frame", lost_ack)
        with pytest.raises(OSError, match="ack lost"):
            log.append("task", {})
    assert not log.entries
    assert len(EventLog(tmp_path / "events").entries) == 1


def test_concurrent_native_log_is_replayable(tmp_path):
    pytest.importorskip("agh_evidence")
    from agh.eventlog import EventLog
    from agh.rust_preview import rust_runtime

    path = tmp_path / "concurrent.jsonl"
    log = EventLog(path, clock=lambda: 1)

    def writer(i):
        with rust_runtime() as runtime:
            for n in range(50):
                log.append("task", {"worker": i, "n": n})
            return runtime.writes

    with ThreadPoolExecutor(max_workers=8) as pool:
        assert list(pool.map(writer, range(8))) == [50] * 8
    restored = EventLog(path)
    restored.verify()
    assert len(restored.entries) == 400
    assert {(e.payload["worker"], e.payload["n"]) for e in restored.entries} == {
        (i, n) for i in range(8) for n in range(50)
    }


def test_native_schedule_wave_order_and_chain():
    native = pytest.importorskip("agh_evidence")
    assert native.schedule([[3], [2, 2], [], [], [1]]) == [2, 3, 0, 1, 4]
    assert native.schedule([[]] + [[i] for i in range(9999)]) == list(range(10000))
    with pytest.raises(ValueError):
        native.schedule([[1], [0]])


def test_independent_wave_validation(monkeypatch):
    native = pytest.importorskip("agh_evidence")
    from agh.rust_preview import dispatch, rust_runtime

    tasks = tuple(SimpleNamespace(id=str(i), depends_on=deps)
                  for i, deps in enumerate([(), (), ("0",), ("1",)]))
    for order in ([0, 2, 1, 3], [0, 1, 3, 2], [0, 1, 2, 2], [0, 1, 2, 4]):
        monkeypatch.setattr(native, "schedule", lambda _, order=order: order)
        with rust_runtime() as runtime:
            assert dispatch("schedule", tasks) is None
            assert runtime.fallbacks == 1


def test_frame_learning_rank_and_fallback(monkeypatch):
    native = pytest.importorskip("agh_evidence")
    from agh.hive import FRAMES
    from agh.hive_learning import STRATEGIES, FrameLearner
    from agh.rust_preview import rust_runtime

    for strategy in STRATEGIES:
        learner = FrameLearner(strategy=strategy)
        for i, frame in enumerate(FRAMES[:-1]):
            for n in range(i + 1):
                learner.observe(frame, (n % 3) / 2)
        expected = learner.rank(FRAMES)
        with rust_runtime() as runtime:
            assert learner.rank(FRAMES) == expected
            assert runtime.frame_rankings == 1 and not runtime.fallbacks
    monkeypatch.setattr(native, "frame_order", lambda *_: [0, 0])
    with rust_runtime() as runtime:
        assert learner.rank(FRAMES) == expected and runtime.fallbacks == 1
