"""Optional native backend integration: deterministic fixtures, no real model."""

from __future__ import annotations

import hashlib
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

from agh import _experimental_decision_worker as native_worker
from agh import decision_single as py
from agh.decision_memory import DecisionMemory, EvidenceInput, ReviewVerdict
from agh.experimental_backend import DecisionBackendRouter, MemoryBackendRouter
from agh.hive_evidence import EvidenceCandidate, EvidenceVerdict


def fixture(size=2, rules=1):
    requirements = tuple(py.ClaimRequirement(f"k{i}", "yes") for i in range(rules))
    alternatives = tuple(py.ClaimRequirement(f"k{i}", "no") for i in range(rules))
    task = py.SingleDecisionTask(
        "Independent synthetic typed facts only",
        tuple(py.DecisionOption(f"o{i}", "fixture", requirements if i == 0 else alternatives) for i in range(size)),
    )
    facts = tuple(EvidenceCandidate("yes", f"r{i}", "fixture", f"k{i}") for i in range(rules))
    return task, facts


def run(case, router=None):
    task, facts = case

    class Agent:
        name = "synthetic"
        calls = 0

        def read(self, task, perspective, context, max_tokens):
            self.calls += 1
            return py.PerspectiveReading("o0", facts if self.calls == 1 else (), usage=py.TokenUsage(1, 1))

    kw = {} if router is None else {"experimental_verified_evaluator": router}
    return py.run_single_decision(task, Agent(), verifier=lambda _: EvidenceVerdict("accept", "fixture"), **kw)


@pytest.mark.parametrize("kwargs", [{"mode": "bad"}, {"audit": 1}, {"timeout": 0}, {"expected_sha256": "bad"}])
def test_invalid_config(kwargs):
    with pytest.raises(ValueError):
        DecisionBackendRouter(**kwargs)


def test_python_and_cold_default():
    small = fixture()
    with DecisionBackendRouter() as r:
        assert not r.prewarm(small[0])
        assert run(small, r) == run(small)
        assert r.status()["counts"]["mode_python"] > 0
        assert not r.status()["prepared"]
    assert r.status()["closed"]
    with DecisionBackendRouter(mode="auto") as r:
        assert not r.prewarm(small[0])
        assert run(small, r) == run(small)
        assert r.status()["counts"]["shape_ineligible"] > 0


def test_memory_default(tmp_path):
    def h(s):
        return hashlib.sha256(s.encode()).hexdigest()

    m = DecisionMemory(tmp_path / "memory.db")
    data = (EvidenceInput("k", "v", "s", "v1", h("src"), h("obs"), "producer"),)
    calls = []

    def verify(c):
        calls.append(c.evidence_id)
        return ReviewVerdict("accept", "checked fixture", c.evidence_id)

    r = MemoryBackendRouter(mode="auto")
    assert len(r.review(m, data, reviewer_id="reviewer", verifier=verify)) == 1
    assert r.status()["last_reason"] == "python_shape"
    assert len(calls) == 1


def binary_fixture():
    binary_str = os.environ.get("AGH_TEST_NATIVE_BINARY")
    if not binary_str or os.name not in {"posix", "nt"}:
        if os.environ.get("AGH_REQUIRE_NATIVE_BINARY") == "1":
            pytest.fail("required verified local Rust worker not configured or unsupported host")
        pytest.skip("optional verified local Rust worker not explicitly configured")
    binary = Path(binary_str)
    assert binary.is_file()
    return binary


def test_explicit_pinned_native_shadow_and_fallback(tmp_path):
    binary = binary_fixture()
    digest = hashlib.sha256(binary.read_bytes()).hexdigest()
    large = fixture(2048, 12)
    expected = run(large)
    with DecisionBackendRouter(mode="shadow", binary=binary, expected_sha256=digest, timeout=5) as r:
        assert r.prewarm(large[0])
        assert run(large, r) == expected
        assert r.status()["counts"]["shadow_native_match"] > 0
        r._worker.p.kill()
        r._worker.p.wait()
        assert run(large, r) == expected
        assert r.status()["circuit_open"]
    with DecisionBackendRouter(mode="auto", binary=tmp_path / "absent", expected_sha256=digest) as r:
        assert not r.prewarm(large[0])
        assert r.status()["circuit_open"]
        assert run(large, r) == expected


def test_explicit_native_auto_with_blocking_pipe_transport(tmp_path, monkeypatch):
    """Actual pinned native worker, including the Windows I/O implementation."""
    binary = binary_fixture()
    monkeypatch.setattr(native_worker, "_uses_blocking_pipe_transport", lambda: True)
    digest = hashlib.sha256(binary.read_bytes()).hexdigest()
    large = fixture(2048, 12)
    expected = run(large)
    with DecisionBackendRouter(mode="auto", binary=binary, expected_sha256=digest, timeout=5) as r:
        assert r.prewarm(large[0])
        assert r._worker._threaded
        assert run(large, r) == expected
        assert r.status()["counts"]["native_warm"] > 0
        assert r._worker.calls > 0 and r._worker._io_thread is None
        rejected = EvidenceCandidate("\ud800", "bad", "fixture", "k0")
        invalid = {rejected.digest: py.VerifiedClaim(rejected, EvidenceVerdict("accept", "fixture"))}
        calls = r._worker.calls
        assert r(large[0], invalid) is None
        assert r._worker.calls == calls
        assert not r.status()["circuit_open"]
        assert run(large, r) == expected
    with DecisionBackendRouter(mode="auto", binary=binary, expected_sha256="0" * 64) as r:
        assert not r.prewarm(large[0])
        assert r.status()["last_reason"] == "binary_identity_mismatch"
        assert r.status()["circuit_open"]
        assert run(large, r) == expected


def test_blocking_pipe_failure_deadline_and_child_shutdown(monkeypatch):
    """Controlled non-speaking subprocess fixture, not a native-model result."""
    launch = subprocess.Popen

    def silent_child(_args, **kwargs):
        return launch([sys.executable, "-c", "import time; time.sleep(30)"], **kwargs)

    monkeypatch.setattr(native_worker.subprocess, "Popen", silent_child)
    monkeypatch.setattr(native_worker, "_uses_blocking_pipe_transport", lambda: True)
    worker = native_worker.PreparedWorker(Path(sys.executable), timeout=0.1)
    start = time.monotonic()
    with pytest.raises(native_worker.TransportUnavailable):
        worker._exchange(b"test")
    assert time.monotonic() - start < 5
    assert worker._closed and worker.p.poll() is not None
    assert worker._io_thread is None
    with pytest.raises(native_worker.TransportUnavailable):
        worker._exchange(b"no retry")
