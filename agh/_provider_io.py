"""Shared response validation and retry classification for provider adapters."""

from __future__ import annotations

import urllib.error
from typing import Any


class TruncatedResponse(ValueError):
    """A response hit its output budget; retry only with a larger budget."""


def _retryable_http(exc: urllib.error.HTTPError) -> bool:
    return exc.code in (408, 429) or 500 <= exc.code < 600


def _object(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ValueError("响应不是 JSON 对象")
    return value


def _array(value: Any) -> list[Any]:
    if not isinstance(value, list):
        raise ValueError("响应不是 JSON 数组")
    return value


def _text(value: Any) -> str:
    if not isinstance(value, str):
        raise ValueError("响应文本字段类型错误")
    return value


def _answer(value: Any) -> str:
    if not _text(value).strip():
        raise ValueError("模型没有返回有效文本")
    return value


def reported_tokens(protocol: str, usage: dict[str, Any] | None) -> int | None:
    """Return provider-reported total or None where the count is incomplete."""
    if not isinstance(usage, dict):
        return None
    if protocol == "anthropic":
        counts = [
            usage.get("input_tokens"),
            usage.get("output_tokens"),
            usage.get("cache_creation_input_tokens", 0),
            usage.get("cache_read_input_tokens", 0),
        ]
    elif protocol == "gemini":
        counts = [usage.get("totalTokenCount")]
    elif protocol == "openai":
        counts = (
            [usage.get("total_tokens")]
            if "total_tokens" in usage
            else [usage.get("prompt_tokens"), usage.get("completion_tokens")]
        )
    else:
        return None
    if any(type(value) is not int or value < 0 for value in counts):
        return None
    return sum(counts)
