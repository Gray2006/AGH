"""蜂巢格的 LLM 适配：一格 = 一个视角 + 一次结构化读法。

与 `llm.py` 同样的分工——这里不写网络代码，调用方给 `complete(prompt) -> str`，
本层负责拼提示、抽 JSON、校验形状。解析失败抛 `ReadingError`，由链把这一格记为失败，
不会带走整条链。

提示词里刻意**不给答案、不给别的格子的读法**：格子之间只通过母体的合并结果间接耦合，
这是「独立视角」的前提；如果格子互相看得到彼此，就退化成一次协商，冲突信号会被抹平。
"""

from __future__ import annotations

import json
import math
import re
from collections.abc import Callable
from dataclasses import dataclass

from .hive import Frame, GestaltReading

Completion = Callable[[str], str]


class ReadingError(ValueError):
    """一格没给出合形状的读法。保留原文，便于换模型或重试。"""

    def __init__(self, message: str, *, raw: str = "") -> None:
        super().__init__(message)
        self.raw = raw


READING_FIELDS = (
    "figure: 你认为当前景的项（字符串数组，3-6 项）",
    "ground: 你认为退为背景的项（字符串数组，0-4 项）",
    "gaps: 你认为还没闭合的地方（字符串数组，0-4 项）",
    "closure: 这个整体你判断闭合了多少（0 到 1）",
    'features: 可核对的结构标签，用已出现的项名拼，形如 "a-b" 或 "a"（字符串数组）',
    "summary: 一句话说明你为什么这么划分图形与背景",
)


def build_reading_prompt(material: str, frame: Frame) -> str:
    """把材料与视角写成一次读法的指令。项名必须取自材料，否则无法合并。"""
    return "\n".join(
        [
            "你在做一次格式塔读法：不是回答问题，是报告你看见的形状。",
            "",
            f"视角：{frame.principle}（{frame.name}）",
            f"- 优先当前景的：{frame.figure_hint}",
            f"- 先退为背景的：{frame.ground_hint}",
            f"- 这一眼要回答：{frame.question}",
            "",
            "材料：",
            material,
            "",
            "规则：",
            "1. figure / ground / gaps 里的每一项都要是材料里**原样出现过**的短名（标识符、文件名、概念名），",
            "   不要改写、不要翻译、不要自造。合并时按字面比对，写错一个字符就等于没看见。",
            "2. 同一个项不要同时放进 figure 和 ground——除非你确实认为它两可，那就放 gaps 并说明。",
            "3. 只报告形状，不要下结论、不要给修复建议。",
            "4. 只输出 JSON 对象，不要代码围栏之外的解释。",
            "",
            "输出字段：",
            *[f"- {field}" for field in READING_FIELDS],
        ]
    )


def _grounded(material: str, value: str) -> bool:
    """Literal witness; Latin short names must also respect identifier boundaries."""
    start = r"(?<![A-Za-z0-9_])" if re.match(r"[A-Za-z0-9_]", value) else ""
    end = r"(?![A-Za-z0-9_])" if re.search(r"[A-Za-z0-9_]$", value) else ""
    return re.search(start + re.escape(value) + end, material) is not None


def _feature_grounded(material: str, value: str) -> bool:
    if _grounded(material, value):
        return True
    # Features may combine two literal witnesses with a hyphen. This validates
    # names, not that the claimed relation itself is factually established.
    for i, char in enumerate(value):
        if char == "-":
            left, right = value[:i].strip(), value[i + 1 :].strip()
            if left and right and _grounded(material, left) and _grounded(material, right):
                return True
    return False


def _as_str_tuple(data: dict, key: str, *, material: str, raw: str) -> tuple[str, ...]:
    value = data.get(key, [])
    if not isinstance(value, list):
        raise ReadingError(f"{key} 必须是字符串数组，得到 {type(value).__name__}", raw=raw)
    check = _feature_grounded if key == "features" else _grounded
    out: list[str] = []
    # Validate all items even past the output cap; no silent acceptance of bad shapes.
    for item in value:
        if not isinstance(item, str) or not item.strip():
            raise ReadingError(f"{key} 必须只包含非空字符串", raw=raw)
        text = item.strip()
        if not check(material, text):
            raise ReadingError(f"{key} 含有材料中没有的项", raw=raw)
        if text not in out:
            out.append(text)
    return tuple(out)


@dataclass(frozen=True)
class LlmHiveWorker:
    """一个 LLM 格子。同一个 worker 会被喂不同 frame，因此视角才是变量。"""

    name: str
    complete: Completion
    max_figure: int = 6
    max_gaps: int = 4

    def __post_init__(self) -> None:
        for name in ("max_figure", "max_gaps"):
            value = getattr(self, name)
            if type(value) is not int or value < 0:
                raise ValueError(f"{name} must be a nonnegative integer")

    def read(self, material: str, frame: Frame) -> GestaltReading:
        raw = self.complete(build_reading_prompt(material, frame))
        if not isinstance(raw, str):
            raise ReadingError("模型必须返回字符串")
        data = _extract(raw)
        if not isinstance(data, dict):
            raise ReadingError("顶层必须是 JSON 对象", raw=raw)
        required = {"figure", "closure"}
        allowed = required | {"ground", "gaps", "features", "summary"}
        if not required <= data.keys() or data.keys() - allowed:
            raise ReadingError("缺少必需字段或出现了未知字段", raw=raw)
        closure = data["closure"]
        if isinstance(closure, bool) or not isinstance(closure, (float, int)):
            raise ReadingError("closure 必须是有限数字", raw=raw)
        try:
            closure_value = float(closure)
        except (OverflowError, ValueError) as exc:
            raise ReadingError("closure 必须是有限数字", raw=raw) from exc
        if not math.isfinite(closure_value):
            raise ReadingError("closure 必须是有限数字", raw=raw)
        figure = _as_str_tuple(data, "figure", material=material, raw=raw)
        ground = _as_str_tuple(data, "ground", material=material, raw=raw)
        if set(figure) & set(ground):
            raise ReadingError("同一个项不能同时放入 figure 和 ground", raw=raw)
        summary = data.get("summary", "")
        if not isinstance(summary, str):
            raise ReadingError("summary 必须是字符串", raw=raw)
        return GestaltReading(
            cell=self.name,
            frame=frame.name,
            principle=frame.principle,
            figure=figure[: self.max_figure],
            ground=ground[: self.max_figure],
            gaps=_as_str_tuple(data, "gaps", material=material, raw=raw)[: self.max_gaps],
            # Keep the documented legacy finite-value clamp; reject nonfinite
            # or nonnumeric input instead of treating it as a closed reading.
            closure=min(1.0, max(0.0, closure_value)),
            features=_as_str_tuple(data, "features", material=material, raw=raw)[:12],
            summary=summary[:400],
        )


def _extract(text: str) -> object:
    from .llm import ChildOutputError, extract_json

    try:
        return extract_json(text)
    except ChildOutputError as exc:
        raise ReadingError(str(exc), raw=text) from exc


def reading_schema() -> dict:
    """给 `json_mode` 端点用的形状说明；也是文档里「一格该回什么」的唯一来源。"""
    return {
        "type": "object",
        "required": ["figure", "closure"],
        "additionalProperties": False,
        "properties": {
            "figure": {"type": "array", "items": {"type": "string"}},
            "ground": {"type": "array", "items": {"type": "string"}},
            "gaps": {"type": "array", "items": {"type": "string"}},
            "closure": {"type": "number", "minimum": 0, "maximum": 1},
            "features": {"type": "array", "items": {"type": "string"}},
            "summary": {"type": "string"},
        },
    }


def describe_frame(frame: Frame) -> str:
    return json.dumps(
        {
            "name": frame.name,
            "principle": frame.principle,
            "question": frame.question,
        },
        ensure_ascii=False,
    )


__all__ = [
    "LlmHiveWorker",
    "ReadingError",
    "build_reading_prompt",
    "describe_frame",
    "reading_schema",
]
