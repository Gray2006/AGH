from types import SimpleNamespace
from concurrent.futures import ThreadPoolExecutor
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
