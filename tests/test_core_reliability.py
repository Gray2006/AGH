"""Regressions reproduced at AGH's public behavior boundaries."""

from __future__ import annotations

import concurrent.futures
import io
import json
import threading
from dataclasses import FrozenInstanceError
from pathlib import Path

import pytest

import agh
from agh.auditstats import compute_stats
from agh.billing import BillingLedger, JsonFileBilling
from agh.contracts import BudgetVector
from agh.eventlog import EventLog, LogConflict, LogTampered, iter_entries
from agh.ledger import BudgetExceeded, IdempotencyConflict, Ledger
from agh.mcp_server import MAX_TEXT, _payload_result, handle, serve
from agh.sqlite_log import SqliteEventLog


def test_reservation_key_cannot_alias_another_owner_or_parameters():
    ledger = Ledger(BudgetVector(usd=1))
    lease = ledger.reserve(owner="one", reserved=BudgetVector(usd=0.2), max_tokens=5, key="key")
    with pytest.raises(IdempotencyConflict):
        ledger.reserve(owner="two", reserved=BudgetVector(usd=0.2), max_tokens=5, key="key")
    with pytest.raises(IdempotencyConflict):
        ledger.reserve(owner="one", reserved=BudgetVector(usd=0.3), max_tokens=5, key="key")
    with pytest.raises(IdempotencyConflict):
        ledger.reserve(owner="one", reserved=BudgetVector(usd=0.2), max_tokens=5, key="key", ttl_ms=5)
    assert ledger.reserve(owner="one", reserved=BudgetVector(usd=0.2), max_tokens=5, key="key") == lease
    with pytest.raises(FrozenInstanceError):
        lease.settled = True
    assert ledger.snapshot().outstanding.usd == pytest.approx(0.2)


def test_settlement_key_is_bound_to_exact_lease_and_amount():
    ledger = Ledger(BudgetVector(usd=1))
    a = ledger.reserve(owner="a", reserved=BudgetVector(usd=0.3), max_tokens=5)
    b = ledger.reserve(owner="b", reserved=BudgetVector(usd=0.4), max_tokens=5)
    ledger.settle(a.lease_id, BudgetVector(usd=0.2), key="settle")
    with pytest.raises(IdempotencyConflict):
        ledger.settle(b.lease_id, BudgetVector(usd=0.3), key="settle")
    with pytest.raises(IdempotencyConflict):
        ledger.settle(a.lease_id, BudgetVector(usd=0.1), key="another")
    # User-supplied keys and internal lease IDs are separate namespaces.
    ledger.settle(b.lease_id, BudgetVector(usd=0.3), key=a.lease_id)
    assert ledger.settle(a.lease_id, BudgetVector(usd=0.2)).usd == pytest.approx(0.2)
    assert ledger.snapshot().committed.usd == pytest.approx(0.5)
    assert ledger.snapshot().outstanding.usd == 0


def test_expired_and_released_lease_late_cost_is_not_discarded():
    now = [0]
    ledger = Ledger(BudgetVector(usd=1), clock=lambda: now[0], default_ttl_ms=2)
    a = ledger.reserve(owner="a", reserved=BudgetVector(usd=0.3), max_tokens=1)
    now[0] = 3
    assert ledger.reconcile() == [a.lease_id] and a.settled
    b = ledger.reserve(owner="b", reserved=BudgetVector(usd=0.3), max_tokens=1)
    ledger.release(b.lease_id)
    for lease in (a, b):
        assert ledger.settle(lease.lease_id, BudgetVector(usd=0.2)).usd == pytest.approx(0.2)
        assert ledger.settle(lease.lease_id, BudgetVector(usd=0.2)).usd == pytest.approx(0.2)
    assert ledger.snapshot().committed.usd == pytest.approx(0.4)
    assert [v.kind for v in ledger.violations] == ["late_settlement", "late_settlement"]


def test_parallel_reservations_never_overcommit():
    ledger = Ledger(BudgetVector(compute_units=1))
    barrier = threading.Barrier(8)

    def reserve(i):
        barrier.wait()
        try:
            ledger.reserve(owner=str(i), reserved=BudgetVector(compute_units=1), max_tokens=1)
            return True
        except BudgetExceeded:
            return False

    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
        assert sum(pool.map(reserve, range(8))) == 1
    assert ledger.snapshot().active_leases == 1


@pytest.mark.parametrize("number", [float("inf"), float("nan"), -1])
def test_budget_rejects_nonfinite_or_negative(number):
    with pytest.raises(ValueError):
        BudgetVector(usd=number)


def test_billing_retry_different_key_same_lease_has_exactly_one_receipt(tmp_path):
    path = tmp_path / "receipts.jsonl"
    ledger = Ledger(BudgetVector(usd=1))
    lease = ledger.reserve(owner="one", reserved=BudgetVector(usd=0.5), max_tokens=5)
    first = BillingLedger(ledger, JsonFileBilling(path))
    _, a = first.settle(lease.lease_id, BudgetVector(usd=0.4), key="first")
    _, b = first.settle(lease.lease_id, BudgetVector(usd=0.4), key="second")
    _, c = BillingLedger(ledger, JsonFileBilling(path)).settle(lease.lease_id, BudgetVector(usd=0.4), key="third")
    assert a == b == c
    assert ledger.snapshot().committed.usd == 0.4
    assert len(path.read_text().splitlines()) == 1
    with pytest.raises(IdempotencyConflict):
        JsonFileBilling(path).charge(0.3, "first")


def test_two_handles_created_before_file_no_duplicate_sequence(tmp_path):
    path = tmp_path / "shared.jsonl"
    first, second = EventLog(path), EventLog(path)
    first.append("one", {"n": 1})
    with pytest.raises(LogConflict):
        second.append("two", {"n": 2})
    assert second.size() == 0
    EventLog(path).verify()
    assert len(path.read_text().splitlines()) == 1


def test_append_takes_snapshot_and_detects_changed_disk(tmp_path):
    p = tmp_path / "log.jsonl"
    log = EventLog(p, clock=lambda: 1)
    payload = {"nested": [{"value": 1}]}
    entry = log.append("original", payload)
    payload["nested"][0]["value"] = 2
    entry.payload["nested"][0]["value"] = 3
    log.verify()
    content = p.read_text()
    p.write_text(content.replace('"value": 1', '"value": 2'))
    with pytest.raises(LogTampered):
        log.verify()
    with pytest.raises(LogConflict):
        log.append("later", {})


def test_stream_is_linewise_and_duplicate_fields_rejected(tmp_path, monkeypatch):
    path = tmp_path / "log.jsonl"
    EventLog(path).append("test", {"v": "unicode\u2028x"})

    def forbidden(*args, **kwargs):
        raise AssertionError("read_text is not streaming")

    monkeypatch.setattr(Path, "read_text", forbidden)
    with path.open("ab") as f:
        f.write(b'{"seq":2,"seq":3}\n')
    gen = iter_entries(path)
    assert next(gen).payload == {"v": "unicode\u2028x"}
    with pytest.raises(LogTampered, match="重复"):
        next(gen)


def test_append_valid_last_line_without_newline(tmp_path):
    p = tmp_path / "log.jsonl"
    EventLog(p).append("one", {})
    p.write_bytes(p.read_bytes().rstrip(b"\n"))
    log = EventLog(p)
    log.append("two", {})
    log.verify()
    assert len(p.read_bytes().splitlines()) == 2


def test_concurrent_sqlite_connections_serialize_chain(tmp_path):
    path = tmp_path / "log.db"
    initial = SqliteEventLog(path)
    initial.close()
    barrier = threading.Barrier(4)

    def writer(i):
        log = SqliteEventLog(path)
        barrier.wait()
        for n in range(8):
            log.append("event", {"i": i, "n": n})
        log.close()

    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(writer, range(4)))
    result = SqliteEventLog(path)
    result.verify()
    assert result.size() == 32
    result.close()


def test_audit_stats_streams_and_detects_tamper(tmp_path, monkeypatch):
    p = tmp_path / "stats.jsonl"
    log = EventLog(p, clock=lambda: 1)
    log.append("llm.call", {"model": "a", "tokens": 2})
    log.append("llm.call", {"model": "b", "tokens": 3})
    monkeypatch.setattr(EventLog, "read", lambda self: (_ for _ in ()).throw(AssertionError("full read")))
    assert compute_stats(p).total_tokens == 5
    p.write_text(p.read_text().replace('"tokens": 3', '"tokens": 8'))
    with pytest.raises(LogTampered):
        compute_stats(p)


def test_mcp_malformed_requests_and_notifications_do_not_kill_session():
    def msg(method, params, id_=1):
        return {"jsonrpc": "2.0", "method": method, "params": params, "id": id_}

    requests = [
        msg("tools/call", "bad"),
        msg("tools/call", {"name": []}),
        msg("tools/call", {"name": "agh_read", "arguments": []}),
        {"jsonrpc": "2.0", "method": "ping"},
        {"jsonrpc": "2.0", "method": "tools/call", "params": {"name": "agh_read", "arguments": {"material": "x"}}},
        msg("ping", {}, 7),
    ]
    out = io.StringIO()
    serve([json.dumps(x) for x in requests], out)
    responses = [json.loads(x) for x in out.getvalue().splitlines()]
    assert [r["error"]["code"] for r in responses[:-1]] == [-32602, -32602, -32602]
    assert responses[-1]["id"] == 7 and responses[-1]["result"] == {}
    assert (
        handle({"jsonrpc": "2.0", "id": 1, "method": "initialize"})["result"]["serverInfo"]["version"]
        == agh.__version__
    )


@pytest.mark.parametrize(
    "args",
    [
        {"material": None},
        {"material": 123},
        {"material": "x", "rounds": 1.5},
        {"material": "x", "rounds": True},
        {"material": "x", "unknown": 3},
    ],
)
def test_mcp_rejects_invalid_tool_input(args):
    r = handle({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {"name": "agh_read", "arguments": args}})
    assert r["result"]["isError"] is True


def test_mcp_truncation_stays_parseable_and_marks_missing_data():
    payload = {"foreground": ["正文" * 100 for _ in range(500)], "rounds": 3, "reads": 6, "ambiguous": False}
    text = _payload_result(payload)["content"][0]["text"]
    assert len(text) <= MAX_TEXT
    result = json.loads(text)
    assert result["truncated"] is True and result["original_list_counts"]["foreground"] == 500
    assert "foreground" in result["truncated_fields"]
    assert result["rounds"] == 3 and result["reads"] == 6


def test_file_source_retains_ranking_and_reloads_segmentation(tmp_path):

    from agh.hive_kb import FileSource, _keywords, _match_score, _overlap_score

    path = tmp_path / "kb.txt"
    entries = ["缓冲区已满覆盖最旧的数据", "校验失败后重试", "校验失败留下失败记录", "缓存数据"]
    path.write_text("\n".join(entries), encoding="utf-8")
    src = FileSource(path)
    for question in ["缓存写满", "校验失败", "未知词", ""]:
        scores = [_overlap_score(a, question) + _match_score(a, _keywords(question)) for a in entries]
        expected = tuple(entries[i] for i in sorted(range(len(entries)), key=lambda i: -scores[i]) if scores[i] > 0)
        assert src.query(question, limit=10) == expected
        assert src.query(question, limit=10) == expected
    assert src._answer_units.cache_info().hits > 0
    assert src._answer_units.cache_info().maxsize == 2048
    assert src.query("校验失败", limit=0) == ()
    path.write_text("新知识主题", encoding="utf-8")
    src.reload()
    assert src._answer_units.cache_info().currsize == 0
    assert src.query("新知识主题") == ("新知识主题",)
