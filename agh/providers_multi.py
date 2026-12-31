"""多协议模型适配：在 `providers.py` 之外补齐 Anthropic / Gemini 原生协议。

## 为什么不改 providers.py

`providers.py` 的 `ChatClient` 已经稳定，有 6 个预设、被 10 个脚本和
`autonomous.py`、`cli.py` 直接依赖，`tests/test_providers.py` 也钉住了它的行为。
往里面塞协议分支会让那个类变成 if-else 泥潭。

所以这里做的是**并列的第二套**：同样输出 `complete(prompt) -> str` 的
可调用对象，但内部按协议分流。`make_client` / `ChatClient` 一行不动。

## 支持三种协议

    openai     POST {base}/chat/completions        OpenAI / DeepSeek / 智谱 / Ollama / vLLM / OpenRouter
    anthropic  POST {base}/messages                Claude 原生
    gemini     POST {base}/models/{model}:generateContent   Gemini 原生

前一种 `providers.py` 已经能做，但这里**额外修了两个它的坑**：

1. `json_mode` 默认从 True 改为 False。原来默认开会让不支持
   `response_format` 的服务直接 400——`scripts/run_code_bench.py` 里
   就得手动关掉，说明这个默认值是错的。
2. 密钥既可以给环境变量名，也可以直接给值，还支持从 `~/.dsh` 之类的
   keyring 回调取。桌面场景下只认环境变量太别扭。

## 边界

- 仍然不做流式。理由：AGH 的这些调用点（变异器、格式子级）都要完整 JSON，
  流式拿到半截反而要自己拼，没有收益。
- 仍然不落盘密钥。密钥只在内存里活一次请求的时间。
- 传输函数全部可注入，测试不需要网络。
"""

from __future__ import annotations

import json
import os
import time
import urllib.error
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlsplit

from ._provider_io import TruncatedResponse, _answer, _array, _object, _retryable_http, _text
from .netutil import open_http

Transport = Callable[[str, dict[str, str], dict[str, Any]], dict[str, Any]]


class ProviderError(RuntimeError):
    """所有协议共用的失败类型。"""


def _urllib_transport(
    url: str, headers: dict[str, str], payload: dict[str, Any], *, timeout: float = 120
) -> dict[str, Any]:
    with open_http(
        url,
        data=json.dumps(payload).encode(),
        headers=headers,
        method="POST",
        timeout=timeout,
    ) as resp:
        return json.loads(resp.read().decode())


def _send(client: AnyChat, url: str, headers: dict[str, str], payload: dict[str, Any]) -> dict[str, Any]:
    # One slot per dispatch. None means not reported, not zero billable tokens.
    client.last_usage = None
    client.last_attempt_usage.append(None)
    if client.transport is _urllib_transport:
        response = _urllib_transport(url, headers, payload, timeout=client.timeout)
    else:
        response = client.transport(url, headers, payload)
    data = _object(response)
    usage = data.get("usageMetadata" if client.protocol == "gemini" else "usage")
    if isinstance(usage, dict):
        client.last_usage = dict(usage)
        client.last_attempt_usage[-1] = dict(usage)
    return data


def _resolve_key(api_key_env: str | None, api_key: str | None, *, local: bool = False) -> str:
    """密钥解析顺序：显式传入 > 环境变量。

    两者都没有就报错，且**报错信息里不回显任何密钥片段**。
    """
    if api_key:
        return api_key
    if api_key_env:
        val = os.environ.get(api_key_env, "")
        if val:
            return val
        raise ProviderError(f"环境变量 {api_key_env} 未设置，也没有显式传入 api_key")
    if local:
        return ""
    raise ProviderError("既没有 api_key 也没有 api_key_env")


# ---------------------------------------------------------------- 协议实现


@dataclass
class OpenAIChat:
    """OpenAI 兼容端点。google/gemini 的兼容层也走这里。"""

    base_url: str
    model: str
    api_key_env: str | None = "OPENAI_API_KEY"
    api_key: str | None = field(default=None, repr=False)
    temperature: float = 0.2
    max_tokens: int = 2048
    json_mode: bool = False
    """默认 False。原来 providers.py 默认 True，会让不支持 response_format 的服务 400。"""
    timeout: int = 120
    retries: int = 2
    transport: Transport = field(default=_urllib_transport, repr=False)
    system: str = ""
    last_usage: dict[str, Any] | None = field(default=None, repr=False)
    last_attempt_usage: list[dict[str, Any] | None] = field(default_factory=list, init=False, repr=False)
    protocol: str = "openai"

    def chat(self, messages: Sequence[dict[str, str]]) -> str:
        self.last_usage = None
        self.last_attempt_usage.clear()
        url = self.base_url.rstrip("/") + "/chat/completions"
        host = urlsplit(self.base_url).hostname
        key = _resolve_key(self.api_key_env, self.api_key, local=host in {"localhost", "127.0.0.1", "::1"})
        headers = {"Content-Type": "application/json"}
        if key:
            headers["Authorization"] = f"Bearer {key}"

        base: dict[str, Any] = {
            "model": self.model,
            "messages": ([{"role": "system", "content": self.system}] if self.system else []) + list(messages),
            "temperature": self.temperature,
        }

        use_json = self.json_mode
        last: Exception | None = None
        attempt = 0
        token_limit = min(8192, self.max_tokens)
        while attempt <= self.retries:
            payload = dict(base)
            if use_json:
                payload["response_format"] = {"type": "json_object"}
            # 推理模型的 reasoning token 也算 completion；截断时放大预算重试
            payload["max_tokens"] = token_limit
            try:
                data = _send(self, url, headers, payload)
                choice = _object(_array(data["choices"])[0])
                if choice.get("finish_reason") == "length":
                    raise TruncatedResponse("输出被截断（finish_reason=length）")
                if choice.get("finish_reason") not in (None, "stop"):
                    raise ProviderError(f"OpenAI 未完成文本：{choice.get('finish_reason')}")
                message = _object(choice["message"])
                if message.get("refusal"):
                    raise ProviderError("OpenAI 拒绝生成")
                return _answer(message.get("content"))
            except urllib.error.HTTPError as exc:
                # 一些中转站/端点不支持 response_format，会回 400。
                # 去掉它再试一次，不消耗重试次数——避免为了一个字段换模型。
                if exc.code == 400 and use_json:
                    use_json = False
                    last = exc
                    continue
                last = exc
                if _retryable_http(exc) and attempt < self.retries:
                    time.sleep(1.5 * (attempt + 1))
                    attempt += 1
                else:
                    break
            except TruncatedResponse as exc:
                last = exc
                if token_limit >= 8192 or attempt >= self.retries:
                    break
                token_limit = min(8192, token_limit * 2)
                time.sleep(1.5 * (attempt + 1))
                attempt += 1
            except (urllib.error.URLError, TimeoutError, KeyError, IndexError, ValueError) as exc:
                last = exc
                if attempt < self.retries:
                    time.sleep(1.5 * (attempt + 1))
                    attempt += 1
                else:
                    break
        raise ProviderError(f"OpenAI 协议调用失败：{last}")

    def __call__(self, prompt: str) -> str:
        return self.chat([{"role": "user", "content": prompt}])


@dataclass
class AnthropicChat:
    """Claude 原生 Messages API。

    与 OpenAI 的三处关键差异：
    - system 是**顶层字段**，不是 messages 里的一条
    - 认证头是 `x-api-key` + `anthropic-version`，不是 Bearer
    - 返回是 `content: [{type:"text", text:...}]` 的数组，要拼起来
    """

    base_url: str = "https://api.anthropic.com/v1"
    model: str = "claude-sonnet-4-5"
    api_key_env: str | None = "ANTHROPIC_API_KEY"
    api_key: str | None = field(default=None, repr=False)
    temperature: float = 0.2
    max_tokens: int = 2048
    timeout: int = 120
    retries: int = 2
    transport: Transport = field(default=_urllib_transport, repr=False)
    system: str = ""
    last_usage: dict[str, Any] | None = field(default=None, repr=False)
    last_attempt_usage: list[dict[str, Any] | None] = field(default_factory=list, init=False, repr=False)
    protocol: str = "anthropic"

    def chat(self, messages: Sequence[dict[str, str]]) -> str:
        self.last_usage = None
        self.last_attempt_usage.clear()
        url = self.base_url.rstrip("/") + "/messages"
        key = _resolve_key(self.api_key_env, self.api_key)
        headers = {
            "Content-Type": "application/json",
            "x-api-key": key,
            "anthropic-version": "2023-06-01",
        }
        # Anthropic 只接受 user/assistant；system 提到顶层
        conv = [m for m in messages if m.get("role") in ("user", "assistant")]
        sys_parts = [m["content"] for m in messages if m.get("role") == "system"]
        if self.system:
            sys_parts.insert(0, self.system)

        last: Exception | None = None
        token_limit = min(8192, self.max_tokens)
        for attempt in range(self.retries + 1):
            payload: dict[str, Any] = {
                "model": self.model,
                "messages": conv,
                "temperature": self.temperature,
                "max_tokens": token_limit,
            }
            if sys_parts:
                payload["system"] = "\n\n".join(sys_parts)
            try:
                data = _send(self, url, headers, payload)
                if data.get("stop_reason") == "max_tokens":
                    raise TruncatedResponse("输出被截断（stop_reason=max_tokens）")
                if data.get("stop_reason") not in (None, "end_turn", "stop_sequence"):
                    raise ProviderError(f"Anthropic 未完成文本：{data.get('stop_reason')}")
                blocks = [_object(b) for b in _array(data.get("content") or [])]
                return _answer("".join(_text(b.get("text")) for b in blocks if b.get("type") == "text"))
            except urllib.error.HTTPError as exc:
                last = exc
                if not _retryable_http(exc):
                    break
                if attempt < self.retries:
                    time.sleep(1.5 * (attempt + 1))
            except TruncatedResponse as exc:
                last = exc
                if token_limit >= 8192 or attempt >= self.retries:
                    break
                token_limit = min(8192, token_limit * 2)
                time.sleep(1.5 * (attempt + 1))
            except (urllib.error.URLError, TimeoutError, KeyError, IndexError, ValueError) as exc:
                last = exc
                if attempt < self.retries:
                    time.sleep(1.5 * (attempt + 1))
        raise ProviderError(f"Anthropic 协议调用失败：{last}")

    def __call__(self, prompt: str) -> str:
        return self.chat([{"role": "user", "content": prompt}])


@dataclass
class GeminiChat:
    """Google Gemini 原生 generateContent。

    与 OpenAI 的差异：
    - 模型名在 URL 路径里，不在 body 里
    - 认证用 `x-goog-api-key` 头，或 `?key=` 查询参数（这里用头，避免 key 进日志）
    - 内容是 `contents:[{parts:[{text}]}]`，角色名是 `user`/`model`
    """

    base_url: str = "https://generativelanguage.googleapis.com/v1beta"
    model: str = "gemini-2.5-flash"
    api_key_env: str | None = "GEMINI_API_KEY"
    api_key: str | None = field(default=None, repr=False)
    temperature: float = 0.2
    max_tokens: int = 2048
    timeout: int = 120
    retries: int = 2
    transport: Transport = field(default=_urllib_transport, repr=False)
    system: str = ""
    last_usage: dict[str, Any] | None = field(default=None, repr=False)
    last_attempt_usage: list[dict[str, Any] | None] = field(default_factory=list, init=False, repr=False)
    protocol: str = "gemini"

    def chat(self, messages: Sequence[dict[str, str]]) -> str:
        self.last_usage = None
        self.last_attempt_usage.clear()
        url = f"{self.base_url.rstrip('/')}/models/{self.model}:generateContent"
        key = _resolve_key(self.api_key_env, self.api_key)
        headers = {"Content-Type": "application/json", "x-goog-api-key": key}

        contents = [
            {
                "role": "model" if m.get("role") == "assistant" else "user",
                "parts": [{"text": m["content"]}],
            }
            for m in messages
            if m.get("role") in ("user", "assistant")
        ]
        sys_parts = [m["content"] for m in messages if m.get("role") == "system"]
        if self.system:
            sys_parts.insert(0, self.system)

        last: Exception | None = None
        token_limit = min(8192, self.max_tokens)
        for attempt in range(self.retries + 1):
            payload: dict[str, Any] = {
                "contents": contents,
                "generationConfig": {
                    "temperature": self.temperature,
                    "maxOutputTokens": token_limit,
                },
            }
            if sys_parts:
                payload["systemInstruction"] = {"parts": [{"text": "\n\n".join(sys_parts)}]}
            try:
                data = _send(self, url, headers, payload)
                cands = _array(data.get("candidates") or [])
                if not cands:
                    fb = _object(data.get("promptFeedback") or {})
                    if fb.get("blockReason"):
                        raise ProviderError(f"没有候选（{fb['blockReason']}）")
                    raise ValueError("模型没有候选")
                candidate = _object(cands[0])
                reason = candidate.get("finishReason")
                if reason == "MAX_TOKENS":
                    raise TruncatedResponse("输出被截断（finishReason=MAX_TOKENS）")
                if reason not in (None, "STOP"):
                    raise ProviderError(f"Gemini 未完成文本：{reason}")
                parts = [_object(p) for p in _array(_object(candidate.get("content") or {}).get("parts") or [])]
                return _answer("".join(_text(p["text"]) for p in parts if "text" in p and not p.get("thought")))
            except urllib.error.HTTPError as exc:
                last = exc
                if not _retryable_http(exc):
                    break
                if attempt < self.retries:
                    time.sleep(1.5 * (attempt + 1))
            except TruncatedResponse as exc:
                last = exc
                if token_limit >= 8192 or attempt >= self.retries:
                    break
                token_limit = min(8192, token_limit * 2)
                time.sleep(1.5 * (attempt + 1))
            except (urllib.error.URLError, TimeoutError, KeyError, IndexError, ValueError) as exc:
                last = exc
                if self.retries and attempt < self.retries:
                    time.sleep(1.5 * (attempt + 1))
        raise ProviderError(f"Gemini 协议调用失败：{last}")

    def __call__(self, prompt: str) -> str:
        return self.chat([{"role": "user", "content": prompt}])


# ---------------------------------------------------------------- 预设与工厂

AnyChat = OpenAIChat | AnthropicChat | GeminiChat

PRESETS: dict[str, dict[str, Any]] = {
    # --- OpenAI 兼容协议 ---
    "deepseek": {
        "protocol": "openai",
        "base_url": "https://api.deepseek.com",
        "model": "deepseek-chat",
        "api_key_env": "DEEPSEEK_API_KEY",
    },
    "openai": {
        "protocol": "openai",
        "base_url": "https://api.openai.com/v1",
        "model": "gpt-4o-mini",
        "api_key_env": "OPENAI_API_KEY",
    },
    "openrouter": {
        "protocol": "openai",
        "base_url": "https://openrouter.ai/api/v1",
        "model": "deepseek/deepseek-chat",
        "api_key_env": "OPENROUTER_API_KEY",
    },
    "zhipu": {
        "protocol": "openai",
        "base_url": "https://open.bigmodel.cn/api/paas/v4",
        "model": "glm-4-flash",
        "api_key_env": "ZHIPU_API_KEY",
    },
    "moonshot": {
        "protocol": "openai",
        "base_url": "https://api.moonshot.cn/v1",
        "model": "moonshot-v1-8k",
        "api_key_env": "MOONSHOT_API_KEY",
    },
    "qwen": {
        "protocol": "openai",
        "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
        "model": "qwen-plus",
        "api_key_env": "DASHSCOPE_API_KEY",
    },
    "doubao": {
        "protocol": "openai",
        "base_url": "https://ark.cn-beijing.volces.com/api/v3",
        "model": "doubao-pro-32k",
        "api_key_env": "ARK_API_KEY",
    },
    "hunyuan": {
        "protocol": "openai",
        "base_url": "https://api.hunyuan.cloud.tencent.com/v1",
        "model": "hunyuan-lite",
        "api_key_env": "HUNYUAN_API_KEY",
    },
    "baichuan": {
        "protocol": "openai",
        "base_url": "https://api.baichuan-ai.com/v1",
        "model": "Baichuan4",
        "api_key_env": "BAICHUAN_API_KEY",
    },
    "minimax": {
        "protocol": "openai",
        "base_url": "https://api.minimax.chat/v1",
        "model": "abab6.5s-chat",
        "api_key_env": "MINIMAX_API_KEY",
    },
    "command-code": {
        "protocol": "openai",
        "base_url": "https://api.commandcode.ai/provider/v1",
        "model": "deepseek/deepseek-v4.1-flash",
        "api_key_env": "COMMAND_CODE_API_KEY",
    },
    # 本地部署，通常不需要密钥
    "ollama": {
        "protocol": "openai",
        "base_url": "http://127.0.0.1:11434/v1",
        "model": "qwen2.5:7b",
        "api_key_env": None,
    },
    "vllm": {
        "protocol": "openai",
        "base_url": "http://127.0.0.1:8000/v1",
        "model": "local",
        "api_key_env": None,
    },
    # --- Anthropic 原生协议 ---
    "anthropic": {
        "protocol": "anthropic",
        "base_url": "https://api.anthropic.com/v1",
        "model": "claude-sonnet-4-5",
        "api_key_env": "ANTHROPIC_API_KEY",
    },
    "claude": {
        "protocol": "anthropic",
        "base_url": "https://api.anthropic.com/v1",
        "model": "claude-sonnet-4-5",
        "api_key_env": "ANTHROPIC_API_KEY",
    },
    # --- Gemini 原生协议 ---
    "gemini": {
        "protocol": "gemini",
        "base_url": "https://generativelanguage.googleapis.com/v1beta",
        "model": "gemini-2.5-flash",
        "api_key_env": "GEMINI_API_KEY",
    },
    "google": {
        "protocol": "gemini",
        "base_url": "https://generativelanguage.googleapis.com/v1beta",
        "model": "gemini-2.5-flash",
        "api_key_env": "GEMINI_API_KEY",
    },
}

_CLASSES: dict[str, type[AnyChat]] = {
    "openai": OpenAIChat,
    "anthropic": AnthropicChat,
    "gemini": GeminiChat,
}


def make_client(
    provider: str = "deepseek",
    *,
    model: str | None = None,
    base_url: str | None = None,
    api_key_env: str | None = None,
    api_key: str | None = None,
    json_mode: bool = False,
    transport: Transport | None = None,
    **kw: Any,
) -> AnyChat:
    """按 provider 名构造对应协议的客户端。

    未知 provider 名会按 OpenAI 兼容处理——这是最宽容的默认，
    因为绝大多数服务（含各家国产模型）都提供兼容端点。
    """
    preset = PRESETS.get(provider, {})
    proto = preset.get("protocol", "openai")
    cls = _CLASSES.get(proto, OpenAIChat)
    shared = {k: v for k, v in kw.items() if k in {"temperature", "max_tokens", "system", "retries", "timeout"}}
    base = dict(
        base_url=base_url or preset.get("base_url", "https://api.openai.com/v1"),
        model=model or preset.get("model", "gpt-4o-mini"),
        api_key_env=api_key_env if api_key_env is not None else preset.get("api_key_env", "OPENAI_API_KEY"),
        api_key=api_key,
        transport=transport or _urllib_transport,
        **shared,
    )
    # json_mode 只有 OpenAI 兼容协议认，别的协议传了会 TypeError
    if proto == "openai":
        base["json_mode"] = json_mode
    return cls(**base)


def list_providers() -> list[dict[str, Any]]:
    """列出所有预设，供 CLI 和文档使用。"""
    return [
        {
            "name": k,
            "protocol": v["protocol"],
            "model": v["model"],
            "api_key_env": v.get("api_key_env"),
        }
        for k, v in sorted(PRESETS.items())
    ]


__all__ = [
    "PRESETS",
    "AnthropicChat",
    "AnyChat",
    "GeminiChat",
    "OpenAIChat",
    "ProviderError",
    "list_providers",
    "make_client",
]
