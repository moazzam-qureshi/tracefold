"""Private local servers, no account, inference or external service required."""

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


class Relay(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name).resolve()
        self.folder = self.base / "workspace"
        self.folder.mkdir()
        env = patch.dict(os.environ, {"HOME": str(self.base)})
        env.start()
        self.addCleanup(env.stop)
        self.config = self.folder / ".mcp.json"
        self.cmd = {"command": sys.executable, "args": ["-I", "-B", str(self.base / "books.py")]}
        self.cfg = {
            "mcpServers": {"books": self.cmd, "untouched": {"type": "http", "url": "unused"}}
        }
        self.config.write_text(json.dumps(self.cfg))
        (self.base / "books.py").write_text("# independent server")

    def test_owner_binding(self):
        from tracefold.relay.config import Project

        original = self.config.read_bytes()
        p = Project(self.folder)
        p.install(["books.lookup"], {})
        self.assertEqual(self.config.read_bytes(), original)
        self.assertEqual(p.argv("books"), [self.cmd["command"], *self.cmd["args"]])
        self.assertTrue((self.folder / ".claude/skills/tracefold-judgment/SKILL.md").is_file())
        self.assertNotIn(self.folder, p.state.parents)
        self.assertEqual(p.state.stat().st_mode & 0o777, 0o700)
        other = Project(self.folder)
        other.check()
        self.assertEqual(other.grant, p.grant)
        (self.base / "books.py").write_text("# altered")
        with self.assertRaises(ValueError):
            other.check()

    def test_generic_tool_filter(self):
        from tracefold.relay.catalog import catalog, result

        info = {
            "name": "find-item",
            "description": "Search",
            "inputSchema": {"type": "object", "properties": {"q": {"type": "string"}}},
            "annotations": {"readOnlyHint": True},
        }
        out = catalog(
            {
                "a": [info, dict(info, name="edit", annotations={"readOnlyHint": False})],
                "b": [info],
            },
            ["a.find-item", "b.find-item"],
        )
        self.assertEqual(list(out), ["a__find_item", "b__find_item"])
        self.assertEqual(
            result(info, {"content": [{"type": "text", "text": "hello"}]}), {"text": "hello"}
        )
        self.assertEqual(
            result(info, {"content": [{"type": "text", "text": '{"id":22}'}]}), {"id": 22}
        )
        with self.assertRaises(ValueError):
            catalog(
                {"a": [dict(info, annotations={"readOnlyHint": True, "destructiveHint": True})]},
                ["a.find-item"],
            )
        with self.assertRaises(ValueError):
            catalog({"a": [info, dict(info, name="find_item")]}, ["a.find-item", "a.find_item"])
        with self.assertRaises(ValueError):
            result(info, {"isError": True, "content": []})

    @unittest.skipUnless(
        os.environ.get("TRACEFOLD_TEST_BGE"), "requires hybrid extra and trusted local model"
    )
    def test_hybrid(self):
        self.scoped_replay({"bge": os.environ["TRACEFOLD_TEST_BGE"]})

    def test_scoped_replay(self):
        self.scoped_replay({})

    def scoped_replay(self, options):
        from tracefold.relay.catalog import catalog
        from tracefold.relay.config import Project
        from tracefold.relay.engine import Session, register, review

        p = Project(self.folder)
        q = {
            "type": "object",
            "properties": {"code": {"type": "string"}},
            "required": ["code"],
            "additionalProperties": False,
        }
        info = {"name": "lookup", "inputSchema": q, "annotations": {"readOnlyHint": True}}
        allow = ["books.lookup", "books.title"]
        tools = catalog({"books": [info, dict(info, name="title")]}, allow)
        p.install(allow, options, tools)
        original = [
            ("books__lookup", {"code": "old"}, {"isbn": "AAA"}),
            ("books__title", {"code": "AAA"}, {"name": "Iliad"}),
        ]
        reads = []

        def reader(name, args):
            reads.append((name, args))
            return next(x[2] for x in original if x[:2] == (name, args))

        s = Session(p, reader)
        for name, args, value in original:
            self.assertEqual(s.call(name, args), value)
        item = s.call(
            "finish",
            dict(
                decision="nominate",
                task="Resolve book title from its catalog code.",
                inputs={"code": "old"},
                answer={"name": "Iliad"},
            ),
        )
        packet = review(p, item["pending"])
        self.assertEqual(packet["trace"][1]["args"], {"code": "AAA"})
        candidate = dict(
            name="book_title",
            description="Use only: resolve a catalog code. Returns: one title name. Not for: ISBN alone.",
            parameters=q,
            program=[
                ["read", "m", "books__lookup", {"code": "args.code"}],
                ["read", "r", "books__title", {"code": "m.isbn"}],
                ["return", {"name": "r.name"}],
            ],
        )
        with self.assertRaises(ValueError):
            register(
                p,
                item["pending"],
                dict(
                    candidate, program=[*candidate["program"][:-1], ["return", {"name": "m.isbn"}]]
                ),
            )
        register(p, item["pending"], candidate)
        self.assertEqual(len(reads), 2)
        fresh = Session(Project(self.folder), reader)
        self.assertIn("book_title", [t["name"] for t in fresh.menu()])
        if "bge" in options:
            self.assertTrue(list((p.state / "tools").glob("search_*")))
            result = fresh.call("search_tools", {"query": "which novel is this?"})
            self.assertEqual([x["name"] for x in result["tools"]], ["book_title"])
            self.assertEqual(
                fresh.call("call_saved", {"name": "book_title", "arguments": {"code": "old"}}),
                {"name": "Iliad"},
            )
        else:
            self.assertFalse(fresh.call("search_tools", {"query": "which novel is this?"})["tools"])
        self.assertEqual(fresh.call("book_title", {"code": "old"}), {"name": "Iliad"})
        original[:] = [
            ("books__lookup", {"code": "new"}, {"isbn": "BBB"}),
            ("books__title", {"code": "BBB"}, {"name": "Odyssey"}),
        ]
        later = Session(Project(self.folder), reader)
        self.assertEqual(later.call("book_title", {"code": "new"}), {"name": "Odyssey"})
        self.assertEqual(reads[-1], ("books__title", {"code": "BBB"}))
        self.assertEqual(later.call("finish", {"decision": "skip"}), {"closed": True})
        with self.assertRaises(ValueError):
            later.call("book_title", {"code": "new", "admin": True})

    def test_choice_consent(self):
        from tracefold.relay.config import Project
        from tracefold.relay.decision import pending
        from tracefold.relay.engine import Session, choice_dir, register, review
        from tracefold.typed_choice import Abstain

        p = Project(self.folder)
        opts = {
            "choice": {
                "source": "books__ask",
                "field": "request",
                "sink": "books__shelf",
                "argument": "category",
                "labels": ["art", "travel", "defer"],
                "revision": "jev-1.14.0",
            }
        }
        p.install(
            ["books.ask", "books.shelf"],
            opts,
            {"books__ask": {"tool": {}}, "books__shelf": {"tool": {}}},
        )
        calls = []

        def read(n, a):
            calls.append(n)
            if n == "books__ask":
                return {"request": "Looking for painting books."}
            return {"title": "Composition"}

        s = Session(p, read)
        s.call("books__ask", {})
        value = s.call("books__shelf", {"category": "art"})
        key = s.call(
            "finish",
            dict(
                decision="nominate",
                task="Resolve the current reader request to a shelf title.",
                inputs={},
                answer=value,
            ),
        )["pending"]
        self.assertIn("choice", review(p, key))
        spec = dict(
            name="shelf_title",
            description="Use only: resolve current request. Returns: title. Not for: histories.",
            parameters={
                "type": "object",
                "properties": {},
                "required": [],
                "additionalProperties": False,
            },
            program=[
                ["read", "a", "books__ask", {}],
                [
                    "decide",
                    "cat",
                    "a.request",
                    "Choose section",
                    {"art": "Painting", "travel": "Countries", "defer": "unclear"},
                ],
                ["read", "b", "books__shelf", {"category": "cat"}],
                ["return", {"title": "b.title"}],
            ],
        )
        register(p, key, spec)
        with self.assertRaises(Abstain):
            Session(p, read).call("shelf_title", {})
        self.assertEqual(pending(choice_dir(p))["text"], "Looking for painting books.")
        self.assertEqual(calls, ["books__ask", "books__shelf", "books__ask"])
        # Test-only classifier output. Do not retry reads after a validated defer.
        synthetic = {
            "type": "choice",
            "confidence": 0.97,
            "choice": "defer",
            "probabilities": {"defer": 0.97, "art": 0.02, "travel": 0.01},
        }
        fresh = Session(p, read)
        with patch("tracefold.workflows._choice.JevCapability.infer", return_value=synthetic):
            self.assertTrue(fresh.call("shelf_title", {})["clarification_required"])
        for name, args in [
            ("books__ask", {}),
            ("shelf_title", {}),
            ("finish", {"decision": "skip"}),
        ]:
            with self.assertRaises(ValueError):
                fresh.call(name, args)
        self.assertEqual(calls, ["books__ask", "books__shelf", "books__ask", "books__ask"])

    @unittest.skipUnless(
        os.environ.get("RELAY_DOCKER_TEST") == "1",
        "requires local pinned Node image, Docker and AppArmor",
    )
    def test_numeric_capture(self):
        from tracefold.relay.config import Project
        from tracefold.relay.engine import Session, register, review

        p = Project(self.folder)
        opts = {"numeric": {"books__copies": ["quantity", "size"]}}
        p.install(
            ["books.copies", "books.cost"],
            opts,
            {
                "books__copies": {"tool": {"name": "copies", "inputSchema": {}}},
                "books__cost": {"tool": {"name": "cost", "inputSchema": {}}},
            },
        )
        count = 9

        def reader(name, args):
            if name == "books__copies":
                return {"quantity": count, "size": 4}
            return {"bill": int(args["boxes"]) * 70}

        s = Session(p, reader)
        self.assertIn("pure_js", [x["name"] for x in s.menu()])
        source = "x => Math.ceil(x.quantity/x.size)"
        s.call("books__copies", {})
        boxes = s.call("pure_js", dict(input_read="books__copies", source=source))
        self.assertEqual(boxes, "3")
        ans = s.call("books__cost", {"boxes": boxes})
        key = s.call(
            "finish",
            dict(
                decision="nominate",
                inputs={},
                task="Calculate the packing bill for all current copies rounded up to full boxes.",
                answer=ans,
            ),
        )["pending"]
        self.assertEqual(review(p, key)["trace"][1]["args"]["source"], source)
        spec = dict(
            name="boxing",
            description="Use only: full copy packing cost. Returns: total bill. Not for: counts alone.",
            parameters={
                "type": "object",
                "properties": {},
                "required": [],
                "additionalProperties": False,
            },
            program=[
                ["read", "a", "books__copies", {}],
                ["pure", "packs", "a", "capture"],
                ["read", "b", "books__cost", {"boxes": "packs"}],
                ["return", {"bill": "b.bill"}],
            ],
        )
        register(p, key, spec)
        count = 13
        self.assertEqual(Session(p, reader).call("boxing", {}), {"bill": 280})

    def test_owner_launch(self):
        from argparse import Namespace
        from contextlib import chdir

        from tracefold.relay.__main__ import dispatch
        from tracefold.relay.config import Project

        p = Project(self.folder)
        p.install(["books.lookup"], {})
        args = Namespace(cmd="launch")
        with (
            chdir(self.folder),
            patch("shutil.which", return_value="/trusted/claude"),
            patch("os.execv") as start,
        ):
            path = p.state / "client.json"
            original = path.read_bytes()
            path.write_text("{}")
            with self.assertRaises(ValueError):
                dispatch(args)
            start.assert_not_called()
            p.install(["books.lookup"], {})
            self.assertEqual(path.read_bytes(), original)
            dispatch(args)
            start.assert_called_once()
            argv = start.call_args.args[1]
            self.assertIn("--strict-mcp-config", argv)
            self.assertEqual(argv[argv.index("--tools") + 1], "Skill")
            self.assertEqual(argv[argv.index("--mcp-config") + 1], str(path))

    def test_options(self):
        from tracefold.relay.config import Project

        p = Project(self.folder)
        for opts in [
            {"bge": "./private"},
            {"numeric": {"books__lookup": ["bad key"]}},
            {"numeric": {"books__other": ["count"]}},
            {"choice": {"source": "books__lookup"}},
        ]:
            with self.subTest(opts=opts), self.assertRaises(ValueError):
                p.install(["books.lookup"], opts, {"books__lookup": {}})
            self.assertFalse(p.path.exists())

    def test_typed_metadata(self):
        from unittest.mock import Mock

        from tracefold.relay.catalog import Sources, catalog
        from tracefold.relay.config import Project

        p = Project(self.folder)
        allow = ["books.lookup"]
        t = {
            "name": "lookup",
            "inputSchema": {"type": "object"},
            "annotations": {"readOnlyHint": True},
            "_meta": {"v": 1},
        }
        p.install(allow, {}, catalog({"books": [t]}, allow))
        server = Mock()
        server.list_tools.return_value = [t]
        reader = Sources(p, {"books": server})
        t["_meta"]["v"] = True
        with self.assertRaises(ValueError):
            reader.check()
        server.call.assert_not_called()

    def test_owner_token_roundtrip(self):
        from argparse import Namespace
        from contextlib import chdir, redirect_stdout
        from io import StringIO
        from unittest.mock import Mock

        from tracefold.relay import __main__ as cli
        from tracefold.relay.config import Project

        def dispatch(**kwargs):
            with chdir(self.folder), redirect_stdout(StringIO()) as out:
                cli.dispatch(Namespace(**kwargs))
                return json.loads(out.getvalue())

        self.config.write_text(json.dumps({"mcpServers": {"lab.books": self.cmd, "lab": self.cmd}}))
        with patch.object(cli, "connect") as connect:
            with self.assertRaises(ValueError):
                dispatch(cmd="inspect", servers=["lab.books"])
            connect.assert_not_called()
            with self.assertRaises(ValueError):
                dispatch(cmd="init", allow=["lab.books.lookup"], options=None, unmarked=[])
            connect.assert_not_called()
            self.config.write_text(json.dumps({"mcpServers": {"lab": self.cmd}}))
            server = Mock()
            server.list_tools.return_value = [
                {
                    "name": "books.lookup",
                    "inputSchema": {"type": "object"},
                    "annotations": {"readOnlyHint": True},
                }
            ]
            connect.return_value.__enter__.return_value = {"lab": server}
            inspected = dispatch(cmd="inspect", servers=["lab"])
            grant = dispatch(cmd="init", allow=[inspected[0]["tool"]], options=None, unmarked=[])
            item = Project(self.folder).grant["tools"][grant["granted"][0]]
            self.assertEqual((item["server"], item["tool"]["name"]), ("lab", "books.lookup"))
