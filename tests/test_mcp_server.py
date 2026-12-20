"""MCP server 的协议与工具测试。

重点不是「能不能跑」，而是**协议边界**：
通知不回包、未知方法报 -32601、参数错误走 isError、
工具结果必须可 JSON 序列化——这些错了会让 Claude Desktop / Cursor 直接断开。
"""

from __future__ import annotations

import io
import json

import pytest

from agh.mcp_server import PROTOCOL_VERSION, TOOLS, handle, serve

SAMPLE = (
    "缓存的形状是热点分片表，哪些键挤在一起决定了会不会打偏。"
    "过期淘汰轮决定腾位置的节奏，扫得太勤会抢走正常的读。"
    "但过期淘汰轮和热点分片表之间怎么衔接，材料里还没说清楚。"
)


def _call(method: str, params: dict | None = None, id_: object = 1) -> dict:
    req: dict = {"jsonrpc": "2.0", "id": id_, "method": method}
    if params is not None:
        req["params"] = params
    resp = handle(req)
    assert resp is not None
    return resp


def test_initialize_reports_protocol_and_capabilities() -> None:
    resp = _call("initialize")
    result = resp["result"]
    assert result["protocolVersion"] == PROTOCOL_VERSION
    assert result["capabilities"]["tools"]["listChanged"] is False
    assert result["serverInfo"]["name"] == "agh"


def test_initialized_notification_gets_no_response() -> None:
    """通知不能回包——回了会被客户端当成不期待的响应。"""
    assert handle({"jsonrpc": "2.0", "method": "notifications/initialized"}) is None


def test_tools_list_exposes_three_tools_with_schema() -> None:
    resp = _call("tools/list")
    tools = resp["result"]["tools"]
    assert len(tools) == 3
    names = {t["name"] for t in tools}
    assert names == {"agh_read", "agh_learn", "agh_gaps"}
    for t in tools:
        assert t["description"]
        assert t["inputSchema"]["type"] == "object"
        assert "material" in t["inputSchema"]["required"]


def test_unknown_method_returns_method_not_found() -> None:
    resp = _call("resources/list")
    assert resp["error"]["code"] == -32601


def test_unknown_tool_returns_invalid_params() -> None:
    resp = _call("tools/call", {"name": "not_a_tool", "arguments": {}})
    assert resp["error"]["code"] == -32602


def test_empty_material_returns_iserror_not_crash() -> None:
    """参数错要走 isError，让模型看见原因自己改，服务不崩。"""
    resp = _call("tools/call", {"name": "agh_read", "arguments": {"material": "  "}})
    result = resp["result"]
    assert result["isError"] is True
    assert "material" in result["content"][0]["text"]


def test_rounds_out_of_range_returns_iserror() -> None:
    resp = _call("tools/call", {"name": "agh_read", "arguments": {"material": SAMPLE, "rounds": 99}})
    assert resp["result"]["isError"] is True


def test_gaps_tool_returns_raw_and_filtered() -> None:
    resp = _call("tools/call", {"name": "agh_gaps", "arguments": {"material": SAMPLE}})
    payload = json.loads(resp["result"]["content"][0]["text"])
    assert "raw_gaps" in payload
    assert "filtered_gaps" in payload
    assert isinstance(payload["filtered_gaps"], list)


def test_read_tool_result_is_json_serializable() -> None:
    """工具结果必须能 JSON 序列化——不能泄漏 dataclass 或 Path。"""
    resp = _call("tools/call", {"name": "agh_read", "arguments": {"material": SAMPLE, "rounds": 2}})
    text = resp["result"]["content"][0]["text"]
    payload = json.loads(text)
    assert "foreground" in payload
    assert isinstance(payload["consensus"], float)


def test_learn_tool_reports_kb_status() -> None:
    resp = _call("tools/call", {"name": "agh_learn", "arguments": {"material": SAMPLE, "max_rounds": 2}})
    payload = json.loads(resp["result"]["content"][0]["text"])
    assert "note" in payload
    assert isinstance(payload["rounds"], list)


def test_serve_writes_one_line_per_request_and_skips_notifications() -> None:
    lines = [
        json.dumps({"jsonrpc": "2.0", "id": 1, "method": "initialize"}),
        json.dumps({"jsonrpc": "2.0", "method": "notifications/initialized"}),
        json.dumps({"jsonrpc": "2.0", "id": 2, "method": "ping"}),
        "",
    ]
    out = io.StringIO()
    assert serve(lines=lines, out=out) == 0
    got = [json.loads(ln) for ln in out.getvalue().strip().splitlines()]
    assert len(got) == 2
    assert [g["id"] for g in got] == [1, 2]


def test_serve_survives_malformed_json() -> None:
    """一行坏 JSON 不能让整个 server 退出。"""
    lines = ["{not json", json.dumps({"jsonrpc": "2.0", "id": 9, "method": "ping"})]
    out = io.StringIO()
    serve(lines=lines, out=out)
    got = [json.loads(ln) for ln in out.getvalue().strip().splitlines()]
    assert got[0]["error"]["code"] == -32700
    assert got[1]["result"] == {}


def test_tools_declared_names_match_registry() -> None:
    """声明了却没注册的工具，调用时才炸——测试里就该发现。"""
    from agh.mcp_server import _HANDLERS

    assert {t["name"] for t in TOOLS} == set(_HANDLERS)


@pytest.mark.parametrize("name", [t["name"] for t in TOOLS])
def test_every_tool_rejects_empty_material(name: str) -> None:
    resp = _call("tools/call", {"name": name, "arguments": {"material": ""}})
    assert resp["result"]["isError"] is True
