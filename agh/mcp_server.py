"""MCP server：把 AGH 的蜂巢链暴露给 Claude Desktop / Cursor 等支持 MCP 的软件。

## 这解决什么

`providers.py` 解决的是「AGH 调用模型」。这个模块解决相反的方向：
**「模型所在的软件调用 AGH」**。

两者互为镜像，缺一不可：

    AGH      -> 模型    providers.py   （AGH 出主意时问模型）
    软件/模型 -> AGH    本模块          （软件让 AGH 干活）

## 为什么手写而不用官方 SDK

官方 `mcp` 包不是本项目依赖，装了会污染 `dependencies`。
MCP 的 stdio 传输就是「一行一个 JSON-RPC 2.0 对象」，读写标准输入输出即可，
协议面在本项目用到的子集内很小（initialize / tools/list / tools/call）。
手写约 200 行，换来零依赖——这符合本项目「知识源必须可审计」的一贯取舍。

## 协议范围

实现 MCP 2024-11-05 的必要子集：

- `initialize`            握手，返回协议版本与服务能力
- `notifications/initialized`  通知，无响应
- `tools/list`            列出工具
- `tools/call`            调用工具
- `ping`                  探活

未实现（明确不支持，收到会回 `-32601`）：
resources / prompts / sampling / roots。

## 用法

在 Claude Desktop 的 `claude_desktop_config.json` 里：

    {
      "mcpServers": {
        "agh": {
          "command": "python",
          "args": ["-m", "agh.mcp_server"],
          "env": {"AGH_KB": "G:/DeepSeek/工作区/AGH/agh/docs/kb-real.jsonl"}
        }
      }
    }

或命令行直接跑：`agh mcp`（见 cli.py）。

## 边界

- 工具是**只读的推理**：不写文件、不改配置、不发网络请求。
  唯一的外部输入是环境变量 `AGH_KB` 指向的知识库文件。
- 所有输出是可 JSON 序列化的字典，不返回裸对象。
- 未知工具、参数类型错、内部异常都转成 `isError` 结果，不让服务崩掉。
"""

from __future__ import annotations

import json
import os
import sys
from collections import Counter
from collections.abc import Callable, Iterable, Iterator
from pathlib import Path
from typing import Any

from . import __version__
from .hive import HiveConfig, material_digest, run_hive_chain
from .hive_adaptive import AdaptiveHiveConfig, run_adaptive_hive
from .hive_kb import FileSource
from .hive_learn import run_learning_chain
from .hive_rule import MechanicalWorker

PROTOCOL_VERSION = "2024-11-05"
SERVER_NAME = "agh"
SERVER_VERSION = __version__

# 工具返回给模型的最大字符数。超过就截断并标记，避免撑爆对方上下文。
MAX_TEXT = 12_000
MAX_MATERIAL_CHARS = 250_000
MAX_REQUEST_CHARS = 2_000_000


# ---------------------------------------------------------------- 工具实现


def _kb_path() -> Path | None:
    """知识库路径，按以下顺序找第一个存在的：

    1. 环境变量 `AGH_KB`（用户显式指定，优先级最高）
    2. 包内数据 `agh/data/kb-real.jsonl`（pip 安装后的位置）
    3. 仓库内 `docs/kb-real.jsonl`（从源码目录跑时）

    找不到就返回 None——学习工具会退回 NullSource 语义（查不到知识），
    而不是报错。理由是「没有知识库」应当降级，不该让整个服务不可用。
    """
    env = os.environ.get("AGH_KB", "").strip()
    if env:
        p = Path(env)
        return p if p.is_file() else None
    here = Path(__file__).resolve().parent
    for candidate in (here / "data" / "kb-real.jsonl", here.parent / "docs" / "kb-real.jsonl"):
        if candidate.is_file():
            return candidate
    return None


def _truncate(text: str, limit: int = MAX_TEXT) -> str:
    if len(text) <= limit:
        return text
    return text[:limit] + f"\n…（已截断，原文 {len(text)} 字符）"


def _material(args: dict[str, Any], allowed: set[str]) -> str:
    if any(key not in allowed for key in args):
        raise ValueError("工具含未声明参数")
    material = args.get("material")
    if not isinstance(material, str) or not material.strip():
        raise ValueError("material 必须是非空字符串")
    if len(material) > MAX_MATERIAL_CHARS:
        raise ValueError(f"material 超过 {MAX_MATERIAL_CHARS} 字符上限")
    return material.strip()


def _rounds(args: dict[str, Any], key: str, maximum: int) -> int:
    value = args.get(key, 3)
    if type(value) is not int or not 1 <= value <= maximum:
        raise ValueError(f"{key} 必须是 1..{maximum} 的整数")
    return value


def _clip(value: Any, items: int, chars: int, depth: int = 0) -> Any:
    if depth >= 8 and isinstance(value, (list, dict)):
        return [] if isinstance(value, list) else {}
    if isinstance(value, str):
        return value[:chars]
    if isinstance(value, list):
        return [_clip(v, items, chars, depth + 1) for v in value[:items]]
    if isinstance(value, dict):
        return {k: _clip(v, items, chars, depth + 1) for k, v in list(value.items())[:items]}
    return value


def _payload_result(payload: dict[str, Any]) -> dict[str, Any]:
    """Keep MCP text valid JSON even when the full inference is oversized."""
    text = json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False)
    if len(text) > MAX_TEXT:
        original_chars = len(text)
        compact = json.dumps(payload, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
        if len(compact) <= MAX_TEXT:
            text = compact
        else:
            for items, chars in ((64, 1024), (16, 384), (4, 160), (1, 80), (0, 0)):
                preview = {k: _clip(v, items, chars) for k, v in payload.items()}
                truncated_fields = [k for k in payload if preview[k] != payload[k]]
                preview.update(
                    truncated=True,
                    original_chars=original_chars,
                    truncated_fields=truncated_fields,
                    original_list_counts={k: len(v) for k, v in payload.items() if isinstance(v, list)},
                )
                text = json.dumps(preview, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
                if len(text) <= MAX_TEXT:
                    break
            else:
                # The declared tool results have a fixed finite set of keys.
                text = json.dumps({"truncated": True, "original_chars": original_chars}, separators=(",", ":"))
    return {"content": [{"type": "text", "text": text}]}


def tool_read_material(args: dict[str, Any]) -> dict[str, Any]:
    """跑一次蜂巢链，返回合并后的整体理解与未闭合缺口。

    这是最基础的工具：给一段材料，让五个格式塔视角各读一遍，
    再按冲突和共有缺口合并——不是取并集。
    """
    material = _material(args, {"material", "rounds", "adaptive"})
    rounds = _rounds(args, "rounds", 8)
    adaptive = args.get("adaptive", False)
    if type(adaptive) is not bool:
        raise ValueError("adaptive 必须是布尔值")
    worker = MechanicalWorker()
    if adaptive:
        report = run_adaptive_hive(
            material, worker, adaptive=AdaptiveHiveConfig(max_reads=rounds, max_rounds=rounds)
        )
        n_rounds = report.attempted_reads
        gap_trace = None  # adaptive trace lists routing decisions, not fixed-round gaps
    else:
        report = run_hive_chain(material, [worker], cfg=HiveConfig(max_rounds=rounds))
        n_rounds = len(report.rounds)
        gap_trace = report.gap_trace
    final = report.final

    payload = {
        "mode": "adaptive" if adaptive else "fixed",
        "foreground": list(final.agreed_figure),
        "all_foreground": list(final.foreground),
        "contested": list(final.contested),
        "open_gaps": list(final.open_gaps),
        "consensus": round(final.consensus, 4),
        "entropy": round(final.entropy, 4),
        "ambiguous": final.ambiguous,
        "rounds": n_rounds,
        "closed_reason": report.closed_reason,
        "converged": report.converged,
        "reads": report.reads,
        "attempted_reads": report.attempted_reads,
        "failed_reads": report.failed_reads,
        "gap_trace": gap_trace,
        "scope": "mechanical_structure_not_verified_truth",
        "failures": list(report.failures),
    }
    return _payload_result(payload)


def tool_learn(args: dict[str, Any]) -> dict[str, Any]:
    """跑学习回路：读材料 -> 找缺口 -> 查知识库 -> 产生新疑问 -> 带着新知识再读。"""
    material = _material(args, {"material", "max_rounds", "refresh_final"})
    max_rounds = _rounds(args, "max_rounds", 6)
    refresh_final = args.get("refresh_final", False)
    if type(refresh_final) is not bool:
        raise ValueError("refresh_final 必须是布尔值")

    kb = _kb_path()
    source: Any
    kb_note = ""
    if kb is None:
        from .hive_learn import NullSource

        source = NullSource()
        kb_note = "未找到知识库（设置 AGH_KB 环境变量），本轮只能发现缺口、学不到知识。"
    else:
        source = FileSource(str(kb))
        kb_note = "本地知识库已加载。"

    report = run_learning_chain(
        material,
        [MechanicalWorker()],
        source,
        cfg=HiveConfig(max_rounds=3),
        max_learn_rounds=max_rounds,
        refresh_final=refresh_final,
    )

    rounds = [
        {
            "index": i,
            "query": r.query,
            "gaps": list(r.gaps),
            "fetched": list(r.fetched),
            "applied": list(r.applied),
            "evidence_status_counts": dict(Counter(record.status for record in r.evidence)),
            "new_questions": list(r.new_questions),
            "followup": r.followup,
            "stagnant": r.stagnant,
        }
        for i, r in enumerate(report.rounds)
    ]
    payload = {
        "note": kb_note,
        "rounds": rounds,
        "learned": list(report.learned),
        "verified": list(report.verified),
        "pending": list(report.pending),
        "final_is_current": report.final_is_current,
        "final_read_reason": report.final_read_reason,
        "read_passes": report.read_passes,
        "retrieval_calls": report.retrieval_calls,
        "extra_final_read": report.extra_final_read,
        "attempted_reads": report.attempted_reads,
        "failed_reads": report.failed_reads,
        "last_read_material_sha256": (
            material_digest(report.final_material) if report.final_material is not None else None
        ),
        "enriched_material_sha256": material_digest(report.material),
        "verification_scope": "local_retrieved_context_not_verified_facts",
        "questions": list(report.questions),
        "closed_reason": report.closed_reason,
        "material_grew_by": len(report.material) - len(material),
        "final_material": _truncate(report.material, 3000),
    }
    return _payload_result(payload)


def tool_gaps(args: dict[str, Any]) -> dict[str, Any]:
    """只做缺口检测：这份材料里哪些地方「有零件但没说清怎么衔接」。

    比 tool_learn 轻——不查知识库，只用本地判断。
    """
    material = _material(args, {"material"})

    report = run_hive_chain(material, [MechanicalWorker()], cfg=HiveConfig(max_rounds=2))
    final = report.final
    from .hive_gap import filter_gaps

    raw = tuple(final.open_gaps)
    kept = filter_gaps(raw, material) if raw else ()
    payload = {
        "raw_gaps": list(raw),
        "filtered_gaps": list(kept),
        "note": ("raw 含背景噪声（`今天`、`两版`），filtered 是剔除背景句后的结果，拿去检索应当用 filtered。"),
        "contested": list(final.contested),
        "rounds": len(report.rounds),
        "closed_reason": report.closed_reason,
    }
    return _payload_result(payload)


TOOLS: list[dict[str, Any]] = [
    {
        "name": "agh_read",
        "description": (
            "用格式塔蜂巢读一段材料：五个视角（邻近/相似/连续/闭合/图形-背景）"
            "各读一遍完整材料，再按冲突和共有缺口合并。返回整体图景(foreground)、"
            "有争议的部分(contested)、未闭合的缺口(open_gaps)。"
            "适合需要「整体结构」而不是「要点列表」的场合。adaptive=true 启用有界增量视角；"
            "foreground 保留历史共识口径，all_foreground 是完整结构候选。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "material": {"type": "string", "maxLength": MAX_MATERIAL_CHARS, "description": "要读的材料全文"},
                "rounds": {
                    "type": "integer",
                    "description": "最多读几轮，默认 3，范围 1..8",
                    "minimum": 1,
                    "maximum": 8,
                },
                "adaptive": {"type": "boolean", "description": "可选低成本视角路由；rounds 此时限制读取尝试数"},
            },
            "required": ["material"],
            "additionalProperties": False,
        },
    },
    {
        "name": "agh_learn",
        "description": (
            "主动学习：读材料 -> 发现缺口 -> 查知识库 -> 产生新疑问 -> 带着新知识再读。"
            "每一轮的检索词来自上一轮的疑问。返回新应用的上下文、证据状态及是否已重读；"
            "本地检索文本不等于核实事实。"
            "需要知识库，用环境变量 AGH_KB 指定；未指定则只能发现缺口。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "material": {"type": "string", "maxLength": MAX_MATERIAL_CHARS, "description": "初始材料全文"},
                "max_rounds": {
                    "type": "integer",
                    "description": "最多迭代几轮，默认 3，范围 1..6",
                    "minimum": 1,
                    "maximum": 6,
                },
                "refresh_final": {"type": "boolean", "description": "最后新增材料时额外做一次有限本地读取"},
            },
            "required": ["material"],
            "additionalProperties": False,
        },
    },
    {
        "name": "agh_gaps",
        "description": (
            "只做缺口检测，不查知识库。返回原始缺口(raw_gaps)与剔除背景噪声后的"
            "缺口(filtered_gaps)。用于快速判断一份材料「哪里没说清」而不去检索。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "material": {"type": "string", "maxLength": MAX_MATERIAL_CHARS, "description": "要检查的材料全文"},
            },
            "required": ["material"],
            "additionalProperties": False,
        },
    },
]

_HANDLERS: dict[str, Callable[[dict[str, Any]], dict[str, Any]]] = {
    "agh_read": tool_read_material,
    "agh_learn": tool_learn,
    "agh_gaps": tool_gaps,
}


# ---------------------------------------------------------------- JSON-RPC


def _ok(id_: Any, result: Any) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": id_, "result": result}


def _err(id_: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": id_, "error": {"code": code, "message": message}}


def handle(req: dict[str, Any]) -> dict[str, Any] | None:
    """Process named JSON-RPC 2.0 requests; valid notifications are silent."""
    if not isinstance(req, dict):
        return _err(None, -32600, "请求必须是对象")
    method = req.get("method")
    id_ = req.get("id")
    if req.get("jsonrpc") != "2.0" or not isinstance(method, str) or not method:
        return _err(None, -32600, "无效 JSON-RPC 2.0 请求")
    if "id" in req and id_ is not None and type(id_) not in (int, str):
        return _err(None, -32600, "无效请求 id")
    if "id" not in req or method in ("notifications/initialized", "initialized"):
        # Notifications cannot trigger a long-running tool call or emit a
        # spurious null-id response that would confuse stdio clients.
        return None
    params = req.get("params", {})
    if not isinstance(params, dict):
        return _err(id_, -32602, "params 必须是对象")
    if method == "initialize":
        return _ok(
            id_,
            {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
            },
        )
    if method == "ping":
        return _ok(id_, {})
    if method == "tools/list":
        return _ok(id_, {"tools": TOOLS})
    if method == "tools/call":
        name = params.get("name")
        args = params.get("arguments", {})
        if not isinstance(name, str) or name not in _HANDLERS:
            return _err(id_, -32602, "未知或无效工具名")
        if not isinstance(args, dict):
            return _err(id_, -32602, "arguments 必须是对象")
        try:
            result = _HANDLERS[name](args)
        except (ValueError, TypeError) as exc:
            return _ok(
                id_,
                {
                    "content": [{"type": "text", "text": f"参数错误或数据无效：{_truncate(str(exc), 500)}"}],
                    "isError": True,
                },
            )
        except Exception as exc:  # A tool failure must not crash the server.
            return _ok(
                id_,
                {
                    "content": [{"type": "text", "text": f"内部错误：{type(exc).__name__}；请检查本地输入及配置"}],
                    "isError": True,
                },
            )
        return _ok(id_, result)
    return _err(id_, -32601, f"未实现的方法: {_truncate(method, 100)}")


def _bounded_stdin() -> Iterator[str | None]:
    """Drain an oversized line without loading the full untrusted request."""
    while True:
        line = sys.stdin.readline(MAX_REQUEST_CHARS + 1)
        if not line:
            return
        if len(line) > MAX_REQUEST_CHARS and not line.endswith("\n"):
            while line and not line.endswith("\n"):
                line = sys.stdin.readline(MAX_REQUEST_CHARS + 1)
            yield None
        else:
            yield line


def _parse_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("重复 JSON 字段")
        result[key] = value
    return result


def _reject_constant(value: str):
    raise ValueError(f"非法 JSON 数字 {value}")


def serve(lines: Iterable[str] | None = None, out: Any = None) -> int:
    """Stdio main loop, one JSON-RPC message on each line."""
    src = _bounded_stdin() if lines is None else lines
    dst = sys.stdout if out is None else out
    for raw in src:
        if raw is None or len(raw) > MAX_REQUEST_CHARS:
            resp = _err(None, -32600, "请求超过字符上限")
        else:
            line = raw.strip()
            if not line:
                continue
            try:
                req = json.loads(line, object_pairs_hook=_parse_object, parse_constant=_reject_constant)
                resp = handle(req)
            except (ValueError, RecursionError):
                resp = _err(None, -32700, "JSON 解析失败")
        if resp is not None:
            try:
                serialized = json.dumps(resp, ensure_ascii=False, allow_nan=False)
            except (ValueError, TypeError, RecursionError):
                serialized = json.dumps(_err(None, -32603, "结果无法序列化"), ensure_ascii=False)
            dst.write(serialized + "\n")
            dst.flush()
    return 0


def main() -> int:
    return serve()


__all__ = ["TOOLS", "handle", "main", "serve"]


if __name__ == "__main__":
    raise SystemExit(main())
