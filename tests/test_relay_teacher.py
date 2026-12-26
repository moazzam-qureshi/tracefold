"""OFFLINE protocol-contract tests for tracefold.relay.teacher.

Every stream line here is a SYNTHETIC local fixture shaped after the Claude Code
print-mode stream-json contract. No Claude CLI, model, account, auth probe or
network is used: `claude` is always a throwaway python script written by the test.
"""

import json
import os
import pwd
import tempfile
import time
import unittest
from unittest import mock

from tracefold.relay import teacher

MARK = "SYNTHETIC-SECRET-MARKER"
OPUS = "claude-opus-5-6"  # synthetic fixture value
AUTH_OK = {
    "loggedIn": True,
    "authMethod": "claude.ai",
    "apiProvider": "firstParty",
    "subscriptionType": "pro",
    "email": MARK,
}
TOOL = {"name": "lookup_total", "program": {"op": "sum", "note": MARK}}

FAKE = r"""#!/usr/bin/python3 -I
import json, os, subprocess, sys, time
REC, MODE, AUTH, AUTH_EXIT, STREAM, STREAM_EXIT = %r, %r, %r, %r, %r, %r
argv = sys.argv[1:]
rec = {"argv": argv, "env": dict(os.environ), "cwd": os.getcwd(), "ls": os.listdir("."),
       "fds": sorted(os.listdir("/proc/self/fd")), "tmpls": os.listdir(os.environ["TMPDIR"])}
rec["stdin"] = sys.stdin.read()
auth = argv[:2] == ["auth", "status"]
if MODE == "litter" and auth:
    for d in (".", os.environ["TMPDIR"]):
        with open(os.path.join(d, "CLAUDE.md"), "w") as f:
            f.write("left by preflight")
if MODE == "sleep" and not auth:
    g = subprocess.Popen(["/bin/sleep", "60"])
    rec["grandchild"] = g.pid
with open(REC, "a") as f:
    f.write(json.dumps(rec) + "\n")
if auth:
    if MODE == "mutate":
        with open(sys.argv[0], "a") as f:
            f.write("\n# drift\n")
    sys.stdout.write(AUTH)
    sys.exit(AUTH_EXIT)
if MODE == "sleep":
    time.sleep(60)
if MODE == "flood":
    sys.stdout.write("x" * (3 * 1024 * 1024))
sys.stdout.write(STREAM.replace("__CWD__", json.dumps(os.getcwd())[1:-1]))
sys.exit(STREAM_EXIT)
"""


def line(obj):
    return json.dumps(obj)


def init(**over):
    ev = {
        "type": "system",
        "subtype": "init",
        "session_id": "s1",
        "model": OPUS,
        "tools": [],
        "mcp_servers": [],
        "permissionMode": "dontAsk",
        "apiKeySource": "none",
        "cwd": "__CWD__",
        "slash_commands": [],
        "claude_code_version": "0.0.0-synthetic",
    }
    ev.update(over)
    return ev


def assistant(text=None, **over):
    content = [{"type": "text", "text": text if text is not None else json.dumps(TOOL)}]
    ev = {
        "type": "assistant",
        "session_id": "s1",
        "parent_tool_use_id": None,
        "message": {"id": "msg_synthetic", "model": OPUS, "role": "assistant", "content": content},
    }
    ev.update(over)
    return ev


def result(value=TOOL, raw=None, **over):
    ev = {
        "type": "result",
        "subtype": "success",
        "is_error": False,
        "num_turns": 1,
        "session_id": "s1",
        "result": raw if raw is not None else json.dumps(value),
        "permission_denials": [],
        "api_error_status": None,
    }
    ev.update(over)
    return ev


def stream(*events):
    return "".join((e if isinstance(e, str) else line(e)) + "\n" for e in events)


OK_STREAM = stream(init(), assistant(), {"type": "rate_limit_event"}, result())


class Base(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="tf-teacher-test-")
        self.rec = os.path.join(self.dir, "rec.jsonl")
        self.troot = os.path.join(self.dir, "troot")
        os.mkdir(self.troot, 0o700)
        p = mock.patch.object(tempfile, "tempdir", self.troot)
        p.start()
        self.addCleanup(p.stop)

    def tearDown(self):
        import shutil

        shutil.rmtree(self.dir, ignore_errors=True)

    def fake(self, stream_text=OK_STREAM, auth=None, mode="", auth_exit=0, stream_exit=0):
        auth_text = (
            json.dumps(AUTH_OK if auth is None else auth) if not isinstance(auth, str) else auth
        )
        path = os.path.join(self.dir, "claude")
        with open(path, "w") as f:
            f.write(FAKE % (self.rec, mode, auth_text, auth_exit, stream_text, stream_exit))
        os.chmod(path, 0o700)
        return path

    def records(self):
        if not os.path.exists(self.rec):
            return []
        with open(self.rec) as f:
            return [json.loads(x) for x in f]

    def refused(self, code, packet=None, **kw):
        with self.assertRaises(teacher.TeacherError) as cm:
            teacher.compile_tool({"task": "synthetic"} if packet is None else packet, **kw)
        exc = cm.exception
        self.assertEqual(str(exc), code)
        self.assertEqual(exc.args, (code,))
        self.assertNotIn(MARK, repr(exc))
        self.assertIsNone(exc.__cause__)
        self.assertIsNone(exc.__context__)  # nothing chained that could carry content
        self.assertEqual(os.listdir(self.troot), [])  # no files persisted
        return exc


class PacketGate(unittest.TestCase):
    def test_non_dict_packet_refused_before_any_spawn(self):
        with self.assertRaises(teacher.TeacherError) as cm:
            teacher.compile_tool(["not", "a", "dict"], claude="/usr/bin/false")
        self.assertEqual(str(cm.exception), "packet")


class Gates(Base):
    def test_bad_packets_refused_without_spawn(self):
        claude = self.fake()
        for bad in (
            {"x": float("nan")},
            {1: "non-string key"},
            {"x": object()},
            {"x": "y" * (teacher.MAX_PACKET + 1)},
            {"x": {1, 2}},
        ):
            self.refused("packet", packet=bad, claude=claude)
        self.assertEqual(self.records(), [])

    def test_bad_executables_refused_without_spawn(self):
        claude = self.fake()
        os.chmod(claude, 0o600)
        self.refused("executable", claude=claude)
        os.chmod(claude, 0o722)
        self.refused("executable", claude=claude)
        os.chmod(claude, 0o700)
        for bad in ("claude", "", "rel/claude", self.dir, claude + "-missing", None, 7):
            self.refused("executable", claude=bad)
        self.assertEqual(self.records(), [])

    def test_bad_timeouts_refused_without_spawn(self):
        claude = self.fake()
        for bad in (True, 0, -1, float("inf"), float("nan"), "120", 10_000):
            self.refused("timeout", claude=claude, timeout=bad)
        self.assertEqual(self.records(), [])

    def test_instruction_bearing_ancestor_refused_without_spawn(self):
        claude = self.fake()
        with open(os.path.join(self.troot, "CLAUDE.md"), "w") as f:
            f.write(MARK)
        with self.assertRaises(teacher.TeacherError) as cm:
            teacher.compile_tool({"task": "synthetic"}, claude=claude)
        self.assertEqual(str(cm.exception), "base")
        self.assertEqual(os.listdir(self.troot), ["CLAUDE.md"])
        self.assertEqual(self.records(), [])


class HappyPath(Base):
    def test_tool_returned_isolated_invocation(self):
        claude = self.fake()
        packet = {"task": "synthetic", "trace": [{"tool": "read", "marker": MARK}]}
        with mock.patch.dict(
            os.environ,
            {
                "ANTHROPIC_API_KEY": MARK,
                "CLAUDE_CONFIG_DIR": MARK,
                "HOME": "/" + MARK,
                "ANTHROPIC_MODEL": MARK,
            },
        ):
            out = teacher.compile_tool(packet, claude=claude, timeout=30)
        self.assertEqual(out, TOOL)
        recs = self.records()
        self.assertEqual(len(recs), 2)
        auth, comp = recs
        self.assertEqual(auth["argv"], ["auth", "status", "--json"])
        self.assertEqual(auth["stdin"], "")
        argv = comp["argv"]
        self.assertEqual(argv, teacher._compile_argv(claude)[1:])
        for flag in (
            "-p",
            "--no-session-persistence",
            "--safe-mode",
            "--strict-mcp-config",
            "--disable-slash-commands",
        ):
            self.assertIn(flag, argv)
        self.assertEqual(argv[argv.index("--model") + 1], "opus")
        self.assertEqual(argv[argv.index("--tools") + 1], "")
        self.assertEqual(argv[argv.index("--setting-sources") + 1], "project")
        self.assertEqual(argv[argv.index("--permission-mode") + 1], "dontAsk")
        self.assertEqual(argv[argv.index("--max-turns") + 1], "1")
        for absent in (
            "--mcp-config",
            "--settings",
            "--add-dir",
            "--resume",
            "--continue",
            "--agent",
            "--agents",
            "--plugin-dir",
            "--allowedTools",
            "--dangerously-skip-permissions",
            "--fallback-model",
            "--session-id",
            "--append-system-prompt",
            "--debug-file",
            "--bare",
            "--json-schema",
        ):
            self.assertNotIn(absent, argv)
        # packet travels solely through stdin, byte-exact canonical JSON
        self.assertEqual(comp["stdin"].encode(), teacher._canonical(packet))
        home = pwd.getpwuid(os.getuid()).pw_dir
        for r in recs:
            self.assertNotIn(MARK, json.dumps(r["argv"]) + json.dumps(r["env"]))
            self.assertEqual(
                set(r["env"]) - {"PWD"},
                {
                    "HOME",
                    "PATH",
                    "LANG",
                    "TMPDIR",
                    "CLAUDE_CODE_DISABLE_AUTO_MEMORY",
                    "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC",
                    "DISABLE_TELEMETRY",
                    "DISABLE_ERROR_REPORTING",
                    "DISABLE_AUTOUPDATER",
                },
            )
            self.assertEqual(r["env"]["HOME"], home)
            self.assertEqual(r["env"]["PATH"], "/usr/bin:/bin")
            self.assertTrue(r["env"]["TMPDIR"].startswith(self.troot))
            self.assertTrue(r["cwd"].startswith(self.troot))
            self.assertEqual(r["ls"], [])
            self.assertLessEqual(len(r["fds"]), 4)  # 0,1,2 + listdir's own fd
        self.assertNotEqual(auth["cwd"], comp["cwd"])  # distinct dir per launch
        self.assertNotEqual(auth["env"]["TMPDIR"], comp["env"]["TMPDIR"])
        self.assertFalse(os.path.exists(comp["cwd"]))
        self.assertEqual(os.listdir(self.troot), [])

    def test_teacher_null_returns_none(self):
        claude = self.fake(stream(init(), assistant("null"), result(raw="null")))
        self.assertIsNone(teacher.compile_tool({"task": "synthetic"}, claude=claude))
        self.assertEqual(os.listdir(self.troot), [])

    def test_benign_retry_and_rate_limit_notices_tolerated_but_bounded(self):
        retry = {"type": "system", "subtype": "api_retry", "session_id": "s1"}
        ok = stream(init(), retry, assistant(), {"type": "rate_limit_event"}, result())
        self.assertEqual(teacher.compile_tool({"t": 1}, claude=self.fake(ok)), TOOL)
        many = stream(init(), *([retry] * (teacher.MAX_BENIGN + 1)), assistant(), result())
        self.refused("stream", claude=self.fake(many))


class AuthPreflight(Base):
    def check(self, code, auth, auth_exit=0):
        self.refused(code, claude=self.fake(auth=auth, auth_exit=auth_exit))
        recs = self.records()
        self.assertEqual(len(recs), 1)  # compiler never launched
        self.assertEqual(recs[0]["argv"], ["auth", "status", "--json"])
        os.remove(self.rec)

    def test_non_subscription_states_refused(self):
        for over in (
            {"loggedIn": False},
            {"authMethod": "api_key"},
            {"apiProvider": "bedrock"},
            {"subscriptionType": None},
            {"subscriptionType": "enterprise"},
            {"loggedIn": "true"},
        ):
            self.check("auth", {**AUTH_OK, **over})
        self.check("auth", '{"loggedIn": true, "loggedIn": true, "authMethod": "claude.ai"}')
        self.check("auth", "not json " + MARK)
        self.check("auth", "[]")
        self.check("exit", AUTH_OK, auth_exit=1)

    def test_executable_drift_after_preflight_refused(self):
        self.refused("drift", claude=self.fake(mode="mutate"))
        self.assertEqual(len(self.records()), 1)


class StreamContract(Base):
    def check(self, code, text, stream_exit=0):
        self.refused(code, claude=self.fake(text, stream_exit=stream_exit))

    def test_unexpected_tools_refused(self):
        use = assistant()
        use["message"]["content"] = [
            {"type": "tool_use", "id": "t", "name": "Bash", "input": {"cmd": MARK}}
        ]
        self.check("tools", stream(init(), use, result()))
        self.check("tools", stream(init(tools=["Bash"]), assistant(), result()))
        self.check("tools", stream(init(mcp_servers=[{"name": "x"}]), assistant(), result()))
        self.check("tools", stream(init(skills=["s"]), assistant(), result()))
        self.check("tools", stream(init(plugins=[{"name": "p"}]), assistant(), result()))

    def test_drift_refused(self):
        self.check("drift", stream(init(model="claude-sonnet-5-6"), assistant(), result()))
        other = assistant()
        other["message"]["model"] = "claude-haiku-5"
        self.check("drift", stream(init(), other, result()))
        self.check("drift", stream(init(permissionMode="bypassPermissions"), assistant(), result()))
        self.check("drift", stream(init(cwd="/elsewhere"), assistant(), result()))

    def test_api_billing_refused(self):
        self.check("auth", stream(init(apiKeySource="ANTHROPIC_API_KEY"), assistant(), result()))
        no_src = init()
        del no_src["apiKeySource"]
        self.check("auth", stream(no_src, assistant(), result()))

    def test_wrong_agent_refused(self):
        self.check("agent", stream(init(), assistant(session_id="s2"), result()))
        self.check("agent", stream(init(), assistant(parent_tool_use_id="toolu_x"), result()))
        self.check("agent", stream(init(), assistant(), result(session_id="s2")))
        self.check("agent", stream(init(agent="reviewer"), assistant(), result()))

    def test_unexpected_events_refused(self):
        user = {"type": "user", "session_id": "s1", "message": {"content": MARK}}
        self.check("event", stream(init(), assistant(), user, result()))
        self.check(
            "event",
            stream(init(), {"type": "stream_event", "session_id": "s1"}, assistant(), result()),
        )
        self.check(
            "event",
            stream(init(), {"type": "system", "subtype": "hook_started"}, assistant(), result()),
        )
        self.check(
            "stream",
            stream({"type": "system", "subtype": "hook_started"}, init(), assistant(), result()),
        )

    def test_malformed_and_duplicate_json_refused(self):
        self.check("stream", stream(init(), "{not json " + MARK, assistant(), result()))
        dup = line(assistant())[:-1] + ', "type": "assistant"}'
        self.check("stream", stream(init(), dup, result()))
        self.check("stream", stream(init(), "[]", assistant(), result()))
        self.check(
            "stream",
            stream(init(), '{"type": "rate_limit_event", "x": NaN}', assistant(), result()),
        )
        self.check("stream", stream(init(), "", assistant(), result()))
        self.check("stream", "\xff\n")
        self.check("stream", "")

    def test_ordering_refused(self):
        self.check("stream", stream(init(), assistant()))  # no result
        self.check("stream", stream(init(), assistant(), result(), {"type": "rate_limit_event"}))
        self.check("stream", stream(init(), assistant(), result(), result()))
        self.check("stream", stream(init(), result()))  # no assistant turn
        self.check("stream", stream(init(), init(), assistant(), result()))

    def test_error_results_refused(self):
        for over in (
            {"is_error": True},
            {"subtype": "error_max_turns"},
            {"num_turns": 2},
            {"permission_denials": [{"tool_name": "Bash"}]},
            {"api_error_status": 429},
            {"errors": [MARK]},
        ):
            self.check("error", stream(init(), assistant(), result(**over)))
        self.check("error", stream(init(), assistant(error="rate_limit"), result()))
        self.check("exit", OK_STREAM, stream_exit=1)

    def test_bad_result_payload_refused(self):
        for raw in (
            "[1, 2]",
            '"tool"',
            "42",
            "{" + MARK,
            '{"a": 1, "a": 2}',
            '{"a": NaN}',
            "```json\n{}\n```",
            '{"a": 1} {"b": 2}',
        ):
            self.check("result", stream(init(), assistant(raw), result(raw=raw)))
        self.check("result", stream(init(), assistant(), result(raw=None, result=None)))


class ProcessBounds(Base):
    def test_timeout_kills_process_group(self):
        t0 = time.monotonic()
        self.refused("timeout", claude=self.fake(mode="sleep"), timeout=1)
        self.assertLess(time.monotonic() - t0, 10)
        pid = self.records()[-1]["grandchild"]
        for _ in range(50):
            try:
                with open("/proc/%d/stat" % pid) as f:
                    if f.read().split(") ")[1][0] in "ZX":
                        break
            except FileNotFoundError:
                break
            time.sleep(0.1)
        else:
            self.fail("grandchild survived")

    def test_stdout_overflow_refused(self):
        self.refused("overflow", claude=self.fake(mode="flood"), timeout=30)


class Repair1(Base):
    """Regressions for the independent r0 review findings (all offline fixtures)."""

    def preflight_only(self, auth):
        self.refused("auth", claude=self.fake(auth=auth))
        recs = self.records()
        self.assertEqual(len(recs), 1)  # compiler never launched, packet never sent
        self.assertEqual(recs[0]["argv"], ["auth", "status", "--json"])
        os.remove(self.rec)

    def test_only_personal_pro_or_max_plans_accepted(self):
        for plan in ("team", "enterprise", "free", "", "Pro", "max "):
            self.preflight_only({**AUTH_OK, "subscriptionType": plan})
        for plan in ("pro", "max"):
            claude = self.fake(auth={**AUTH_OK, "subscriptionType": plan})
            self.assertEqual(teacher.compile_tool({"t": 1}, claude=claude), TOOL)
            self.assertEqual(len(self.records()), 2)
            os.remove(self.rec)

    def test_malformed_auth_values_refused_generically(self):
        for over in (
            {"subscriptionType": []},
            {"subscriptionType": {"pro": 1}},
            {"authMethod": ["claude.ai"]},
            {"apiProvider": {}},
            {"loggedIn": [True]},
        ):
            self.preflight_only({**AUTH_OK, **over})

    def test_assistant_text_must_match_result(self):
        tool = json.dumps(TOOL)
        for text, raw in (
            ("null", tool),  # assistant declined, result claims a tool
            (tool, "null"),
            (tool + " ", tool),
            (json.dumps({"other": MARK}), tool),
        ):
            s = stream(init(), assistant(text), result(raw=raw))
            self.refused("result", claude=self.fake(s))
        thinking = assistant()
        thinking["message"]["content"] = [{"type": "thinking", "thinking": MARK}]
        self.refused("result", claude=self.fake(stream(init(), thinking, result())))
        bad_text = assistant()
        bad_text["message"]["content"] = [{"type": "text", "text": 7}]
        self.refused("stream", claude=self.fake(stream(init(), bad_text, result())))

    def test_wrong_roles_refused(self):
        for role in ("user", "system", None, 1):
            ev = assistant()
            ev["message"]["role"] = role
            self.refused("agent", claude=self.fake(stream(init(), ev, result())))
        ev = assistant()
        del ev["message"]["role"]
        self.refused("agent", claude=self.fake(stream(init(), ev, result())))

    def test_malformed_parent_refused_on_every_event(self):
        for bad in ("toolu_x", 7, {}, []):
            for s in (
                stream(init(parent_tool_use_id=bad), assistant(), result()),
                stream(init(), assistant(parent_tool_use_id=bad), result()),
                stream(init(), assistant(), result(parent_tool_use_id=bad)),
            ):
                self.refused("agent", claude=self.fake(s))

    def test_lone_surrogates_refused_without_content(self):
        raw = json.dumps(MARK + "\ud800")  # JSON-escaped lone high surrogate
        self.refused("result", claude=self.fake(stream(init(), assistant(raw), result(raw=raw))))
        cwd = init(cwd=MARK + "\ud800")
        self.refused("drift", claude=self.fake(stream(cwd, assistant(), result())))
        self.refused("packet", packet={"x": MARK + "\ud800"}, claude=self.fake())
        self.assertEqual(len(self.records()), 4)  # surrogate packet refused before spawn

    def test_inner_json_values_must_round_trip_through_utf8(self):
        for raw in (
            r'{"program":[{"note":"\ud800"}]}',
            r'{"program":[{"\udc00":1}]}',
            r'{"program":[{"value":1e999}]}',
        ):
            with self.subTest(raw=raw):
                self.refused(
                    "result", claude=self.fake(stream(init(), assistant(raw), result(raw=raw)))
                )
        valid = r'{"program":[{"note":"\ud83d\ude80"}]}'
        stub = self.fake(stream(init(), assistant(valid), result(raw=valid)))
        self.assertEqual(teacher.compile_tool({"t": 1}, claude=stub), json.loads(valid))

    def test_unexpected_internal_errors_are_generic(self):
        claude = self.fake()
        with mock.patch.object(teacher.tempfile, "mkdtemp", side_effect=OSError(MARK)):
            self.refused("internal", claude=claude)
        with mock.patch.object(teacher, "_decode_stream", side_effect=KeyError(MARK)):
            self.refused("internal", claude=claude)

    def test_each_launch_gets_distinct_empty_dirs(self):
        out = teacher.compile_tool({"t": 1}, claude=self.fake(mode="litter"))
        self.assertEqual(out, TOOL)
        auth, comp = self.records()
        self.assertNotEqual(auth["cwd"], comp["cwd"])
        self.assertNotEqual(auth["env"]["TMPDIR"], comp["env"]["TMPDIR"])
        self.assertEqual(comp["ls"], [])  # preflight litter is not visible
        self.assertEqual(comp["tmpls"], [])
        self.assertEqual(os.listdir(self.troot), [])


if __name__ == "__main__":
    unittest.main()
