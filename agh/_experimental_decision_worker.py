"""Isolated AGH2 native research adapter; not installed or enabled by AGH.

No model dispatch, evidence verification, or persisted state. One immutable task
is prepared per connection, all accepted facts are sent on every evaluation.
The explicit timeout covers both write and read; transport failure poisons the
worker and preserves the unchanged Python route. No silent result mismatch.
"""

from __future__ import annotations

import hashlib
import os
import queue
import selectors
import struct
import subprocess
import threading
import time
from pathlib import Path

from agh import decision_single as py
from agh.decision_single import SingleDecisionTask, VerifiedClaim

from ._experimental_decision_wire import MAX_FRAME, MAX_TEXT, ProjectionUnavailable, decode, encode

_U32 = struct.Struct(">I")
_U64 = struct.Struct(">Q")


class TransportUnavailable(ProjectionUnavailable):
    pass


def _uses_blocking_pipe_transport() -> bool:
    return os.name == "nt"


class PreparedWorker:
    def __init__(self, binary: Path, timeout: float = 2.0):
        if os.name not in {"posix", "nt"}:
            raise TransportUnavailable("prepared prototype needs POSIX or Windows pipes")
        if not 0.01 <= timeout <= 30:
            raise ValueError("timeout must be between 0.01 and 30 seconds")
        self.timeout = timeout
        binary = binary.resolve(strict=True)
        self.binary_sha256 = hashlib.sha256(binary.read_bytes()).hexdigest()
        self.p = subprocess.Popen(
            [str(binary)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, bufsize=0
        )
        assert self.p.stdin is not None and self.p.stdout is not None
        self._fd_in = self.p.stdin.fileno()
        self._fd_out = self.p.stdout.fileno()
        self._threaded = _uses_blocking_pipe_transport()
        self._io_thread: threading.Thread | None = None
        if not self._threaded:
            os.set_blocking(self._fd_in, False)
            os.set_blocking(self._fd_out, False)
        self._lock = threading.RLock()
        self._task = None
        self._generation = 0
        self._sequence = 0
        self._closed = False
        self.prepares = 0
        self.calls = 0

    def _close(self):
        if self._closed:
            return
        self._closed = True
        self._task = None
        if self.p.poll() is None:
            self.p.kill()
        self.p.wait(timeout=2)
        # Windows blocking anonymous pipes unblock once the pinned worker exits.
        # Never close a pipe while its bounded I/O helper is still using it.
        if self._io_thread is not None:
            self._io_thread.join(timeout=2)
            if self._io_thread.is_alive():
                raise TransportUnavailable("prepared worker pipe shutdown incomplete")
            self._io_thread = None
        assert self.p.stdin is not None and self.p.stdout is not None
        self.p.stdin.close()
        self.p.stdout.close()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        with self._lock:
            self._close()

    @staticmethod
    def _remaining(deadline):
        left = deadline - time.monotonic()
        if left <= 0:
            raise TransportUnavailable("prepared worker deadline exceeded")
        return left

    def _wait(self, fd, event, deadline):
        with selectors.DefaultSelector() as s:
            s.register(fd, event)
            if not s.select(self._remaining(deadline)):
                raise TransportUnavailable("prepared worker deadline exceeded")

    def _read(self, n, deadline):
        out = bytearray()
        while len(out) < n:
            self._remaining(deadline)
            try:
                part = os.read(self._fd_out, min(n - len(out), 65536))
            except BlockingIOError:
                self._wait(self._fd_out, selectors.EVENT_READ, deadline)
                continue
            if not part:
                raise TransportUnavailable("prepared worker closed output")
            out.extend(part)
        return bytes(out)

    def _exchange_blocking_pipes(self, data: memoryview, deadline: float) -> bytes:
        """One serialized I/O helper for Windows anonymous pipes.

        Windows selectors cannot wait on anonymous subprocess pipes. The
        helper uses only bounded frames; caller enforces a wall-clock deadline,
        kills the worker on timeout/failure, and forbids reuse. No automatic
        restart or retry. The verified Rust binary does not spawn children.
        """
        assert self.p.stdin is not None and self.p.stdout is not None
        stdin, stdout = self.p.stdin, self.p.stdout
        answers: queue.Queue[bytes | None] = queue.Queue(maxsize=1)

        def read_exact(n: int) -> bytes:
            out = bytearray()
            while len(out) < n:
                part = stdout.read(min(n - len(out), 65536))
                if not part:
                    raise TransportUnavailable("prepared worker closed output")
                out.extend(part)
            return bytes(out)

        def io() -> None:
            try:
                rest = data
                while rest:
                    count = stdin.write(rest[:65536])
                    if not count:
                        raise TransportUnavailable("empty write")
                    rest = rest[count:]
                size = _U32.unpack(read_exact(4))[0]
                if not 1 <= size <= MAX_FRAME:
                    raise TransportUnavailable("invalid framed output size")
                response = read_exact(size)
            except Exception:
                answers.put(None)
            else:
                answers.put(response)

        worker = threading.Thread(target=io, name="agh-prepared-pipe", daemon=True)
        self._io_thread = worker
        worker.start()
        try:
            result = answers.get(timeout=self._remaining(deadline))
        except queue.Empty as exc:
            raise TransportUnavailable("prepared worker deadline exceeded") from exc
        worker.join(timeout=self._remaining(deadline))
        if worker.is_alive():
            raise TransportUnavailable("prepared worker pipe helper incomplete")
        self._io_thread = None
        if result is None:
            raise TransportUnavailable("prepared worker pipe I/O failed")
        return result

    def _exchange(self, packet):
        if self._closed:
            raise TransportUnavailable("prepared worker is closed")
        if len(packet) > MAX_FRAME:
            raise ProjectionUnavailable("oversized request")
        deadline = time.monotonic() + self.timeout
        data = memoryview(_U32.pack(len(packet)) + packet)
        try:
            if self._threaded:
                return self._exchange_blocking_pipes(data, deadline)
            while data:
                self._remaining(deadline)
                try:
                    count = os.write(self._fd_in, data)
                except BlockingIOError:
                    self._wait(self._fd_in, selectors.EVENT_WRITE, deadline)
                    continue
                if not count:
                    raise TransportUnavailable("empty write")
                data = data[count:]
            size = _U32.unpack(self._read(4, deadline))[0]
            if not 1 <= size <= MAX_FRAME:
                raise TransportUnavailable("invalid framed output size")
            return self._read(size, deadline)
        except (OSError, TransportUnavailable) as exc:
            self._close()
            raise TransportUnavailable("prepared transport failed; worker closed") from exc

    def _prepare(self, task):
        if type(task) is not SingleDecisionTask:
            raise ProjectionUnavailable("prepared task requires exact immutable host dataclass")
        if task is self._task:
            return
        self._task = None
        self._generation += 1
        raw = encode(task, {})
        header = b"AGHP" + _U64.pack(self._generation)
        reply = self._exchange(header + raw)
        if reply != b"\0" + header[4:]:
            self._close()
            raise TransportUnavailable("prepared task acknowledgement mismatch")
        self._task = task
        self.prepares += 1

    def prepare_explicit(self, task):
        """Prepare once; never invoked by the automatic route."""
        with self._lock:
            if self._closed:
                raise TransportUnavailable("prepared worker is closed")
            self._prepare(task)

    def evaluate_warm(self, task, accepted):
        """Atomic same-task check and evaluation; never prepares implicitly."""
        with self._lock:
            if self._closed:
                raise TransportUnavailable("prepared worker is closed")
            if self._task is not task:
                raise ProjectionUnavailable("task is not currently prepared")
            return self._evaluate_current(accepted)

    def _evaluate_current(self, accepted):
        if type(accepted) is not dict or len(accepted) > 16384:
            raise ProjectionUnavailable("unsupported accepted fact projection")
        self._sequence += 1
        token = _U64.pack(self._generation) + _U64.pack(self._sequence)
        parts = [b"AGHF", token, _U32.pack(len(accepted))]
        size = 24
        for fact in accepted.values():
            if type(fact) is not VerifiedClaim or fact.verdict.status != "accept":
                raise ProjectionUnavailable("only independently accepted facts")
            for value in (fact.candidate.claim_key, fact.candidate.text):
                try:
                    raw = value.encode("utf-8")
                except UnicodeEncodeError as exc:
                    raise ProjectionUnavailable("non-scalar fact; use Python reference") from exc
                if len(raw) > MAX_TEXT:
                    raise ProjectionUnavailable("oversized fact")
                size += len(raw) + 4
                if size > MAX_FRAME:
                    raise ProjectionUnavailable("oversized facts frame")
                parts.extend((_U32.pack(len(raw)), raw))
        reply = self._exchange(b"".join(parts))
        if reply[:1] == b"\x01":
            return decode(reply)  # raises explicit domain rejection
        if reply[:17] != b"\x02" + token:
            self._close()
            raise TransportUnavailable("prepared response token mismatch")
        try:
            result = decode(reply[17:])
        except ProjectionUnavailable as exc:
            self._close()
            raise TransportUnavailable("prepared response malformed; worker closed") from exc
        self.calls += 1
        return result


def reference_projection(task, accepted):
    values, conflicts = py._evidence_state(accepted)
    return {
        "decision": py._decision_state(task, values, conflicts),
        "values": values,
        "conflicts": conflicts,
        "missing": py._missing_for(task, values),
        "possible": tuple(o.option_id for o in task.options if py._possible(o, values)),
        "supported": tuple(o.option_id for o in task.options if py._supported(o, values)),
    }
