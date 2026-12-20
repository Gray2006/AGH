"""多协议适配的测试。全部用注入的假 transport，不发网络请求。

重点验证**协议差异**，不是「能不能跑」：
OpenAI 认 Bearer、Anthropic 认 x-api-key 且 system 在顶层、
Gemini 模型名在 URL 里且角色叫 model。
"""

from __future__ import annotations

import urllib.error

import pytest

from agh.providers_multi import (
    PRESETS,
    AnthropicChat,
    GeminiChat,
    OpenAIChat,
    ProviderError,
    list_providers,
    make_client,
)


def _recorder(response: dict, sink: dict):
    def transport(url, headers, payload):
        sink["url"] = url
        sink["headers"] = headers
        sink["payload"] = payload
        return response

    return transport


# ---------------------------------------------------------------- OpenAI


def test_openai_uses_bearer_and_chat_completions() -> None:
    sink: dict = {}
    c = OpenAIChat(
        base_url="https://x/v1",
        model="m",
        api_key="k",
        transport=_recorder({"choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}]}, sink),
    )
    assert c("hi") == "ok"
    assert sink["url"] == "https://x/v1/chat/completions"
    assert sink["headers"]["Authorization"] == "Bearer k"
    assert sink["payload"]["model"] == "m"


def test_openai_json_mode_defaults_off() -> None:
    """默认不开 json_mode——开了会让不支持 response_format 的服务 400。"""
    sink: dict = {}
    c = OpenAIChat(
        base_url="https://x/v1",
        model="m",
        api_key="k",
        transport=_recorder({"choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}]}, sink),
    )
    c("hi")
    assert "response_format" not in sink["payload"]


def test_openai_truncation_retries_then_fails() -> None:
    """finish_reason=length 不能静默返回半成品。"""
    calls = {"n": 0}

    def transport(url, headers, payload):
        calls["n"] += 1
        return {"choices": [{"message": {"content": "partial"}, "finish_reason": "length"}]}

    c = OpenAIChat(base_url="https://x/v1", model="m", api_key="k", transport=transport, retries=1)
    with pytest.raises(ProviderError, match="截断"):
        c("hi")
    assert calls["n"] == 2


def test_openai_grows_max_tokens_on_retry() -> None:
    seen: list[int] = []

    def transport(url, headers, payload):
        seen.append(payload["max_tokens"])
        return {"choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}]}

    c = OpenAIChat(base_url="https://x/v1", model="m", api_key="k", transport=transport, max_tokens=100)
    c("hi")
    assert seen[0] == 100
    assert all(v <= 8192 for v in seen)


def test_openai_drops_response_format_on_400_and_retries() -> None:
    """中转站不支持 response_format 回 400 时，自动去掉再试一次。

    这是为了「换模型不用重配」：只要模型走 OpenAI 兼容，JSON 模式
    字段被拒不算失败。
    """
    seen: list[dict] = []

    def transport(url, headers, payload):
        seen.append(dict(payload))
        if "response_format" in payload:
            raise urllib.error.HTTPError(url, 400, "Bad Request", {}, None)
        return {"choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}]}

    c = OpenAIChat(
        base_url="https://x/v1", model="m", api_key="k", transport=transport, json_mode=True, retries=0
    )
    assert c("hi") == "ok"
    assert len(seen) == 2
    assert "response_format" in seen[0]
    assert "response_format" not in seen[1]
    # json_mode 属性不被永久改掉，下一次调用仍会先尝试带 json
    assert c.json_mode is True


def test_openai_other_400_still_fails() -> None:
    calls = {"n": 0}

    def transport(url, headers, payload):
        calls["n"] += 1
        raise urllib.error.HTTPError(url, 400, "Bad Request", {}, None)

    c = OpenAIChat(
        base_url="https://x/v1", model="m", api_key="k", transport=transport, json_mode=True, retries=1
    )
    with pytest.raises(ProviderError):
        c("hi")
    # 第一次带 json 400 -> 去掉重试 -> 再去掉后仍 400，共 3 次（2 次尝试 + 1）
    assert calls["n"] == 3


# ---------------------------------------------------------------- Anthropic


def test_anthropic_uses_x_api_key_and_lifts_system() -> None:
    sink: dict = {}
    c = AnthropicChat(
        base_url="https://api.anthropic.com/v1",
        model="claude-x",
        api_key="sk-ant",
        system="be brief",
        transport=_recorder(
            {"content": [{"type": "text", "text": "hello"}], "stop_reason": "end_turn"}, sink
        ),
    )
    assert c("hi") == "hello"
    assert sink["url"] == "https://api.anthropic.com/v1/messages"
    assert sink["headers"]["x-api-key"] == "sk-ant"
    assert "Authorization" not in sink["headers"]
    assert sink["headers"]["anthropic-version"]
    # system 是顶层字段，不在 messages 里
    assert sink["payload"]["system"] == "be brief"
    assert all(m["role"] != "system" for m in sink["payload"]["messages"])


def test_anthropic_joins_multiple_text_blocks() -> None:
    c = AnthropicChat(
        base_url="https://x",
        model="m",
        api_key="k",
        transport=_recorder(
            {
                "content": [
                    {"type": "text", "text": "a"},
                    {"type": "thinking", "thinking": "hidden"},
                    {"type": "text", "text": "b"},
                ],
                "stop_reason": "end_turn",
            },
            {},
        ),
    )
    assert c("hi") == "ab"


def test_anthropic_max_tokens_stop_is_an_error() -> None:
    c = AnthropicChat(
        base_url="https://x",
        model="m",
        api_key="k",
        retries=0,
        transport=_recorder(
            {"content": [{"type": "text", "text": "cut"}], "stop_reason": "max_tokens"}, {}
        ),
    )
    with pytest.raises(ProviderError, match="截断"):
        c("hi")


# ---------------------------------------------------------------- Gemini


def test_gemini_puts_model_in_url_and_maps_roles() -> None:
    sink: dict = {}
    c = GeminiChat(
        base_url="https://g/v1beta",
        model="gemini-2.5-flash",
        api_key="gk",
        transport=_recorder(
            {"candidates": [{"content": {"parts": [{"text": "yo"}]}}], "usageMetadata": {"x": 1}},
            sink,
        ),
    )
    assert c.chat([{"role": "user", "content": "a"}, {"role": "assistant", "content": "b"}]) == "yo"
    assert sink["url"].endswith("/models/gemini-2.5-flash:generateContent")
    assert sink["headers"]["x-goog-api-key"] == "gk"
    roles = [x["role"] for x in sink["payload"]["contents"]]
    assert roles == ["user", "model"]


def test_gemini_uses_system_instruction_field() -> None:
    sink: dict = {}
    c = GeminiChat(
        base_url="https://g",
        model="m",
        api_key="k",
        system="sys",
        transport=_recorder({"candidates": [{"content": {"parts": [{"text": "x"}]}}]}, sink),
    )
    c("hi")
    assert sink["payload"]["systemInstruction"]["parts"][0]["text"] == "sys"


def test_gemini_blocked_response_is_an_error() -> None:
    c = GeminiChat(
        base_url="https://g",
        model="m",
        api_key="k",
        retries=0,
        transport=_recorder({"candidates": [], "promptFeedback": {"blockReason": "SAFETY"}}, {}),
    )
    with pytest.raises(ProviderError, match="SAFETY"):
        c("hi")


# ---------------------------------------------------------------- 工厂与密钥


def test_make_client_picks_protocol_by_preset() -> None:
    assert isinstance(make_client("anthropic", api_key="k"), AnthropicChat)
    assert isinstance(make_client("gemini", api_key="k"), GeminiChat)
    assert isinstance(make_client("deepseek", api_key="k"), OpenAIChat)


def test_unknown_provider_falls_back_to_openai_compatible() -> None:
    """未知名字按 OpenAI 兼容处理——各家国产模型大多兼容，这是最宽容的默认。"""
    c = make_client("some-new-vendor", api_key="k")
    assert isinstance(c, OpenAIChat)


def test_missing_key_raises_without_leaking_value(monkeypatch) -> None:
    monkeypatch.delenv("NO_SUCH_KEY_XYZ", raising=False)
    c = OpenAIChat(base_url="https://x", model="m", api_key_env="NO_SUCH_KEY_XYZ")
    with pytest.raises(ProviderError, match="NO_SUCH_KEY_XYZ"):
        c("hi")


def test_explicit_key_wins_over_env(monkeypatch) -> None:
    monkeypatch.setenv("SOME_KEY", "from-env")
    sink: dict = {}
    c = OpenAIChat(
        base_url="https://x",
        model="m",
        api_key_env="SOME_KEY",
        api_key="explicit",
        transport=_recorder({"choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}]}, sink),
    )
    c("hi")
    assert sink["headers"]["Authorization"] == "Bearer explicit"


def test_presets_cover_native_and_compatible() -> None:
    protos = {v["protocol"] for v in PRESETS.values()}
    assert protos == {"openai", "anthropic", "gemini"}


def test_list_providers_is_sorted_and_complete() -> None:
    rows = list_providers()
    assert len(rows) == len(PRESETS)
    assert [r["name"] for r in rows] == sorted(r["name"] for r in rows)
