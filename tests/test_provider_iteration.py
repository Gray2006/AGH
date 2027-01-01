"""Provider contract checks use only injected transports."""

import urllib.error

import pytest

from agh import providers_multi as pm


@pytest.fixture(autouse=True)
def no_wait(monkeypatch):
    monkeypatch.setattr(pm.time, "sleep", lambda _: None)


def client(protocol, transport, **kwargs):
    return {"openai": pm.OpenAIChat, "anthropic": pm.AnthropicChat, "gemini": pm.GeminiChat}[protocol](
        base_url="https://example.test", model="test", api_key="secret-text", transport=transport, **kwargs
    )


def response(protocol, *, truncated=False, usage=1):
    if protocol == "openai":
        return {
            "choices": [{"message": {"content": "ok"}, "finish_reason": "length" if truncated else "stop"}],
            "usage": {"n": usage},
        }
    if protocol == "anthropic":
        return {
            "content": [{"type": "text", "text": "ok"}],
            "stop_reason": "max_tokens" if truncated else "end_turn",
            "usage": {"n": usage},
        }
    return {
        "candidates": [{"content": {"parts": [{"text": "ok"}]}, "finishReason": "MAX_TOKENS" if truncated else "STOP"}],
        "usageMetadata": {"n": usage},
    }


@pytest.mark.parametrize("protocol", ["openai", "anthropic", "gemini"])
@pytest.mark.parametrize("status", [400, 401, 403, 404, 422])
def test_terminal_http_is_not_retried(protocol, status):
    calls = []

    def transport(url, headers, payload):
        calls.append(payload)
        raise urllib.error.HTTPError(url, status, "terminal", {}, None)

    c = client(protocol, transport, retries=2)
    with pytest.raises(pm.ProviderError):
        c("hi")
    assert len(calls) == 1
    assert c.last_attempt_usage == [None]


@pytest.mark.parametrize("protocol", ["openai", "anthropic", "gemini"])
def test_usage_history_and_retry_on_truncation(protocol):
    sent = []

    def transport(url, headers, payload):
        sent.append(payload)
        return response(protocol, truncated=len(sent) == 1, usage=len(sent))

    c = client(protocol, transport, retries=2)
    assert c("hi") == "ok"
    assert len(sent) == 2
    assert c.last_usage == {"n": 2}
    assert c.last_attempt_usage == [{"n": 1}, {"n": 2}]
    assert c("next") == "ok"
    assert c.last_attempt_usage == [{"n": 3}]
    assert "secret-text" not in repr(c)


@pytest.mark.parametrize("protocol", ["openai", "anthropic", "gemini"])
def test_retry_transient_then_reset_usage_on_failure(protocol):
    calls = []

    def transport(url, headers, payload):
        calls.append(payload)
        if len(calls) == 1:
            raise urllib.error.HTTPError(url, 429, "retry", {}, None)
        if len(calls) >= 3:
            raise urllib.error.HTTPError(url, 401, "terminal", {}, None)
        return response(protocol)

    c = client(protocol, transport)
    assert c("hi") == "ok"
    assert c.last_attempt_usage == [None, {"n": 1}]
    with pytest.raises(pm.ProviderError):
        c("next")
    assert c.last_attempt_usage == [None]
    assert c.last_usage is None


@pytest.mark.parametrize("protocol", ["openai", "anthropic", "gemini"])
def test_malformed_response_fails_cleanly(protocol):
    c = client(protocol, lambda *_: [1], retries=0)
    with pytest.raises(pm.ProviderError):
        c("hi")


@pytest.mark.parametrize(
    "protocol,reply",
    [
        ("openai", {"choices": [{"finish_reason": "content_filter", "message": {"content": "partial"}}]}),
        ("anthropic", {"stop_reason": "refusal", "content": [{"type": "text", "text": "partial"}]}),
        ("gemini", {"candidates": [{"finishReason": "SAFETY", "content": {"parts": [{"text": "partial"}]}}]}),
    ],
)
def test_blocked_output_not_used_or_retried(protocol, reply):
    c = client(protocol, lambda *_: reply)
    with pytest.raises(pm.ProviderError):
        c("hi")
    assert len(c.last_attempt_usage) == 1


def test_gemini_omits_thought_not_final_answer():
    c = client(
        "gemini",
        lambda *_: {
            "candidates": [
                {
                    "finishReason": "STOP",
                    "content": {"parts": [{"thought": True, "text": "internal"}, {"text": "answer"}]},
                }
            ]
        },
    )
    assert c("hi") == "answer"


@pytest.mark.parametrize("protocol", ["openai", "anthropic", "gemini"])
def test_default_transport_honors_timeout(monkeypatch, protocol):
    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

        def read(self):
            return pm.json.dumps(response(protocol)).encode()

    observed = []

    def open_http(*args, **kwargs):
        observed.append(kwargs["timeout"])
        return Response()

    monkeypatch.setattr(pm, "open_http", open_http)
    c = client(protocol, pm._urllib_transport, timeout=7)
    assert c("hi") == "ok"
    assert observed == [7]


@pytest.mark.parametrize("protocol", ["openai", "anthropic", "gemini"])
def test_transient_error_keeps_token_limit_and_truncation_increases(protocol):
    limits = []

    def transport(url, headers, payload):
        limits.append(payload.get("max_tokens") or payload["generationConfig"]["maxOutputTokens"])
        if len(limits) == 1:
            raise urllib.error.HTTPError(url, 503, "temporary", {}, None)
        return response(protocol, truncated=len(limits) == 2)

    c = client(protocol, transport, max_tokens=100, retries=2)
    assert c("hi") == "ok"
    assert limits == [100, 100, 200]


@pytest.mark.parametrize("protocol", ["openai", "anthropic", "gemini"])
def test_truncation_at_cap_does_not_repeat_identical_budget(protocol):
    c = client(protocol, lambda *_: response(protocol, truncated=True), max_tokens=8192, retries=2)
    with pytest.raises(pm.ProviderError, match="截断"):
        c("hi")
    assert len(c.last_attempt_usage) == 1


@pytest.mark.parametrize("preset", ["ollama", "vllm"])
def test_local_preset_without_key(preset):
    def transport(url, headers, payload):
        assert "Authorization" not in headers
        return response("openai")

    c = pm.make_client(preset, transport=transport)
    assert c("hi") == "ok"


def test_local_preset_never_silently_omits_auth_for_remote():
    c = pm.make_client("ollama", base_url="https://remote.example.test", transport=lambda *_: response("openai"))
    with pytest.raises(pm.ProviderError):
        c("hi")
    assert c.last_attempt_usage == []


def test_openai_direct_chat_keeps_configured_system():
    def transport(url, headers, payload):
        assert payload["messages"][0] == {"role": "system", "content": "sys"}
        assert len(payload["messages"]) == 2
        return response("openai")

    c = client("openai", transport, system="sys")
    assert c.chat([{"role": "user", "content": "x"}]) == "ok"
    assert c("x") == "ok"


def test_anthropic_whitespace_blocks_preserved():
    c = client(
        "anthropic",
        lambda *_: {
            "content": [
                {"type": "text", "text": "left"},
                {"type": "text", "text": " "},
                {"type": "text", "text": "right"},
            ]
        },
    )
    assert c("hi") == "left right"


def test_legacy_client_retry_and_usage(monkeypatch):
    from agh.providers import ChatClient

    monkeypatch.setenv("TEST_AGH_KEY", "k")
    limits = []

    def transport(url, headers, payload):
        limits.append(payload["max_tokens"])
        if len(limits) == 1:
            raise urllib.error.HTTPError(url, 503, "temporary", {}, None)
        if len(limits) == 4:
            raise urllib.error.HTTPError(url, 401, "terminal", {}, None)
        return response("openai", truncated=len(limits) == 2, usage=len(limits))

    c = ChatClient("https://example.test", "m", api_key_env="TEST_AGH_KEY", transport=transport, max_tokens=200)
    assert c("hi") == "ok"
    assert limits == [200, 200, 400]
    assert c.last_attempt_usage == [None, {"n": 2}, {"n": 3}]
    with pytest.raises(RuntimeError):
        c("next")
    assert c.last_attempt_usage == [None] and c.last_usage is None


def test_legacy_default_transport_uses_timeout(monkeypatch):
    from agh import providers

    monkeypatch.setenv("TEST_AGH_KEY", "k")

    class Response:
        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

        def read(self):
            return pm.json.dumps(response("openai")).encode()

    seen = []

    def open_http(*args, **kwargs):
        seen.append(kwargs["timeout"])
        return Response()

    monkeypatch.setattr(providers, "open_http", open_http)
    c = providers.ChatClient("https://example.test", "m", api_key_env="TEST_AGH_KEY", timeout=17)
    assert c("hi") == "ok"
    assert seen == [17]
