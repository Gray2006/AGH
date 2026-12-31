"""事件日志与重放（D8）。

- 日志是哈希链：每条带前一条的哈希，改历史必然被检出。
- L1 状态机重放：把「记录下来的子级输出」按原顺序过状态机，每步状态摘要必须逐位一致。
- L2 重新执行：LLM 输出非确定，只要求统计一致（分布/均值在容差内）。

原规格要求 replay 与原运行一致，但 LLM 输出非确定 —— 所以必须分两级，不能只留一句「可重放」。
"""

from __future__ import annotations

import copy
import hashlib
import json
import os
import time
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from threading import RLock
from typing import Any, BinaryIO

from .crypto import canonical_bytes


class LogTampered(Exception):
    pass


class LogUnreadable(LogTampered):
    """文件根本读不成日志（编码不对 / 不是文本）。

    继承 LogTampered 是为了让既有的 `except LogTampered` 调用点继续可用：
    对调用方来说结论一样——这份日志用不了，别崩，给个说法。
    """


@dataclass(frozen=True)
class LogEntry:
    seq: int
    ts: int
    type: str
    payload: dict[str, Any]
    prev_hash: str
    hash: str


def _entry_hash(seq: int, ts: int, type_: str, payload: dict, prev_hash: str) -> str:
    material = canonical_bytes({"seq": seq, "ts": ts, "type": type_, "payload": payload, "prev": prev_hash})
    return hashlib.sha256(material).hexdigest()


GENESIS = "0" * 64


_FIELD_TYPES: dict[str, tuple[type, str]] = {
    "seq": (int, "整数"),
    "ts": (int, "整数"),
    "type": (str, "字符串"),
    "payload": (dict, "对象"),
    "prev_hash": (str, "字符串"),
    "hash": (str, "字符串"),
}


def _check_field(name: str, value: Any) -> None:
    """字段类型不对时当场说清楚，别留到 verify 报一句自相矛盾的话。

    典型：seq 写成字符串 "1"，verify 比较 "1" != 1 会报「期望 1，得到 1」。
    """
    expected, label = _FIELD_TYPES[name]
    # bool 是 int 的子类，True 当 seq 用没有意义
    ok = isinstance(value, expected) and not (expected is int and isinstance(value, bool))
    if not ok:
        raise TypeError(f"{name} 必须是{label}，得到 {type(value).__name__}（{value!r}）")


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"重复 JSON 字段 {key}")
        result[key] = value
    return result


def _bad_constant(value: str):
    raise ValueError(f"非法 JSON 数字 {value}")


def iter_entries(path: Path) -> Iterator[LogEntry]:
    """True line-by-line JSONL parsing; memory is bounded by one entry."""
    try:
        with Path(path).open("rb") as fh:
            # Binary iteration splits only on LF. U+2028 etc. inside a JSON
            # string are data, not record separators. Accept one file BOM.
            for lineno, raw_line in enumerate(fh, 1):
                line = raw_line.decode("utf-8-sig" if lineno == 1 else "utf-8")
                if not line.strip():
                    continue
                try:
                    raw = json.loads(line, object_pairs_hook=_unique_object, parse_constant=_bad_constant)
                    if not isinstance(raw, dict):
                        raise TypeError(f"每行必须是 JSON 对象，得到 {type(raw).__name__}")
                    for field in _FIELD_TYPES:
                        if field not in raw:
                            raise TypeError(f"缺少字段 {field}")
                        _check_field(field, raw[field])
                    yield LogEntry(
                        seq=raw["seq"],
                        ts=raw["ts"],
                        type=raw["type"],
                        payload=raw["payload"],
                        prev_hash=raw["prev_hash"],
                        hash=raw["hash"],
                    )
                except (ValueError, KeyError, TypeError) as exc:
                    raise LogTampered(f"日志格式损坏（第 {lineno} 条）：{exc}") from exc
    except UnicodeDecodeError as exc:
        raise LogUnreadable(
            f"{path} 不是 UTF-8 编码，不像是 AGH 日志（AGH 日志固定 UTF-8）。"
            "如果你要导入别家的原始日志，用 `agh import --from-jsonl`"
        ) from exc
    except OSError as exc:
        raise LogUnreadable(f"无法读取 {path}：{exc}") from exc


def _verified_entries(entries: Iterable[LogEntry]) -> Iterator[LogEntry]:
    prev = GENESIS
    for i, entry in enumerate(entries, 1):
        if entry.seq != i:
            raise LogTampered(f"序号断裂: 期望 {i}，得到 {entry.seq}")
        if entry.prev_hash != prev:
            raise LogTampered(f"链断裂于 seq={entry.seq}")
        expected = _entry_hash(entry.seq, entry.ts, entry.type, entry.payload, entry.prev_hash)
        if expected != entry.hash:
            raise LogTampered(f"内容被改动于 seq={entry.seq}")
        prev = entry.hash
        yield entry


def iter_verified_entries(path: Path) -> Iterator[LogEntry]:
    """One-pass verification plus iteration; consumers must exhaust it."""
    yield from _verified_entries(iter_entries(path))


class LogConflict(LogTampered):
    """同一个日志文件被两个写入者同时追加。

    不静默写下去：两边各自按内存里的 seq 递增，会写出重复序号、把链弄断。
    宁可当场报错，也不要产出一份「看起来有记录、其实校验不过」的日志。
    """


def _signature(st: os.stat_result) -> tuple[int, int, int, int]:
    return st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns


@contextmanager
def _file_lock(fh: BinaryIO):
    """Cooperating JSONL writers lock the file itself, not a stale sidecar."""
    if os.name == "nt":
        import msvcrt

        fh.seek(0)
        try:
            msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
        except OSError as exc:
            raise LogConflict("同一个日志文件只能有一个写入者") from exc
        try:
            yield
        finally:
            fh.seek(0)
            msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
    else:
        import fcntl

        try:
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            raise LogConflict("同一个日志文件只能有一个写入者") from exc
        try:
            yield
        finally:
            fcntl.flock(fh.fileno(), fcntl.LOCK_UN)


class EventLog:
    def __init__(
        self,
        path: Path | None = None,
        clock: Callable[[], int] | None = None,
    ) -> None:
        self.path = Path(path) if path else None
        self._clock = clock or (lambda: int(time.time() * 1000))
        self.entries: list[LogEntry] = []
        self._lock = RLock()
        self._expected_signature: tuple[int, int, int, int] | None = None
        self._prefix_verified = not (self.path and self.path.exists())
        if self.path and self.path.exists():
            before = _signature(self.path.stat())
            self.entries = self.read()
            if _signature(self.path.stat()) != before:
                raise LogConflict("读取日志期间文件发生变化")
            self._expected_signature = before

    @property
    def last_hash(self) -> str:
        return self.entries[-1].hash if self.entries else GENESIS

    def _check_not_stolen(self, fh: BinaryIO) -> None:
        assert self.path is not None
        actual = _signature(os.fstat(fh.fileno()))
        expected = self._expected_signature
        if (expected is None and actual[2] != 0) or (expected is not None and actual != expected):
            raise LogConflict(
                f"{self.path} 在本次会话之外被改动过。同一个日志文件只能有一个写入者；"
                "多进程/多 worker 请改用 SqliteEventLog"
            )
        if _signature(self.path.stat()) != actual:
            raise LogConflict("日志路径与已打开的文件不一致")

    def append(self, type_: str, payload: dict[str, Any], ts: int | None = None) -> LogEntry:
        """追加一条记录，只有成功保存后才更新内存链。"""
        with self._lock:
            _check_field("type", type_)
            _check_field("payload", payload)
            payload = copy.deepcopy(payload)
            # Reject non-JSON data and NaN before taking a file lock.
            json.dumps(payload, ensure_ascii=False, allow_nan=False)
            seq = len(self.entries) + 1
            ts = self._clock() if ts is None else int(ts)
            prev = self.last_hash
            entry = LogEntry(
                seq=seq,
                ts=ts,
                type=type_,
                payload=payload,
                prev_hash=prev,
                hash=_entry_hash(seq, ts, type_, payload, prev),
            )
            if self.path:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                if self._expected_signature is not None and not self.path.exists():
                    raise LogConflict("日志已被移除，同一个日志文件只能有一个写入者")
                with self.path.open("a+b") as fh, _file_lock(fh):
                    self._check_not_stolen(fh)
                    if not self._prefix_verified:
                        # Never extend a corrupt prefix that was merely loaded.
                        for _ in _verified_entries(self.entries):
                            pass
                        self._prefix_verified = True
                    # A valid JSONL file can omit a final LF. Keep the next
                    # record separate without changing the preceding content.
                    fh.seek(0, os.SEEK_END)
                    if fh.tell():
                        fh.seek(-1, os.SEEK_END)
                        if fh.read(1) != b"\n":
                            fh.write(b"\n")
                    fh.write(
                        (
                            json.dumps(
                                {
                                    "seq": entry.seq,
                                    "ts": entry.ts,
                                    "type": entry.type,
                                    "payload": entry.payload,
                                    "prev_hash": entry.prev_hash,
                                    "hash": entry.hash,
                                },
                                ensure_ascii=False,
                                allow_nan=False,
                            )
                            + "\n"
                        ).encode("utf-8")
                    )
                    fh.flush()
                    self._expected_signature = _signature(os.fstat(fh.fileno()))
            self.entries.append(entry)
            return copy.deepcopy(entry)

    def stream(self):
        """逐条产出，不把整个日志留在内存里。大日志统计可直接用 iter_verified_entries。"""
        assert self.path is not None
        yield from iter_entries(self.path)

    def read(self) -> list[LogEntry]:
        assert self.path is not None
        return list(iter_entries(self.path))

    def head(self) -> str:
        """当前链头哈希（空日志返回 GENESIS）。"""
        return self.last_hash

    def size(self) -> int:
        return len(self.entries)

    def verify_against(self, expected_head: str, expected_size: int) -> None:
        """与外部记录的链头/长度比对：本地哈希链无法发现「截掉尾部」。"""
        self.verify()
        if self.size() != expected_size:
            raise LogTampered(f"长度不符: 期望 {expected_size}，实际 {self.size()}")
        if self.head() != expected_head:
            raise LogTampered("链头与外部记录不符（可能被截断或替换）")

    def verify(self) -> None:
        with self._lock:
            for _ in _verified_entries(self.entries):
                pass
            # A file-backed handle must not silently certify a stale memory
            # snapshot after an external edit, replacement or truncation.
            if self.path is not None and (self.path.exists() or self.entries):
                count = 0
                for disk in iter_verified_entries(self.path):
                    count += 1
                    if count > len(self.entries) or disk.hash != self.entries[count - 1].hash:
                        raise LogTampered("磁盘日志与当前快照不符")
                if count != len(self.entries):
                    raise LogTampered("磁盘日志与当前快照长度不符")
            self._prefix_verified = True


def state_digest(state: Any) -> str:
    return hashlib.sha256(canonical_bytes(state)).hexdigest()


@dataclass
class ReplayReport:
    steps: int
    mismatches: list[int]
    digests: list[str]

    @property
    def bit_exact(self) -> bool:
        return not self.mismatches


class L1Replay:
    """状态机重放：必须逐位一致。"""

    def __init__(
        self,
        log: EventLog,
        reducer: Callable[[Any, LogEntry], Any],
        initial: Any,
    ) -> None:
        self.log = log
        self.reducer = reducer
        self.initial = initial

    def run(self) -> ReplayReport:
        state = self.initial
        digests: list[str] = []
        mismatches: list[int] = []
        for entry in self.log.entries:
            state = self.reducer(state, entry)
            digest = state_digest(state)
            digests.append(digest)
            recorded = entry.payload.get("state_digest")
            if recorded is not None and recorded != digest:
                mismatches.append(entry.seq)
        return ReplayReport(len(self.log.entries), mismatches, digests)


def l2_statistical_equivalence(run_a: list[float], run_b: list[float], tolerance: float = 0.05) -> dict[str, Any]:
    """L2：重新执行只要求统计一致。"""
    if not run_a or not run_b:
        raise ValueError("两次运行都需要样本")
    mean_a = sum(run_a) / len(run_a)
    mean_b = sum(run_b) / len(run_b)
    var_a = sum((x - mean_a) ** 2 for x in run_a) / len(run_a)
    var_b = sum((x - mean_b) ** 2 for x in run_b) / len(run_b)
    return {
        "mean_a": mean_a,
        "mean_b": mean_b,
        "mean_delta": abs(mean_a - mean_b),
        "var_delta": abs(var_a - var_b),
        "within_tolerance": abs(mean_a - mean_b) <= tolerance,
    }
