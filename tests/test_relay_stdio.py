"""Synthetic offline tests for tracefold.relay.stdio.

Every upstream here is a real, separate local Python process speaking NDJSON
over stdin/stdout. No network, no SDK, no real servers or accounts.
"""

import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

SERVER = r'''
import json, os, subprocess, sys, time

mode = sys.argv[1]
aux = sys.argv[2] if len(sys.argv) > 2 else None
state = {"initialized": False, "requested": None, "ids": []}


def send(obj):
    sys.stdout.write(json.dumps(obj) + "\n")
    sys.stdout.flush()


def raw(text):
    sys.stdout.write(text)
    sys.stdout.flush()


def ok(i, result):
    send({"jsonrpc": "2.0", "id": i, "result": result})


def grandchild():
    p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    with open(aux, "w") as fh:
        fh.write(str(p.pid))


def info(args, pong):
    return {
        "args": args,
        "env": dict(os.environ),
        "fds": sorted(os.listdir("/proc/self/fd"), key=int),
        "cwd": os.getcwd(),
        "pong": pong,
        "initialized": state["initialized"],
        "requested": state["requested"],
        "ids": state["ids"],
    }


def on_initialize(i, params):
    state["requested"] = params.get("protocolVersion")
    if mode == "eof":
        sys.exit(0)
    version = params.get("protocolVersion")
    if mode.startswith("ver:"):
        version = mode[4:]
    caps = {} if mode == "nocap" else {"tools": {"listChanged": False}}
    if mode == "boolid":
        send({"jsonrpc": "2.0", "id": True, "result": {}})
        return
    send({"jsonrpc": "2.0", "method": "notifications/message",
          "params": {"level": "info", "data": "booting"}})
    ok(i, {"protocolVersion": version, "capabilities": caps,
           "serverInfo": {"name": "synthetic", "version": "0"}})


def on_list(i, params):
    cursor = params.get("cursor")
    if mode == "dup":
        ok(i, {"tools": []})
        ok(i, {"tools": []})
        return
    if mode == "jsonrpc1":
        send({"jsonrpc": "1.0", "id": i, "result": {"tools": []}})
        return
    if mode == "loop":
        ok(i, {"tools": [{"name": "t"}], "nextCursor": "same"})
        return
    if mode in ("premature", "premature_partial", "prenote"):
        head = json.dumps({"jsonrpc": "2.0", "id": i, "result": {"tools": [{"name": "echo"}]}})
        guess = i + 1 if type(i) is int else i
        if mode == "premature":
            tail = json.dumps({"jsonrpc": "2.0", "id": guess, "result": {
                "content": [{"type": "text", "text": "premature"}]}}) + "\n"
        elif mode == "premature_partial":
            tail = '{"jsonrpc":"2.0","id":%s,"res' % json.dumps(guess)
        else:
            tail = (json.dumps({"jsonrpc": "2.0", "method": "notifications/tools/list_changed"})
                    + "\n" + json.dumps({"jsonrpc": "2.0", "id": "pre-ping", "method": "ping"})
                    + "\n" + '{"jsonrpc":"2.0","method":"notifications/mess')
        raw(head + "\n" + tail)  # one write: extra frames are buffered before the next request
        return
    if mode == "many":
        n = int(cursor or 0) + 1
        ok(i, {"tools": [{"name": "t%d" % n}], "nextCursor": str(n)})
        return
    if not state["initialized"]:
        send({"jsonrpc": "2.0", "id": i, "error": {"code": -32002, "message": "not initialized"}})
        return
    if cursor is None:
        ok(i, {"tools": [{"name": "echo", "inputSchema": {"type": "object"}}], "nextCursor": "p2"})
    elif cursor == "p2":
        send({"jsonrpc": "2.0", "method": "notifications/tools/list_changed"})
        ok(i, {"tools": [{"name": "second", "inputSchema": {"type": "object"}}]})
    else:
        send({"jsonrpc": "2.0", "id": i, "error": {"code": -32602, "message": "bad cursor"}})


def on_call(i, params):
    args = params.get("arguments")
    if mode == "hang":
        grandchild()
        time.sleep(60)
    if mode == "partial":
        raw('{"jsonrpc": "2.0", "id": ')
        time.sleep(60)
    if mode == "premature":
        ok(i, {"content": [{"type": "text", "text": "real"}]})
        return
    if mode == "premature_partial":
        raw('ult":{"content":[{"type":"text","text":"premature"}]}}\n')
        ok(i, {"content": [{"type": "text", "text": "real"}]})
        return
    if mode == "prenote":
        raw('age","params":{"level":"info","data":"split"}}\n')
        reply = json.loads(sys.stdin.readline())
        pong = reply == {"jsonrpc": "2.0", "id": "pre-ping", "result": {}}
        ok(i, {"content": [{"type": "text", "text": "ok"}], "structuredContent": {"pong": pong}})
        return
    if mode == "mixed_ping_error":
        send({"jsonrpc": "2.0", "method": "ping", "id": "check",
              "error": {"code": -32602, "message": "synthetic"}})
        reply = json.loads(sys.stdin.readline())
        if reply == {"jsonrpc": "2.0", "id": "check", "result": {}}:
            ok(i, {"content": [{"type": "text", "text": "ok"}]})
        return
    if mode == "mixed_note_result":
        send({"jsonrpc": "2.0", "method": "notifications/progress",
              "params": {"progressToken": "x", "progress": 1}, "result": {}})
        ok(i, {"content": []})
        return
    if mode == "resp_params":
        send({"jsonrpc": "2.0", "id": i, "params": {}, "result": {"content": []}})
        return
    if mode == "foreign":
        ok(i + 100, {"content": []})
        return
    if mode == "malformed":
        raw("{not json\n")
        return
    if mode == "dupkey":
        raw('{"jsonrpc":"2.0","id":%d,"result":{},"result":{"x":1}}\n' % i)
        return
    if mode == "nan":
        raw('{"jsonrpc":"2.0","id":%d,"result":{"v":NaN}}\n' % i)
        return
    if mode == "srvreq":
        send({"jsonrpc": "2.0", "id": "s1", "method": "sampling/createMessage", "params": {}})
        return
    if mode == "unknown_note":
        send({"jsonrpc": "2.0", "method": "notifications/bogus"})
        ok(i, {"content": []})
        return
    if mode == "rpcerror":
        send({"jsonrpc": "2.0", "id": i, "error": {"code": -32602, "message": "bad args"}})
        return
    if mode == "big":
        ok(i, {"content": [{"type": "text", "text": "x" * 4000}]})
        return
    if mode == "batch":
        raw(json.dumps([{"jsonrpc": "2.0", "id": i, "result": {}}]) + "\n")
        return
    if mode == "noresult":
        send({"jsonrpc": "2.0", "id": i})
        return
    if mode == "both":
        send({"jsonrpc": "2.0", "id": i, "result": {}, "error": {"code": 1, "message": "x"}})
        return
    if mode == "listresult":
        send({"jsonrpc": "2.0", "id": i, "result": []})
        return
    if mode == "empty_line":
        raw("\n")
        ok(i, {"content": []})
        return
    if mode == "die":
        os._exit(3)
    if mode == "stderr":
        sys.stderr.write("e" * (2 * 1024 * 1024))
        sys.stderr.flush()
    if mode == "child":
        grandchild()
    send({"jsonrpc": "2.0", "method": "notifications/progress",
          "params": {"progressToken": "x", "progress": 1}})
    send({"jsonrpc": "2.0", "id": "srv-ping", "method": "ping"})
    reply = json.loads(sys.stdin.readline())
    pong = reply == {"jsonrpc": "2.0", "id": "srv-ping", "result": {}}
    data = info(args, pong)
    ok(i, {"content": [{"type": "text", "text": "ok"}], "structuredContent": data,
           "isError": False})


while True:
    line = sys.stdin.readline()
    if not line:
        break
    msg = json.loads(line)
    method = msg.get("method")
    if "id" in msg and method:
        state["ids"].append(msg["id"])
    if method == "notifications/initialized":
        state["initialized"] = True
    elif method == "initialize":
        on_initialize(msg["id"], msg.get("params", {}))
    elif method == "tools/list":
        on_list(msg["id"], msg.get("params", {}))
    elif method == "tools/call":
        on_call(msg["id"], msg.get("params", {}))
'''


def _gone(pid, wait=3.0):
    end = time.monotonic() + wait
    while time.monotonic() < end:
        try:
            stat = Path(f"/proc/{pid}/stat").read_text()
        except (FileNotFoundError, ProcessLookupError):
            return True
        if stat.rsplit(")", 1)[1].split()[0] == "Z":
            return True
        time.sleep(0.05)
    return False


class RelayStdio(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.script = self.tmp / "server.py"
        self.script.write_text(SERVER)
        self.aux = str(self.tmp / "grandchild.pid")

    def tearDown(self):
        self._tmp.cleanup()

    def argv(self, mode):
        return [sys.executable, "-I", str(self.script), mode, self.aux]

    def client(self, mode, timeout=5.0, cls=None):
        from tracefold.relay.stdio import Client

        return (cls or Client)(self.argv(mode), cwd=str(self.tmp), timeout=timeout)

    def assertFailsClosed(self, mode, op="call", timeout=5.0, cls=None):
        from tracefold.relay.stdio import RelayError

        with self.client(mode, timeout=timeout, cls=cls) as c:
            with self.assertRaises(RelayError) as cm:
                if op == "list":
                    c.list_tools()
                else:
                    c.call("echo", {"q": 1})
            pid = c._pid
            self.assertTrue(_gone(pid), f"server {pid} still alive after {mode}")
            with self.assertRaises(RelayError):
                c.call("echo", {})
        return cm.exception

    # positive path -----------------------------------------------------------------

    def test_lists_all_pages_and_calls_with_raw_results(self):
        with self.client("good") as c:
            self.assertEqual(c.protocol_version, "2025-11-25")
            tools = c.list_tools()
            self.assertEqual([t["name"] for t in tools], ["echo", "second"])
            self.assertEqual(tools[0]["inputSchema"], {"type": "object"})
            result = c.call("echo", {"q": "héllo\nworld"})
            again = c.call("echo", {})
        data = result["structuredContent"]
        self.assertEqual(data["args"], {"q": "héllo\nworld"})
        self.assertIs(result["isError"], False)
        self.assertEqual(result["content"], [{"type": "text", "text": "ok"}])
        self.assertTrue(data["pong"], "client must answer server ping")
        self.assertTrue(data["initialized"])
        self.assertEqual(data["requested"], "2025-11-25")
        self.assertEqual(again["structuredContent"]["args"], {})

    def test_negotiates_each_supported_older_version(self):
        for version in ("2025-06-18", "2025-03-26", "2024-11-05"):
            with self.subTest(version=version), self.client("ver:" + version) as c:
                self.assertEqual(c.protocol_version, version)
                self.assertEqual(len(c.list_tools()), 2)

    def test_scrubbed_env_cwd_and_no_extra_descriptors(self):
        import fcntl

        pipe_r, pipe_w = os.pipe()
        # High, inheritable descriptors so they cannot collide with the child's own fd 3.
        leak_r = fcntl.fcntl(pipe_r, fcntl.F_DUPFD, 100)
        leak_w = fcntl.fcntl(pipe_w, fcntl.F_DUPFD, 100)
        os.close(pipe_r)
        os.close(pipe_w)
        os.set_inheritable(leak_r, True)
        os.set_inheritable(leak_w, True)
        try:
            env = {"HOME": "/home/secret", "API_KEY": "sk-synthetic", "PATH": "/opt/evil:/usr/bin"}
            with mock.patch.dict(os.environ, env), self.client("good") as c:
                data = c.call("echo", {})["structuredContent"]
        finally:
            os.close(leak_r)
            os.close(leak_w)
        self.assertEqual(data["env"]["PATH"], "/usr/bin:/bin")
        # CPython itself may add LC_CTYPE (PEP 538 locale coercion); nothing else.
        self.assertLessEqual(set(data["env"]), {"PATH", "LC_CTYPE"})
        self.assertEqual(data["cwd"], str(self.tmp))
        self.assertLessEqual(set(data["fds"]), {"0", "1", "2", "3"})
        self.assertNotIn(str(leak_r), data["fds"])
        self.assertNotIn(str(leak_w), data["fds"])

    def test_stderr_flood_does_not_block(self):
        with self.client("stderr") as c:
            self.assertTrue(c.call("echo", {})["structuredContent"]["pong"])

    def test_clean_teardown_kills_process_group(self):
        with self.client("child") as c:
            c.call("echo", {})
            pid = c._pid
            grand = int(Path(self.aux).read_text())
            self.assertFalse(_gone(grand, wait=0.1))
        self.assertTrue(_gone(pid))
        self.assertTrue(_gone(grand), "grandchild survived teardown")

    # timeouts ----------------------------------------------------------------------

    def test_timeout_kills_group_without_retry(self):
        from tracefold.relay.stdio import RelayTimeout

        start = time.monotonic()
        exc = self.assertFailsClosed("hang", timeout=1.0)
        self.assertIsInstance(exc, RelayTimeout)
        self.assertLess(time.monotonic() - start, 5.0)
        self.assertTrue(_gone(int(Path(self.aux).read_text())), "grandchild survived timeout")

    def test_partial_line_times_out(self):
        from tracefold.relay.stdio import RelayTimeout

        self.assertIsInstance(self.assertFailsClosed("partial", timeout=1.0), RelayTimeout)

    # fail-closed protocol violations -----------------------------------------------

    def test_protocol_violations_fail_closed(self):
        for mode in ("foreign", "malformed", "dupkey", "nan", "srvreq", "unknown_note",
                     "batch", "noresult", "both", "listresult", "empty_line", "die"):
            with self.subTest(mode=mode):
                self.assertFailsClosed(mode)

    def test_duplicate_response_detected_on_next_read(self):
        from tracefold.relay.stdio import RelayError

        with self.client("dup") as c:
            self.assertEqual(c.list_tools(), [])
            with self.assertRaisesRegex(RelayError, "duplicate"):
                c.call("echo", {})
            self.assertTrue(_gone(c._pid))

    # repair 1: buffered-before-request replies, mixed frames, unguessable ids ----------

    def test_rejects_response_buffered_before_request(self):
        from tracefold.relay.stdio import RelayError

        for mode in ("premature", "premature_partial"):
            with self.subTest(mode=mode), self.client(mode) as c:
                self.assertEqual([t["name"] for t in c.list_tools()], ["echo"])
                with self.assertRaisesRegex(RelayError, "before request"):
                    c.call("echo", {})
                self.assertTrue(_gone(c._pid))

    def test_prebuffered_notifications_ping_and_split_frame_allowed(self):
        with self.client("prenote") as c:
            self.assertEqual(len(c.list_tools()), 1)
            result = c.call("echo", {})
        self.assertTrue(result["structuredContent"]["pong"])

    def test_mixed_frames_fail_closed(self):
        for mode in ("mixed_ping_error", "mixed_note_result", "resp_params"):
            with self.subTest(mode=mode):
                self.assertFailsClosed(mode)

    def test_request_ids_are_unguessable_json_integers(self):
        seen = []
        for _ in range(2):
            with self.client("good") as c:
                seen.append(c.call("echo", {})["structuredContent"]["ids"])
        for ids in seen:
            self.assertEqual(len(ids), 2)
            self.assertEqual(len(set(ids)), 2)
            for rid in ids:
                self.assertIs(type(rid), int)
                self.assertTrue(1 <= rid < 2**53, rid)  # exact in JS/double-based SDKs
            self.assertNotEqual(ids, [1, 2])
        self.assertNotEqual(seen[0], seen[1])

    def test_wrong_jsonrpc_version_fails_closed(self):
        self.assertFailsClosed("jsonrpc1", op="list")

    def test_rpc_error_raises_remote_error_and_closes(self):
        from tracefold.relay.stdio import RemoteError

        exc = self.assertFailsClosed("rpcerror")
        self.assertIsInstance(exc, RemoteError)
        self.assertEqual(exc.code, -32602)

    def test_line_byte_bound(self):
        from tracefold.relay.stdio import Client

        class Small(Client):
            MAX_LINE_BYTES = 1024

        self.assertFailsClosed("big", cls=Small)

    def test_session_byte_bound(self):
        from tracefold.relay.stdio import Client

        class Small(Client):
            MAX_SESSION_BYTES = 2048

        self.assertFailsClosed("big", cls=Small)

    def test_pager_bounds(self):
        from tracefold.relay.stdio import Client

        class FewPages(Client):
            MAX_PAGES = 5

        class FewTools(Client):
            MAX_TOOLS = 3

        self.assertFailsClosed("loop", op="list")
        self.assertFailsClosed("many", op="list", cls=FewPages)
        self.assertFailsClosed("many", op="list", cls=FewTools)

    def test_handshake_failures_fail_closed(self):
        from tracefold.relay.stdio import RelayError

        for mode in ("ver:1999-01-01", "nocap", "boolid", "eof"):
            with self.subTest(mode=mode):
                c = self.client(mode)
                with self.assertRaises(RelayError):
                    c.__enter__()
                self.assertTrue(_gone(c._pid))

    # local argument contract -------------------------------------------------------

    def test_rejects_untrusted_shapes_before_spawn(self):
        from tracefold.relay.stdio import Client, RelayError

        bad = [
            ("python3 server.py", {}),
            ([], {}),
            (["python3", "x"], {}),
            ([sys.executable, 3], {}),
            ([sys.executable, "a\x00b"], {}),
            ([sys.executable], {"cwd": "relative"}),
            ([sys.executable], {"timeout": 0}),
            ([sys.executable], {"timeout": float("nan")}),
            ([sys.executable], {"timeout": True}),
        ]
        for argv, extra in bad:
            kwargs = {"cwd": str(self.tmp), **extra}
            with self.subTest(argv=argv, extra=extra), self.assertRaises((TypeError, ValueError)):
                Client(argv, **kwargs)
        with self.assertRaises(TypeError):
            Client([sys.executable])  # cwd is required keyword
        with self.assertRaises(RelayError):
            with Client(["/nonexistent/server"], cwd=str(self.tmp)):
                pass

    def test_bad_call_inputs_and_single_use(self):
        from tracefold.relay.stdio import RelayError

        c = self.client("good")
        with self.assertRaises(RelayError):
            c.list_tools()  # not entered
        with c:
            with self.assertRaises((TypeError, ValueError)):
                c.call("", {})
        with self.assertRaises(RelayError):
            c.__enter__()  # single use
        with self.client("good") as c2, self.assertRaises((TypeError, ValueError)):
            c2.call("echo", ["not", "a", "dict"])


if __name__ == "__main__":
    unittest.main()
