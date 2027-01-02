import json

import pytest

from agh.decision import DecisionProblem
from agh.decision_conflicts import scan_source_conflicts
from agh.decision_model import DecisionModel
from agh.hive_matched import ModelReply

TASK = DecisionProblem("Select", (("a", "Alpha"), ("b", "Beta")), (("k", "open"),),
                       (("x", "Alpha opens."), ("y", "Alpha closes.")))


class Backend:
    def __init__(self):
        self.prompts = []

    def count_prompt(self, prompt):
        return 15

    def complete_decision(self, prompt, **kwargs):
        self.prompts.append(prompt)
        first = "Alpha opens." in prompt
        raw = {"a:k": {"support": "x" if first else "none", "refute": "none" if first else "y"},
               "b:k": {"support": "none", "refute": "none"}}
        return ModelReply(json.dumps(raw), 15, 5)


def scan(backend, verifier=lambda *args: True, **kwargs):
    return scan_source_conflicts(TASK, DecisionModel(backend, mode="slots"), verifier,
                                 max_calls=kwargs.get("calls", 2), max_tokens=kwargs.get("tokens", 40))


def test_isolated_and_verified():
    backend = Backend()
    result = scan(backend)
    assert result.conflicts == ("a:k",)
    assert result.tokens == 40 and result.calls == 2 and not result.unread
    assert "Alpha closes." not in backend.prompts[0]
    assert "Alpha opens." not in backend.prompts[1]


@pytest.mark.parametrize("value", [False, None, 1])
def test_unverified_relation_not_counted(value):
    result = scan(Backend(), lambda o, c, s, r, q: True if r == "x" else value)
    assert not result.conflicts and len(result.verified) == 1
    assert len(result.rejected if value is False else result.unresolved) == 1


@pytest.mark.parametrize("limits", [{"calls": 1}, {"tokens": 30}])
def test_partial_scan(limits):
    result = scan(Backend(), **limits)
    assert result.unread == ("y",) and result.calls == 1 and result.tokens == 20
    assert result.stop_reason and not result.conflicts


def test_unknown_usage_stops_scan():
    backend = Backend()
    backend.complete_decision = lambda *a, **kw: ModelReply("{}", None, None)
    result = scan(backend)
    assert result.calls == 1 and result.tokens is None and result.unread == ("x", "y")
    assert result.stop_reason


def test_foreign_reference_rejected():
    backend = Backend()
    backend.complete_decision = lambda *a, **kw: Backend().complete_decision("Alpha closes.")
    result = scan(backend)
    assert not result.verified and result.stop_reason == "invalid_output" and result.calls == 1


@pytest.mark.parametrize("limits", [{"calls": True}, {"tokens": -1}])
def test_reject_invalid_limits(limits):
    with pytest.raises(ValueError):
        scan(Backend(), **limits)
