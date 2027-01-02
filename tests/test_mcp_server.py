"""MCP server 的协议与工具测试。

重点不是「能不能跑」，而是**协议边界**：
通知不回包、未知方法报 -32601、参数错误走 isError、
工具结果必须可 JSON 序列化——这些错了会让 Claude Desktop / Cursor 直接断开。
"""

from __future__ import annotations

import io
import json
from pathlib import Path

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


def test_kb_is_findable_from_installed_layout() -> None:
    """知识库必须能从包内位置找到。

    原来只找 `docs/kb-real.jsonl`，而那是仓库相对路径——pip 装成 wheel 后
    这个文件不在包里，`agh mcp` 会静默退化成「学不到任何东西」。
    现在包内 `agh/data/kb-real.jsonl` 随 package-data 一起发布。
    """
    from agh.mcp_server import _kb_path

    here = Path(__file__).resolve().parents[1]
    packaged = here / "agh" / "data" / "kb-real.jsonl"
    assert packaged.exists(), "包内知识库缺失，wheel 装完会找不到"

    found = _kb_path()
    assert found is not None
    assert found.exists()
    # 环境变量没设时应当优先命中包内那份
    assert found == packaged or found == here / "docs" / "kb-real.jsonl"


def test_packaged_kb_matches_docs_copy() -> None:
    """包内副本必须与 docs/ 下的源文件一致，否则发布了旧知识库。"""
    here = Path(__file__).resolve().parents[1]
    packaged = here / "agh" / "data" / "kb-real.jsonl"
    source = here / "docs" / "kb-real.jsonl"
    if not (packaged.exists() and source.exists()):
        pytest.skip("两份文件不齐")
    assert packaged.read_bytes() == source.read_bytes(), (
        "agh/data/kb-real.jsonl 与 docs/kb-real.jsonl 不一致。改了知识库要同步复制一份到 agh/data/。"
    )


def test_adaptive_read_counts_and_legacy_foreground_contract():
    payload = json.loads(
        _call("tools/call", {"name": "agh_read", "arguments": {"material": SAMPLE, "rounds": 2, "adaptive": True}})[
            "result"
        ]["content"][0]["text"]
    )
    assert payload["mode"] == "adaptive"
    assert 1 <= payload["attempted_reads"] <= 2
    assert payload["reads"] + payload["failed_reads"] == payload["attempted_reads"]
    assert "all_foreground" in payload
    assert "converged" in payload


def test_learning_result_exposes_evidence_status_and_final_currency():
    payload = json.loads(
        _call(
            "tools/call",
            {"name": "agh_learn", "arguments": {"material": SAMPLE, "max_rounds": 1, "refresh_final": True}},
        )["result"]["content"][0]["text"]
    )
    assert "final_is_current" in payload
    assert payload["verified"] == []
    assert payload["read_passes"] <= 2
    assert payload["retrieval_calls"] <= 1
    assert payload["verification_scope"] == "local_retrieved_context_not_verified_facts"


@pytest.mark.parametrize("name,args", [("agh_read", {"adaptive": "yes"}), ("agh_learn", {"refresh_final": 1})])
def test_optional_booleans_are_strict(name, args):
    assert _call("tools/call", {"name": name, "arguments": {"material": SAMPLE, **args}})["result"]["isError"]
