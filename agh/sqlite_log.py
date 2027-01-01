"""SQLite 版事件日志：长跑时比 JSONL 更适合查询与并发。

哈希链语义与 EventLog 一致：seq 连续、prev_hash 衔接、逐条校验。
"""

from __future__ import annotations

import copy
import json
import sqlite3
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any

from .eventlog import (
    GENESIS,
    LogEntry,
    LogTampered,
    _bad_constant,
    _check_field,
    _entry_hash,
    _unique_object,
    _verified_entries,
)


class SqliteEventLog:
    def __init__(
        self,
        path: str | Path,
        clock: Callable[[], int] | None = None,
    ) -> None:
        self.path = Path(path)
        self._clock = clock or (lambda: int(time.time() * 1000))
        self._conn = sqlite3.connect(str(self.path))
        self._conn.execute(
            """
            CREATE TABLE IF NOT EXISTS events (
                seq INTEGER PRIMARY KEY,
                ts INTEGER NOT NULL,
                type TEXT NOT NULL,
                payload TEXT NOT NULL,
                prev_hash TEXT NOT NULL,
                hash TEXT NOT NULL
            )
            """
        )
        self._conn.commit()

    def close(self) -> None:
        self._conn.close()

    def last_hash(self) -> str:
        row = self._conn.execute("SELECT hash FROM events ORDER BY seq DESC LIMIT 1").fetchone()
        return row[0] if row else GENESIS

    def size(self) -> int:
        row = self._conn.execute("SELECT COUNT(*) FROM events").fetchone()
        return int(row[0]) if row else 0

    def append(self, type_: str, payload: dict[str, Any]) -> LogEntry:
        _check_field("type", type_)
        _check_field("payload", payload)
        payload = copy.deepcopy(payload)
        encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, allow_nan=False)
        # Acquire the database write reservation BEFORE reading the head.
        # Independent processes / connections otherwise race on seq and prev.
        with self._conn:
            self._conn.execute("BEGIN IMMEDIATE")
            count, tail = self._conn.execute("SELECT COUNT(*), COALESCE(MAX(seq),0) FROM events").fetchone()
            if count != tail:
                raise LogTampered("SQLite 日志序号存在缺口")
            seq = tail + 1
            ts = self._clock()
            prev = self.last_hash()
            digest = _entry_hash(seq, ts, type_, payload, prev)
            self._conn.execute(
                "INSERT INTO events (seq, ts, type, payload, prev_hash, hash) VALUES (?,?,?,?,?,?)",
                (seq, ts, type_, encoded, prev, digest),
            )
        return LogEntry(seq=seq, ts=ts, type=type_, payload=payload, prev_hash=prev, hash=digest)

    def _stream(self):
        rows = self._conn.execute("SELECT seq, ts, type, payload, prev_hash, hash FROM events ORDER BY seq")
        for row in rows:
            try:
                payload = json.loads(row[3], object_pairs_hook=_unique_object, parse_constant=_bad_constant)
                fields = {
                    "seq": row[0],
                    "ts": row[1],
                    "type": row[2],
                    "payload": payload,
                    "prev_hash": row[4],
                    "hash": row[5],
                }
                for key, value in fields.items():
                    _check_field(key, value)
                yield LogEntry(**fields)
            except (ValueError, TypeError, KeyError) as exc:
                raise LogTampered(f"SQLite 日志记录格式损坏：{exc}") from exc

    def read(self) -> list[LogEntry]:
        return list(self._stream())

    def verify(self) -> None:
        for _ in _verified_entries(self._stream()):
            pass

    def head(self) -> str:
        return self.last_hash()

    def verify_against(self, expected_head: str, expected_size: int) -> None:
        count = 0
        head = GENESIS
        for entry in _verified_entries(self._stream()):
            count += 1
            head = entry.hash
        if count != expected_size:
            raise LogTampered(f"长度不符: 期望 {expected_size}，实际 {count}")
        if head != expected_head:
            raise LogTampered("链头与外部记录不符")


__all__ = ["SqliteEventLog"]
