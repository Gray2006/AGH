"""Exercise the autonomous public entry point with real adapter contract fixtures."""

from random import Random
from types import SimpleNamespace

import pytest

from agh import autonomous, providers_multi
from agh._provider_io import reported_tokens
from agh.eventlog import EventLog
from agh.evolution import Strategy
from agh.evolution_sharded import ParamGenome


@pytest.mark.parametrize(
    "protocol,usage,expected",
    [
        ("openai", {"total_tokens": 9}, 9),
        ("openai", {"prompt_tokens": 3, "completion_tokens": 4}, 7),
        (
            "anthropic",
            {"input_tokens": 3, "output_tokens": 4, "cache_read_input_tokens": 5, "cache_creation_input_tokens": 1},
            13,
        ),
        ("gemini", {"totalTokenCount": 12, "thoughtsTokenCount": 4}, 12),
        ("anthropic", {"output_tokens": 4}, None),
        ("gemini", {"candidatesTokenCount": 11}, None),
        ("openai", {"total_tokens": -1}, None),
        ("openai", {"total_tokens": True}, None),
        ("openai", {"total_tokens": "12"}, None),
        ("openai", None, None),
    ],
)
def test_reported_tokens(protocol, usage, expected):
    assert reported_tokens(protocol, usage) == expected


def _drive_mutations(monkeypatch):
    def combined(benchmarks, cfg, evo_config, **kwargs):
        mutator = kwargs["mutator_factory"](["f"], ["n"])
        parent = Strategy("p", ("f",), ("n",), ("n",), 0.5, 0.5)
        rng = Random(19)
        for i in range(3):
            mutator.mutate(parent, rng, f"m{i}")
        return SimpleNamespace(
            objective=0.7, best_params=ParamGenome.from_config(cfg), sharded=SimpleNamespace(mean_fitness=0.7), carry={}
        )

    monkeypatch.setattr(autonomous, "combined_evolve", combined)
    monkeypatch.setattr(providers_multi.time, "sleep", lambda _: None)


@pytest.mark.parametrize(
    "protocol,usage,expected",
    [
        ("openai", {"total_tokens": 12}, 12),
        ("anthropic", {"input_tokens": 7, "output_tokens": 2, "cache_read_input_tokens": 3}, 12),
        ("gemini", {"totalTokenCount": 12}, 12),
        ("gemini", {}, 0),
    ],
)
def test_budget_stops_after_reported_threshold_or_unknown(frozen_src, tmp_path, monkeypatch, protocol, usage, expected):
    _drive_mutations(monkeypatch)
    calls = []
    kwargs_seen = []
    content = '{"features":["f"],"parts":["n"],"covered":["n"],"confidence":0.5,"depth":0.5}'

    def transport(url, headers, payload):
        calls.append(payload)
        if protocol == "anthropic":
            return {"content": [{"type": "text", "text": content}], "usage": usage}
        if protocol == "gemini":
            return {"candidates": [{"content": {"parts": [{"text": content}]}}], "usageMetadata": usage}
        return {"choices": [{"message": {"content": content}}], "usage": usage}

    real_factory = providers_multi.make_client

    def factory(*args, **kwargs):
        kwargs_seen.append(kwargs)
        return real_factory(protocol, api_key="k", transport=transport, **kwargs)

    monkeypatch.setattr(providers_multi, "make_client", factory)
    log = EventLog(tmp_path / "autonomous.jsonl")
    report = autonomous.run_autonomous(
        frozen_src,
        autonomous.AutonomousConfig(rounds=2, llm_mutator=True, daily_token_budget=10, write_back=False),
        log=log,
    )
    assert report.rounds_run == 1
    assert report.tokens_used == expected and report.model_attempts == 1
    assert report.unreported_usage_attempts == int(not usage)
    assert len(calls) == 1
    assert kwargs_seen[0]["retries"] == 0 and kwargs_seen[0]["json_mode"] is False
    entries = [entry.payload for entry in log.read() if entry.type == "llm.usage"]
    assert entries == [{"attempts": 1, "reported_tokens": expected, "unreported_attempts": int(not usage)}]


def test_unlimited_mode_counts_every_response_including_truncated(frozen_src, monkeypatch):
    _drive_mutations(monkeypatch)
    calls = []

    def transport(url, headers, payload):
        calls.append(payload)
        return {
            "choices": [
                {"finish_reason": "length" if len(calls) == 1 else "stop", "message": {"content": '{"features":["f"]}'}}
            ],
            "usage": {"total_tokens": 3},
        }

    real_factory = providers_multi.make_client
    monkeypatch.setattr(
        providers_multi,
        "make_client",
        lambda *args, **kwargs: real_factory("openai", api_key="k", transport=transport, **kwargs),
    )
    report = autonomous.run_autonomous(
        frozen_src, autonomous.AutonomousConfig(rounds=1, llm_mutator=True, write_back=False)
    )
    assert report.tokens_used == 12
    assert report.model_attempts == 4
    assert report.unreported_usage_attempts == 0
