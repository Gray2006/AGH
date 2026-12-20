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
from collections.abc import Callable, Iterable
from pathlib import Path
from typing import Any

from .hive import HiveConfig, run_hive_chain
from .hive_kb import FileSource
from .hive_learn import run_learning_chain
from .hive_rule import MechanicalWorker

PROTOCOL_VERSION = "2024-11-05"
SERVER_NAME = "agh"
SERVER_VERSION = "5.13.0"

# 工具返回给模型的最大字符数。超过就截断并标记，避免撑爆对方上下文。
MAX_TEXT = 12_000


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
        return p if p.exists() else None
    here = Path(__file__).resolve().parent
    for candidate in (here / "data" / "kb-real.jsonl", here.parent / "docs" / "kb-real.jsonl"):
        if candidate.exists():
            return candidate
    return None


def _truncate(text: str, limit: int = MAX_TEXT) -> str:
    if len(text) <= limit:
        return text
    return text[:limit] + f"\n…（已截断，原文 {len(text)} 字符）"


def tool_read_material(args: dict[str, Any]) -> dict[str, Any]:
    """跑一次蜂巢链，返回合并后的整体理解与未闭合缺口。

    这是最基础的工具：给一段材料，让五个格式塔视角各读一遍，
    再按冲突和共有缺口合并——不是取并集。
    """
    material = str(args.get("material", "")).strip()
    if not material:
        raise ValueError("material 不能为空")
    rounds = int(args.get("rounds", 3))
    if not 1 <= rounds <= 8:
        raise ValueError("rounds 需在 1..8 之间")

    cfg = HiveConfig(max_rounds=rounds)
    report = run_hive_chain(material, [MechanicalWorker()], cfg=cfg)
    final = report.final

    payload = {
        "foreground": list(final.agreed_figure),
        "contested": list(final.contested),
        "open_gaps": list(final.open_gaps),
        "consensus": round(final.consensus, 4),
        "entropy": round(final.entropy, 4),
        "ambiguous": final.ambiguous,
        "rounds": len(report.rounds),
        "closed_reason": report.closed_reason,
        "reads": report.reads,
        "gap_trace": report.gap_trace,
        "failures": list(report.failures),
    }
    text = json.dumps(payload, ensure_ascii=False, indent=2)
    return {"content": [{"type": "text", "text": _truncate(text)}]}


def tool_learn(args: dict[str, Any]) -> dict[str, Any]:
    """跑学习回路：读材料 -> 找缺口 -> 查知识库 -> 产生新疑问 -> 带着新知识再读。"""
    material = str(args.get("material", "")).strip()
    if not material:
        raise ValueError("material 不能为空")
    max_rounds = int(args.get("max_rounds", 3))
    if not 1 <= max_rounds <= 6:
        raise ValueError("max_rounds 需在 1..6 之间")

    kb = _kb_path()
    source: Any
    kb_note = ""
    if kb is None:
        from .hive_learn import NullSource

        source = NullSource()
        kb_note = "未找到知识库（设置 AGH_KB 环境变量），本轮只能发现缺口、学不到知识。"
    else:
        source = FileSource(str(kb))
        kb_note = f"知识库：{kb}"

    report = run_learning_chain(
        material,
        [MechanicalWorker()],
        source,
        cfg=HiveConfig(max_rounds=3),
        max_learn_rounds=max_rounds,
    )

    rounds = [
        {
            "index": i,
            "query": r.query,
            "gaps": list(r.gaps),
            "fetched": list(r.fetched),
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
        "questions": list(report.questions),
        "closed_reason": report.closed_reason,
        "material_grew_by": len(report.material) - len(material),
        "final_material": _truncate(report.material, 3000),
    }
    text = json.dumps(payload, ensure_ascii=False, indent=2)
    return {"content": [{"type": "text", "text": _truncate(text)}]}


def tool_gaps(args: dict[str, Any]) -> dict[str, Any]:
    """只做缺口检测：这份材料里哪些地方「有零件但没说清怎么衔接」。

    比 tool_learn 轻——不查知识库，只用本地判断。
    """
    material = str(args.get("material", "")).strip()
    if not material:
        raise ValueError("material 不能为空")

    report = run_hive_chain(material, [MechanicalWorker()], cfg=HiveConfig(max_rounds=2))
    final = report.final
    from .hive_gap import filter_gaps

    raw = tuple(final.open_gaps)
    kept = filter_gaps(raw, material) if raw else ()
    payload = {
        "raw_gaps": list(raw),
        "filtered_gaps": list(kept),
        "note": (
            "raw 含背景噪声（`今天`、`两版`），filtered 是剔除背景句后的结果，"
            "拿去检索应当用 filtered。"
        ),
        "contested": list(final.contested),
        "rounds": len(report.rounds),
        "closed_reason": report.closed_reason,
    }
    text = json.dumps(payload, ensure_ascii=False, indent=2)
    return {"content": [{"type": "text", "text": _truncate(text)}]}


TOOLS: list[dict[str, Any]] = [
    {
        "name": "agh_read",
        "description": (
            "用格式塔蜂巢读一段材料：五个视角（邻近/相似/连续/闭合/图形-背景）"
            "各读一遍完整材料，再按冲突和共有缺口合并。返回整体图景(foreground)、"
            "有争议的部分(contested)、未闭合的缺口(open_gaps)。"
            "适合需要「整体结构」而不是「要点列表」的场合。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "material": {"type": "string", "description": "要读的材料全文"},
                "rounds": {
                    "type": "integer",
                    "description": "最多读几轮，默认 3，范围 1..8",
                    "minimum": 1,
                    "maximum": 8,
                },
            },
            "required": ["material"],
        },
    },
    {
        "name": "agh_learn",
        "description": (
            "主动学习：读材料 -> 发现缺口 -> 查知识库 -> 产生新疑问 -> 带着新知识再读。"
            "每一轮的检索词来自上一轮的疑问。返回学到的知识、产生过的疑问、材料增长量。"
            "需要知识库，用环境变量 AGH_KB 指定；未指定则只能发现缺口。"
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "material": {"type": "string", "description": "初始材料全文"},
                "max_rounds": {
                    "type": "integer",
                    "description": "最多迭代几轮，默认 3，范围 1..6",
                    "minimum": 1,
                    "maximum": 6,
                },
            },
            "required": ["material"],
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
                "material": {"type": "string", "description": "要检查的材料全文"},
            },
            "required": ["material"],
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
    """处理一个 JSON-RPC 请求。通知（无 id）返回 None，不回包。"""
    method = req.get("method", "")
    id_ = req.get("id")
    is_notification = "id" not in req

    if method == "initialize":
        return _ok(
            id_,
            {
                "protocolVersion": PROTOCOL_VERSION,
                "capabilities": {"tools": {"listChanged": False}},
                "serverInfo": {"name": SERVER_NAME, "version": SERVER_VERSION},
            },
        )
    if method in ("notifications/initialized", "initialized"):
        return None
    if method == "ping":
        return _ok(id_, {})
    if method == "tools/list":
        return _ok(id_, {"tools": TOOLS})

    if method == "tools/call":
        params = req.get("params") or {}
        name = params.get("name", "")
        args = params.get("arguments") or {}
        handler = _HANDLERS.get(name)
        if handler is None:
            return _err(id_, -32602, f"未知工具: {name}")
        if not isinstance(args, dict):
            return _err(id_, -32602, "arguments 必须是对象")
        try:
            result = handler(args)
        except (ValueError, TypeError) as exc:
            # 参数错误：按 MCP 约定用 isError 结果回，而不是 JSON-RPC 错误，
            # 这样模型能看到原因并自行修正参数。
            return _ok(
                id_,
                {"content": [{"type": "text", "text": f"参数错误：{exc}"}], "isError": True},
            )
        except Exception as exc:  # 服务不能因为一个工具炸掉
            return _ok(
                id_,
                {
                    "content": [{"type": "text", "text": f"内部错误：{type(exc).__name__}: {exc}"}],
                    "isError": True,
                },
            )
        return _ok(id_, result)

    if is_notification:
        return None
    return _err(id_, -32601, f"未实现的方法: {method}")


def serve(lines: Iterable[str] | None = None, out: Any = None) -> int:
    """stdio 主循环：一行一个 JSON-RPC 对象，读一行处理一行。

    `lines` 与 `out` 可注入，测试不需要真的标准输入输出。
    """
    src = sys.stdin if lines is None else lines
    dst = sys.stdout if out is None else out
    for raw in src:
        line = raw.strip()
        if not line:
            continue
        try:
            req = json.loads(line)
        except json.JSONDecodeError:
            dst.write(json.dumps(_err(None, -32700, "JSON 解析失败"), ensure_ascii=False) + "\n")
            dst.flush()
            continue
        if not isinstance(req, dict):
            dst.write(json.dumps(_err(None, -32600, "请求必须是对象"), ensure_ascii=False) + "\n")
            dst.flush()
            continue
        resp = handle(req)
        if resp is not None:
            dst.write(json.dumps(resp, ensure_ascii=False) + "\n")
            dst.flush()
    return 0


def main() -> int:
    return serve()


__all__ = ["TOOLS", "handle", "main", "serve"]


if __name__ == "__main__":
    raise SystemExit(main())
