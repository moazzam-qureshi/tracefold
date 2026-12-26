"""Exercise the relay, not the standalone workflow research host."""

import json
import os
import sys
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

from test_relay_records import ALLOW, GET, LIST, NOMINATE, PLAN, RULES, TOOLS

from tracefold.relay.config import Project
from tracefold.relay.engine import Session, register, registry, scope_for
from tracefold.workflows._store import Store


class LibraryTests(unittest.TestCase):
    def project(self, name, tools=TOOLS, options=None):
        folder = self.home / name
        folder.mkdir()
        (folder / ".mcp.json").write_text(
            json.dumps({"mcpServers": {"db": {"command": sys.executable}}})
        )
        p = Project(folder)
        p.install(ALLOW, options or {}, tools)
        return p

    def setUp(self):
        self.home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.dict(os.environ, HOME=str(self.home)))
        self.p = self.project("origin")
        self.calls = []
        s = Session(
            self.p,
            lambda n, a: {"entries": [{"id": "a"}]} if n == LIST else {"id": "a", "state": "open"},
        )
        s.call(LIST, {})
        s.call(GET, {"id": "a"})
        register(self.p, s.call("finish", NOMINATE)["pending"], PLAN)

    def fresh(self, n, a):
        self.calls.append((n, a))
        return {"entries": [{"id": "b"}]} if n == LIST else {"id": "b", "state": "closed"}

    def test_persistent_beyond_old_limit(self):
        lib = registry(self.p)
        item = lib.get("selected_state")
        for i in range(25):
            lib.add(
                dict(
                    item,
                    tool=dict(
                        PLAN,
                        name=f"other_{i}",
                        description="Use only: temperature check. Returns: weather. Not for: billing.",
                    ),
                )
            )
        self.assertEqual(lib.table.count_rows(), 26)
        s = Session(Project(self.p.folder), self.fresh)
        self.assertNotIn("selected_state", s.mounted)
        self.assertEqual(
            s.call("search_tools", {"query": "selected"})["tools"][0]["name"], "selected_state"
        )
        self.assertEqual(
            s.call("call_saved", {"name": "selected_state", "arguments": {}}), {"state": "closed"}
        )
        self.assertEqual(self.calls, [(LIST, {}), (GET, {"id": "b"})])

    def test_transfer(self):
        from tracefold.relay.transfer import export_tool, import_tool

        pkg = export_tool(self.p, "selected_state")
        self.assertEqual(set(pkg), {"format", "tool", "bindings", "schemas", "checksum"})
        for secret in ["open", str(self.home), "generation", 'trace"', "answer", "argv"]:
            self.assertNotIn(secret, json.dumps(pkg))
        p = self.project("target", options={"records": RULES})
        self.assertEqual(Session(p, self.fresh).mounted, {})
        receipts = []
        import_tool(p, pkg, {}, self.fresh, receipts.append)
        self.assertEqual(receipts, [{"state": "closed"}])
        self.assertEqual(Session(p, self.fresh).call("selected_state", {}), {"state": "closed"})
        self.assertRaises(ValueError, import_tool, p, pkg, {}, self.fresh, receipts.append)
        self.assertEqual(len(self.calls), 4)

    def test_transfer_boundaries(self):
        from tracefold.relay.transfer import export_tool, import_tool

        pkg = export_tool(self.p, "selected_state")
        changed = deepcopy(TOOLS)
        changed[GET]["tool"]["inputSchema"]["properties"]["id"]["maxLength"] = 9
        p = self.project("target", changed)
        self.assertRaises(ValueError, import_tool, p, pkg, {}, self.fresh, self.fail)
        p = self.project("other")
        self.assertRaises(ValueError, import_tool, p, dict(pkg, tool={}), {}, self.fresh, self.fail)
        self.assertEqual(self.calls, [])

        def refuse(_):
            raise ValueError

        self.assertRaises(ValueError, import_tool, p, pkg, {}, self.fresh, refuse)
        self.assertFalse(Session(p, self.fresh).mounted)
        rules = deepcopy(RULES)
        rules[GET] = rules[GET][:1]
        p = self.project("locked", options={"records": rules})
        self.calls.clear()
        self.assertRaises(ValueError, import_tool, p, pkg, {}, self.fresh, self.fail)
        self.assertEqual(self.calls, [(LIST, {})])
        self.assertFalse(Session(p, self.fresh).mounted)

    def test_migration_and_tamper(self):
        p = self.project("old")
        old = Store(p.state / "tools", scope_for(p), [])
        old.add(registry(self.p).get("selected_state"))
        before = old.file.read_bytes()
        s = Session(p, self.fresh)
        self.assertEqual(s.call("selected_state", {}), {"state": "closed"})
        self.assertEqual(old.file.read_bytes(), before)
        lib = registry(p)
        self.assertEqual(lib.table.count_rows(), 1)
        lib.table.update(values={"record": "{}"})
        self.assertRaises(ValueError, s.call, "selected_state", {})
        self.assertEqual(len(self.calls), 2)

    def test_strict_scope_and_model_integrity(self):
        from tracefold.relay.models import location, managed
        from tracefold.relay.transfer import export_tool, inspect_tool
        from tracefold.workflows._store import digest

        pkg = export_tool(self.p, "selected_state")
        p = self.project("receiver")
        for extra in (
            {"pin": {}},
            {"format": "other"},
            {"tool": dict(PLAN, program=[["pure", "x", "a", "capture"]])},
            {"tool": dict(PLAN, name="finish")},
        ):
            body = {**pkg, **extra}
            body.pop("checksum")
            self.assertRaises(ValueError, inspect_tool, p, dict(body, checksum=digest(body)), {})
        lib = registry(self.p)
        self.assertRaises(ValueError, lib.search, "item", "vector")
        self.assertRaises(ValueError, lib.get, "x' OR true")
        location().mkdir(mode=0o700)
        (location() / "onnx").mkdir()
        (location() / "onnx/model.onnx").write_bytes(b"wrong")
        self.assertRaises(ValueError, managed)
        self.assertEqual(len(lib.search("selected", "fts")), 1)

    @unittest.skipUnless(os.environ.get("TRACEFOLD_TEST_BGE"), "requires trusted local encoder")
    def test_receiver_can_backfill_then_search_without_keyword_overlap(self):
        from tracefold.relay.transfer import export_tool, import_tool

        p = self.project("other", options={"bge": os.environ["TRACEFOLD_TEST_BGE"]})
        pkg = export_tool(self.p, "selected_state")
        import_tool(
            p, pkg, {}, self.fresh, lambda answer: self.assertEqual(answer, {"state": "closed"})
        )
        lib = registry(p)
        item = lib.get("selected_state")
        for i, desc in enumerate(
            [
                "get temperature and humidity",
                "list library book authors",
                "calculate payroll taxes",
                "retrieve flight itineraries",
            ]
        ):
            lib.add(
                dict(
                    item,
                    tool=dict(
                        PLAN,
                        name=f"other_{i}",
                        description=f"Use only: {desc}. Returns: details. Not for: billing.",
                    ),
                )
            )
        query = "Status of chosen entry?"
        self.assertEqual(lib.search(query, "fts"), [])
        for mode in ("vector", "hybrid", "auto"):
            self.assertEqual(lib.search(query, mode)[0], item)
        self.assertEqual(lib.search("selected", "fts"), [item])
        self.assertEqual(lib.table.count_rows("embedded = true"), 5)
        self.assertEqual(registry(p).get("selected_state"), item)
