"""Offline CLI contract checks. The disposable codex executable never makes a request."""

import io
import itertools
import json
import os
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path
from unittest.mock import patch

FAKE = """
import json, os, sys
from pathlib import Path

root = Path(__file__).parent
args = sys.argv[1:]
with (root / "calls").open("a") as f:
    print(json.dumps(dict(args=args, cwd=os.getcwd(), files=os.listdir(), env=dict(os.environ),
                          prompt=sys.stdin.read())), file=f)
if args == ["login", "status"]:
    print((root / "login").read_text(), file=sys.stderr)
else:
    print((root / "events").read_text())
    if (root / "fail").exists():
        sys.exit(1)
"""


def message(answer):
    return dict(
        type="item.completed", item=dict(type="agent_message", phase="final_answer", text=answer)
    )


def turn(*items):
    return [
        dict(type="thread.started"),
        dict(type="turn.started"),
        *items,
        dict(type="turn.completed", usage={"input_tokens": 9, "output_tokens": 3}),
    ]


def call(name, arguments, value):
    item = dict(
        id="id_" + name, type="mcp_tool_call", server="tracefold", tool=name, arguments=arguments
    )
    result = {"content": [{"type": "text", "text": json.dumps(value)}]}
    return [
        dict(type="item.started", item=dict(item, status="in_progress")),
        dict(type="item.completed", item=dict(item, status="completed", result=result, error=None)),
    ]


class Terminal(io.StringIO):
    def isatty(self):
        return True


class Codex(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.home = Path(tmp.name).resolve()
        cli = self.home / "codex"
        cli.write_text(f"#!{sys.executable} -IB\n" + FAKE)
        cli.chmod(0o700)
        self.enterContext(
            patch.dict(
                os.environ,
                HOME=str(self.home),
                PATH=f"{self.home}:/usr/bin:/bin",
                OPENAI_API_KEY="ignored",
                CODEX_API_KEY="ignored",
                CODEX_HOME="ignored",
                TYPESAFE_API_KEY="ignored",
                OPENAI_BASE_URL="ignored",
                LANCEDB_DISABLE_TELEMETRY="true",
                HF_HUB_OFFLINE="1",
            )
        )
        (self.home / "login").write_text("Logged in using ChatGPT")

    def emit(self, events):
        (self.home / "events").write_text("\n".join(map(json.dumps, events)))

    def calls(self):
        return [json.loads(line) for line in (self.home / "calls").read_text().splitlines()]

    def test_isolated_compiler(self):
        from tracefold.relay.codex import propose

        packet = {"instructions": "Return a tool", "goal": "Find the latest public release"}
        candidate = {
            "name": "current_release",
            "description": "fixture",
            "parameters": {},
            "program": [],
        }
        self.emit(turn(message(json.dumps(candidate))))
        self.assertEqual(propose(packet), candidate)
        login, run = self.calls()
        self.assertEqual(login["args"], ["login", "status"])
        self.assertEqual(login["prompt"], "")
        self.assertEqual(run["files"], [".git"])
        self.assertFalse(Path(run["cwd"]).exists())
        for call in (login, run):
            self.assertNotIn("ignored", json.dumps(call["env"]))
            self.assertNotIn(packet["goal"], str(call["args"]))
        self.assertEqual(json.loads(run["prompt"].splitlines()[-1]), packet)
        args = run["args"]
        self.assertEqual(args[-1], "-")
        self.assertNotIn("mcp_servers", str(args))
        self.assertNotIn("--trust", args)
        for flag in (
            "exec",
            "--ephemeral",
            "--ignore-user-config",
            "--no-subagents",
            "--no-read-memories",
            "--json",
            "project_doc_max_bytes=0",
            'forced_login_method="chatgpt"',
        ):
            self.assertIn(flag, args)
        pairs = list(itertools.pairwise(args))
        self.assertIn(("-a", "never"), pairs)
        self.assertIn(("-s", "read-only"), pairs)
        self.assertIn(("--effort", "low"), pairs)
        self.assertIn(("--web-search", "disabled"), pairs)
        for feature in (
            "hooks",
            "shell_tool",
            "shell_snapshot",
            "browser_use",
            "computer_use",
            "apps",
            "plugins",
        ):
            self.assertIn(("--disable", feature), pairs)

    def test_auth_failure_does_not_export(self):
        from tracefold.relay.codex import propose

        for status in ("Logged in using API key", "Logged in using access token", "Not logged in"):
            (self.home / "login").write_text(status)
            with self.assertRaises(ValueError):
                propose({"goal": "do not send"})
        self.assertEqual([x["prompt"] for x in self.calls()], ["", "", ""])

    def test_reject_unsafe_cli(self):
        from tracefold.relay.codex import propose

        (self.home / "codex").chmod(0o777)
        with self.assertRaises(ValueError):
            propose({"goal": "do not send"})
        self.assertFalse((self.home / "calls").exists())

    def test_compiler_requires_one_final_program_or_null(self):
        from tracefold.relay.codex import propose
        from tracefold.relay.teacher import TeacherError

        reply = message("null")
        self.emit(turn(reply))
        self.assertIsNone(propose({}))
        bad = [
            turn(reply, reply),
            turn(reply)[:-1],
            [*turn(reply), {"type": "error"}],
            turn(dict(type="item.completed", item={"type": "command_execution"}), reply),
            turn(dict(reply, item=dict(reply["item"], phase="commentary"))),
            *[
                turn(message(x))
                for x in ('{"name":"a","name":"b"}', "[]", "{}", "NaN", "```json\nnull\n```")
            ],
        ]
        for stream in bad:
            with self.subTest(stream=stream), self.assertRaises(ValueError):
                self.emit(stream)
                propose({})
        self.emit(turn(reply))
        (self.home / "fail").touch()
        with self.assertRaises(TeacherError):
            propose({})

    def project(self):
        from tracefold.relay.catalog import catalog
        from tracefold.relay.config import Project

        folder = self.home / "public books"
        folder.mkdir()
        (folder / ".mcp.json").write_text(
            json.dumps({"mcpServers": {"books": {"command": sys.executable}}})
        )
        p = Project(folder)
        schema = dict(
            type="object",
            properties={"code": {"type": "string"}},
            required=["code"],
            additionalProperties=False,
        )
        reads = [
            dict(name=n, inputSchema=schema, annotations={"readOnlyHint": True})
            for n in ("lookup", "title")
        ]
        allow = ["books.lookup", "books.title"]
        p.install(allow, {}, catalog({"books": reads}, allow))
        return p

    def tty(self, consent="yes"):
        self.enterContext(patch("sys.stdin", Terminal(f"Which book is A?\n{consent}\n")))
        return self.enterContext(patch("sys.stdout", Terminal()))

    def test_requires_tty_and_consent_before_setup(self):
        from tracefold.relay.codex import launch

        p = self.project()
        with patch("tracefold.relay.relevance.configure") as configure:
            with patch("sys.stdin", io.StringIO("Query\nyes\n")), self.assertRaises(ValueError):
                launch(p)
            output = self.tty("no")
            with self.assertRaises(ValueError):
                launch(p, use_jev=True)
            configure.assert_not_called()
        for word in ("OpenAI", "books__lookup", "results", "Jev"):
            self.assertIn(word, output.getvalue())
        self.assertFalse((p.state / "tools").exists())
        self.assertFalse((self.home / "calls").exists())

    def relay(self):
        run = self.calls()[-1]
        self.assertNotIn("Which book", str(run["args"]))
        self.assertIn("Which book is A?", run["prompt"])
        self.assertIn("tracefold-judgment", run["prompt"])
        self.assertIn("call_saved", run["prompt"])
        options = [run["args"][i + 1] for i, a in enumerate(run["args"]) if a == "-c"]
        servers = tomllib.loads("\n".join(options))["mcp_servers"]
        self.assertEqual(list(servers), ["tracefold"])
        cfg = servers["tracefold"]
        self.assertEqual(
            cfg["tools"], {n: {"approval_mode": "approve"} for n in cfg["enabled_tools"]}
        )
        return cfg

    def test_replacement_grant_refused_before_any_server_starts(self):
        from tracefold.relay.__main__ import arguments, dispatch
        from tracefold.relay.codex import launch
        from tracefold.relay.config import Project
        from tracefold.relay.relevance import selection

        p = self.project()
        self.emit(turn(message("Which catalog?")))
        configs = []
        for filtered in (False, True):
            self.tty()
            menu = ["--menu", selection(p, ["books__lookup"])]
            with patch("tracefold.relay.relevance.configure", return_value=menu):
                launch(p, use_jev=filtered)
            argv = self.relay()["args"]
            configs.append(["tracefold", *argv[argv.index("serve") :]])

        # Revoke and re-grant the same names in a different process.
        p.path.unlink()
        replacement = Project(p.folder)
        replacement.install(p.grant["allow"], {}, p.grant["tools"])
        self.assertNotEqual(p.grant["generation"], replacement.grant["generation"])
        for argv in configs:
            with (
                self.subTest(filtered="--menu" in argv),
                patch.object(sys, "argv", argv),
                patch.object(Path, "cwd", return_value=p.folder),
                patch(
                    "tracefold.relay.bridge.connect", side_effect=AssertionError("server started")
                ) as connect,
            ):
                with self.assertRaises(ValueError):
                    dispatch(arguments())
                connect.assert_not_called()

    def test_native_session_includes_newly_registered_tool(self):
        from tracefold.relay.codex import launch, propose
        from tracefold.relay.engine import Session, register, review

        p = self.project()
        args = {"code": "A"}
        s = Session(
            p, lambda name, _: {"isbn": "B"} if name == "books__lookup" else {"title": "Iliad"}
        )
        isbn = s.call("books__lookup", args)["isbn"]
        answer = s.call("books__title", {"code": isbn})
        key = s.call(
            "finish",
            dict(decision="nominate", task="Find book title by code", inputs=args, answer=answer),
        )["pending"]
        candidate = dict(
            name="book_title",
            description="Use only: resolve a catalog code. Returns: one title. Not for: ISBN alone.",
            parameters=p.grant["tools"]["books__title"]["tool"]["inputSchema"],
            program=[
                ["read", "m", "books__lookup", {"code": "args.code"}],
                ["read", "r", "books__title", {"code": "m.isbn"}],
                ["return", {"title": "r.title"}],
            ],
        )
        self.emit(turn(message(json.dumps(candidate))))
        register(p, key, propose(review(p, key)))
        self.emit(
            turn(
                *call("book_title", args, answer),
                *call("finish", {"decision": "skip"}, {"closed": True}),
                message("Iliad"),
            )
        )
        output = self.tty()
        with patch("tracefold.relay.relevance.configure") as configure:
            launch(p)
            configure.assert_not_called()
        self.assertIn("Iliad", output.getvalue())
        self.assertIn("book_title", output.getvalue())
        cfg = self.relay()
        self.assertEqual(cfg["cwd"], str(p.folder))
        from tracefold.workflows._store import digest

        self.assertEqual(
            cfg["args"][-5:],
            ["serve", "--project", str(p.folder), "--grant-scope", digest(p.grant)],
        )
        self.assertNotIn("ignored", str(cfg))
        self.assertEqual(
            set(cfg["enabled_tools"]),
            {"books__lookup", "books__title", "book_title", "finish", "search_tools", "call_saved"},
        )

    def test_explicit_jev_uses_selected_names_not_recents(self):
        from tracefold.relay.codex import launch
        from tracefold.relay.relevance import selection

        p = self.project()
        p.install(p.grant["allow"], {"numeric": {"books__title": ["quantity"]}}, p.grant["tools"])
        menu = ["--menu", selection(p, ["older_book_tool"])]
        self.emit(
            turn(
                *call("search_tools", {"query": "catalog"}, {"tools": []}),
                *call("finish", {"decision": "skip"}, {"closed": True}),
                message("Which catalog?"),
            )
        )
        self.tty()
        with patch("tracefold.relay.relevance.configure", return_value=menu) as configure:
            launch(p, use_jev=True)
            configure.assert_called_once_with(p, "Which book is A?")
        cfg = self.relay()
        self.assertEqual(cfg["args"][-2:], menu)
        self.assertEqual(
            set(cfg["enabled_tools"]),
            {"older_book_tool", "finish", "search_tools", "call_saved", "pure_js"},
        )
        self.assertIn("hidden", self.calls()[-1]["prompt"])

    def test_jev_no_selection_uses_standard_menu(self):
        from tracefold.relay.codex import launch

        p = self.project()
        self.emit(
            turn(*call("finish", {"decision": "skip"}, {"closed": True}), message("Which catalog?"))
        )
        self.tty()
        with patch("tracefold.relay.relevance.configure", return_value=[]) as configure:
            launch(p, use_jev=True)
            configure.assert_called_once()
        cfg = self.relay()
        self.assertNotIn("--menu", cfg["args"])
        self.assertEqual(
            set(cfg["enabled_tools"]),
            {"books__lookup", "books__title", "finish", "search_tools", "call_saved"},
        )

    def test_native_transcript_refuses_failed_or_unscoped_calls(self):
        from tracefold.relay.codex import launch

        p = self.project()
        start, done = call("books__lookup", {"code": "A"}, {"isbn": "B"})
        for updates in (
            {"status": "failed"},
            {"result": {"isError": True}},
            {"result": {}},
            {"server": "another"},
            {"tool": "remove"},
            {"arguments": {}},
            {"type": "command_execution"},
        ):
            with self.subTest(updates=updates):
                self.emit(
                    turn(start, dict(done, item={**done["item"], **updates}), message("bad reply"))
                )
                output = self.tty()
                with self.assertRaises(ValueError):
                    launch(p)
                self.assertNotIn("bad reply", output.getvalue())

    def test_native_only_displays_tool_names_and_safe_final_text(self):
        from tracefold.relay.codex import launch

        p = self.project()
        reasoning = dict(type="item.completed", item={"type": "reasoning", "text": "not output"})
        note = message("not output")
        note["item"]["phase"] = "commentary"
        self.emit(
            turn(
                note,
                reasoning,
                *call("books__lookup", {"code": "A"}, {"isbn": "not output"}),
                *call("finish", {"decision": "skip"}, {"closed": True}),
                message("Done.\x1b[2J"),
            )
        )
        output = self.tty()
        launch(p)
        self.assertIn("Done.", output.getvalue())
        self.assertNotIn("not output", output.getvalue())
        self.assertNotIn("\x1b", output.getvalue())
