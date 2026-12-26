"""Bounded serial stdio MCP client for one approved upstream server.

Transport is a child process speaking newline-delimited JSON-RPC 2.0 on its
stdin/stdout. Nothing else: no shell, no network, no SDK, stderr goes to
/dev/null, the environment is scrubbed to ``PATH=/usr/bin:/bin`` and no file
descriptors beyond 0/1/2 are inherited. The child runs in its own session so
the whole process group can be killed on timeout, failure or exit.

The client is deliberately small and strict. Any protocol surprise (malformed
or oversized line, duplicate or foreign response id, a response that was
already written before its request was sent, a frame mixing request and
response fields, unexpected server request or notification, JSON-RPC error,
EOF, deadline) raises :class:`RelayError`, kills the process group and makes
the client unusable. Request ids are unpredictable JSON integers below 2**53.
There are no retries. Results are returned raw; the parent owns argv/config
trust, grants and all result/schema validation.

    with Client([abs_exe, *args], cwd="/abs/dir", timeout=10.0) as c:
        tools = c.list_tools()          # list[dict], every page
        result = c.call(name, args)     # raw CallToolResult dict
"""

from __future__ import annotations

import json
import math
import os
import secrets
import select
import signal
import subprocess
import time
from typing import Any

__all__ = [
    "SUPPORTED_PROTOCOL_VERSIONS",
    "Client",
    "RelayError",
    "RelayTimeout",
    "RemoteError",
]

SUPPORTED_PROTOCOL_VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")
SAFE_PATH = "/usr/bin:/bin"
CLIENT_INFO = {"name": "tracefold-relay", "version": "0.1.0"}

# Server-to-client notifications that carry no obligation for a tools-only client.
BENIGN_NOTIFICATIONS = frozenset(
    {
        "notifications/message",
        "notifications/progress",
        "notifications/tools/list_changed",
        "notifications/resources/list_changed",
        "notifications/resources/updated",
        "notifications/prompts/list_changed",
    }
)


class RelayError(Exception):
    """The upstream session failed; it has been torn down."""


class RelayTimeout(RelayError):
    """A request missed its deadline; the process group was killed."""


class RemoteError(RelayError):
    """The server answered with a JSON-RPC error object."""

    def __init__(self, code: int, message: str):
        super().__init__(f"server error {code}: {message[:200]}")
        self.code = code
        self.message = message


def _no_duplicate_keys(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in pairs:
        if key in out:
            raise ValueError("duplicate key")
        out[key] = value
    return out


def _no_constants(name: str) -> Any:
    raise ValueError(f"non-standard JSON constant {name}")


def _short(value: Any) -> str:
    return repr(value)[:80]


class Client:
    """Single-use, serial, bounded stdio MCP client (see module docstring)."""

    MAX_LINE_BYTES = 4 * 1024 * 1024
    MAX_SESSION_BYTES = 64 * 1024 * 1024
    MAX_PAGES = 100
    MAX_TOOLS = 10_000
    MAX_INTERLEAVED = 1_000
    CLOSE_GRACE = 1.0
    READ_CHUNK = 64 * 1024

    def __init__(self, argv: list[str], *, cwd: str, timeout: float = 10.0):
        if not isinstance(argv, list) or not argv:
            raise ValueError("argv must be a non-empty list of str")
        for part in argv:
            if not isinstance(part, str) or "\x00" in part:
                raise ValueError("argv items must be str without NUL")
        if not os.path.isabs(argv[0]):
            raise ValueError("argv[0] must be an absolute executable path")
        if not isinstance(cwd, str) or "\x00" in cwd or not os.path.isabs(cwd):
            raise ValueError("cwd must be an absolute path str")
        if (
            isinstance(timeout, bool)
            or not isinstance(timeout, (int, float))
            or not math.isfinite(timeout)
            or timeout <= 0
        ):
            raise ValueError("timeout must be a finite positive number")
        self._argv = list(argv)
        self._cwd = cwd
        self._timeout = float(timeout)
        self._state = "new"
        self._proc: subprocess.Popen[bytes] | None = None
        self._pid: int | None = None
        self._buf = bytearray()
        self._stale = 0  # leading _buf bytes received before the in-flight request was sent
        self._read_total = 0
        self._used_ids: set[int] = set()
        self._done_ids: set[int] = set()
        self.protocol_version: str | None = None
        self.server_info: Any = None

    # context management ------------------------------------------------------------

    def __enter__(self) -> Client:
        if self._state != "new":
            raise RelayError("client is single-use")
        self._state = "open"
        try:
            self._spawn()
            deadline = self._deadline()
            result = self._request(
                "initialize",
                {
                    "protocolVersion": SUPPORTED_PROTOCOL_VERSIONS[0],
                    "capabilities": {},
                    "clientInfo": dict(CLIENT_INFO),
                },
                deadline,
            )
            version = result.get("protocolVersion")
            if version not in SUPPORTED_PROTOCOL_VERSIONS:
                raise RelayError(f"unsupported protocol version {_short(version)}")
            caps = result.get("capabilities")
            if not isinstance(caps, dict) or "tools" not in caps:
                raise RelayError("server does not declare the tools capability")
            self.protocol_version = version
            self.server_info = result.get("serverInfo")
            self._send({"jsonrpc": "2.0", "method": "notifications/initialized"}, deadline)
        except BaseException:
            self._fail()
            raise
        return self

    def __exit__(self, *exc: object) -> None:
        if self._state == "open":
            self._state = "closed"
            self._teardown(graceful=True)

    # public API ---------------------------------------------------------------------

    def list_tools(self) -> list[dict[str, Any]]:
        """Return every raw tool dict across all pages, within one deadline."""
        self._check_open()
        try:
            deadline = self._deadline()
            tools: list[dict[str, Any]] = []
            cursor: str | None = None
            seen: set[str] = set()
            for _ in range(self.MAX_PAGES):
                params = {} if cursor is None else {"cursor": cursor}
                result = self._request("tools/list", params, deadline)
                page = result.get("tools")
                if not isinstance(page, list) or not all(isinstance(t, dict) for t in page):
                    raise RelayError("tools/list result.tools must be a list of objects")
                tools.extend(page)
                if len(tools) > self.MAX_TOOLS:
                    raise RelayError("tool count bound exceeded")
                cursor = result.get("nextCursor")
                if cursor is None:
                    return tools
                if not isinstance(cursor, str) or not cursor or cursor in seen:
                    raise RelayError("invalid or repeated nextCursor")
                seen.add(cursor)
            raise RelayError("page bound exceeded")
        except BaseException:
            self._fail()
            raise

    def call(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        """Invoke one tool and return the raw CallToolResult dict."""
        self._check_open()
        if not isinstance(name, str) or not name:
            raise ValueError("tool name must be a non-empty str")
        if not isinstance(arguments, dict):
            raise ValueError("arguments must be a dict")
        try:
            return self._request(
                "tools/call", {"name": name, "arguments": arguments}, self._deadline()
            )
        except BaseException:
            self._fail()
            raise

    # process lifecycle ---------------------------------------------------------------

    def _spawn(self) -> None:
        try:
            proc = subprocess.Popen(
                self._argv,
                cwd=self._cwd,
                env={"PATH": SAFE_PATH},
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                shell=False,
                close_fds=True,
                pass_fds=(),
                start_new_session=True,
                bufsize=0,
            )
        except (OSError, ValueError) as exc:
            raise RelayError(f"spawn failed: {type(exc).__name__}") from None
        self._proc = proc
        self._pid = proc.pid
        assert proc.stdin is not None and proc.stdout is not None
        os.set_blocking(proc.stdin.fileno(), False)
        os.set_blocking(proc.stdout.fileno(), False)

    def _check_open(self) -> None:
        if self._state != "open" or self._proc is None:
            raise RelayError("client is not open")

    def _fail(self) -> None:
        self._state = "closed"
        self._teardown(graceful=False)

    def _teardown(self, *, graceful: bool) -> None:
        proc, self._proc = self._proc, None
        if proc is None:
            return
        pid = proc.pid
        try:
            if proc.stdin is not None:
                proc.stdin.close()
        except OSError:
            pass
        if graceful:
            end = time.monotonic() + self.CLOSE_GRACE
            while time.monotonic() < end:
                try:
                    # WNOWAIT keeps the leader as a zombie so its pgid cannot be reused
                    # before the group kill below.
                    if os.waitid(os.P_PID, pid, os.WEXITED | os.WNOHANG | os.WNOWAIT):
                        break
                except ChildProcessError:
                    break
                time.sleep(0.01)
        try:
            os.killpg(pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            pass
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            pass
        if proc.stdout is not None:
            proc.stdout.close()
        self._buf.clear()

    # framing ---------------------------------------------------------------------------

    def _deadline(self) -> float:
        return time.monotonic() + self._timeout

    def _remaining_ms(self, deadline: float) -> int:
        left = deadline - time.monotonic()
        if left <= 0:
            raise RelayTimeout("deadline exceeded")
        return max(1, math.ceil(left * 1000))

    def _send(self, obj: dict[str, Any], deadline: float) -> None:
        assert self._proc is not None and self._proc.stdin is not None
        try:
            text = json.dumps(obj, ensure_ascii=True, allow_nan=False, separators=(",", ":"))
        except (TypeError, ValueError, RecursionError) as exc:
            raise RelayError(f"message is not strict JSON: {type(exc).__name__}") from None
        data = memoryview(text.encode("ascii") + b"\n")
        if len(data) > self.MAX_LINE_BYTES:
            raise RelayError("outgoing message exceeds line bound")
        fd = self._proc.stdin.fileno()
        poller = select.poll()
        poller.register(fd, select.POLLOUT)
        while data:
            if not poller.poll(self._remaining_ms(deadline)):
                raise RelayTimeout("deadline exceeded while writing")
            try:
                n = os.write(fd, data)
            except BlockingIOError:
                continue
            except OSError:
                raise RelayError("server closed stdin") from None
            data = data[n:]

    def _read_message(self, deadline: float) -> tuple[Any, bool]:
        """Return the next frame and whether it began before the current request was sent."""
        assert self._proc is not None and self._proc.stdout is not None
        fd = self._proc.stdout.fileno()
        while True:
            nl = self._buf.find(b"\n")
            if nl >= 0:
                early = self._stale > 0
                self._stale = max(0, self._stale - (nl + 1))
                line = bytes(self._buf[:nl])
                del self._buf[: nl + 1]
                if line.endswith(b"\r"):
                    line = line[:-1]
                if len(line) > self.MAX_LINE_BYTES:
                    raise RelayError("incoming line exceeds bound")
                if not line.strip():
                    raise RelayError("empty line on stdout")
                try:
                    msg = json.loads(
                        line.decode("utf-8"),
                        object_pairs_hook=_no_duplicate_keys,
                        parse_constant=_no_constants,
                    )
                except (ValueError, RecursionError):
                    raise RelayError("malformed JSON line") from None
                return msg, early
            if len(self._buf) > self.MAX_LINE_BYTES:
                raise RelayError("incoming line exceeds bound")
            poller = select.poll()
            poller.register(fd, select.POLLIN)
            if not poller.poll(self._remaining_ms(deadline)):
                raise RelayTimeout("deadline exceeded while reading")
            try:
                chunk = os.read(fd, self.READ_CHUNK)
            except BlockingIOError:
                continue
            if not chunk:
                raise RelayError("server closed stdout")
            self._take_chunk(chunk)

    def _take_chunk(self, chunk: bytes) -> None:
        self._read_total += len(chunk)
        if self._read_total > self.MAX_SESSION_BYTES:
            raise RelayError("session byte bound exceeded")
        self._buf += chunk

    def _drain_ready(self) -> None:
        """Pull whatever stdout already holds (without waiting) into the buffer."""
        assert self._proc is not None and self._proc.stdout is not None
        fd = self._proc.stdout.fileno()
        poller = select.poll()
        poller.register(fd, select.POLLIN)
        while len(self._buf) <= self.MAX_LINE_BYTES and poller.poll(0):
            try:
                chunk = os.read(fd, self.READ_CHUNK)
            except BlockingIOError:
                return
            if not chunk:
                return  # EOF surfaces on the next blocking read
            self._take_chunk(chunk)

    # JSON-RPC --------------------------------------------------------------------------

    def _new_id(self) -> int:
        # Unpredictable JSON integer ids, exact in double-based peers (< 2**53), never reused.
        while True:
            rid = secrets.randbelow(2**53 - 1) + 1
            if rid not in self._used_ids:
                self._used_ids.add(rid)
                return rid

    def _request(self, method: str, params: dict[str, Any], deadline: float) -> dict[str, Any]:
        rid = self._new_id()
        # Everything the server wrote before it could have seen this request is "early":
        # notifications and pings are fine there, responses never are.
        self._drain_ready()
        self._stale = len(self._buf)
        self._send({"jsonrpc": "2.0", "id": rid, "method": method, "params": params}, deadline)
        for _ in range(self.MAX_INTERLEAVED + 1):
            msg, early = self._read_message(deadline)
            if not isinstance(msg, dict):
                raise RelayError("message is not a JSON object (batches unsupported)")
            if msg.get("jsonrpc") != "2.0":
                raise RelayError("missing or wrong jsonrpc version")
            if "method" in msg:
                if "result" in msg or "error" in msg:
                    raise RelayError("mixed frame: server message carries result/error")
                self._handle_server_message(msg, deadline)
                continue
            if early:
                mid = msg.get("id")
                if type(mid) is int and mid in self._done_ids:
                    raise RelayError(f"duplicate response id {mid}")
                raise RelayError("response received before request was sent")
            return self._take_response(msg, rid)
        raise RelayError("too many interleaved server messages")

    def _handle_server_message(self, msg: dict[str, Any], deadline: float) -> None:
        method = msg["method"]
        if not isinstance(method, str):
            raise RelayError("server method must be a str")
        params = msg.get("params", {})
        if not isinstance(params, dict):
            raise RelayError("server params must be an object")
        if "id" in msg:
            sid = msg["id"]
            valid_id = isinstance(sid, str) or (type(sid) is int)
            if method == "ping" and valid_id:
                self._send({"jsonrpc": "2.0", "id": sid, "result": {}}, deadline)
                return
            raise RelayError(f"unsupported server request {_short(method)}")
        if method not in BENIGN_NOTIFICATIONS:
            raise RelayError(f"unexpected notification {_short(method)}")

    def _take_response(self, msg: dict[str, Any], rid: int) -> dict[str, Any]:
        if "id" not in msg:
            raise RelayError("response without id")
        if "params" in msg:
            raise RelayError("mixed frame: response carries params")
        mid = msg["id"]
        if type(mid) is not int:
            raise RelayError(f"foreign response id {_short(mid)}")
        if mid in self._done_ids:
            raise RelayError(f"duplicate response id {mid}")
        if mid != rid:
            raise RelayError(f"foreign response id {mid}")
        has_result, has_error = "result" in msg, "error" in msg
        if has_result == has_error:
            raise RelayError("response must carry exactly one of result/error")
        self._done_ids.add(mid)
        if has_error:
            err = msg["error"]
            if (
                not isinstance(err, dict)
                or type(err.get("code")) is not int
                or not isinstance(err.get("message"), str)
            ):
                raise RelayError("malformed error object")
            raise RemoteError(err["code"], err["message"])
        result = msg["result"]
        if not isinstance(result, dict):
            raise RelayError("result must be an object")
        return result
