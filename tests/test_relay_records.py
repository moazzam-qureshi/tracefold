"""Per-record guards at the generic relay, not inside a particular server."""

import json
import os
import sys
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from unittest.mock import patch

from tracefold.relay.catalog import catalog
from tracefold.relay.config import Project
from tracefold.relay.engine import Session, register, review

LIST, GET = "db__selected", "db__details"
ARGS = {"type": "object", "properties": {}, "required": [], "additionalProperties": False}
BY_ID = dict(ARGS, properties={"id": {"type": "string"}}, required=["id"])
READ = {"readOnlyHint": True}
ALLOW = ["db.selected", "db.details"]
TOOLS = catalog(
    {
        "db": [
            dict(name="selected", inputSchema=ARGS, annotations=READ),
            dict(name="details", inputSchema=BY_ID, annotations=READ),
        ]
    },
    ALLOW,
)
RULES = {
    LIST: [{"args": {}, "result": {"entries": ["each", {"id": ["one", "a", "b"]}]}}],
    GET: [
        {"args": {"id": k}, "result": {"id": k, "state": ["one", "open", "closed"]}}
        for k in ("a", "b")
    ],
}
PLAN = dict(
    name="selected_state",
    description="Use only: read the first selected item. Returns: state. Not for: listing items.",
    parameters=ARGS,
    program=[
        ["read", "first", LIST, {}],
        ["read", "item", GET, {"id": "first.entries.0.id"}],
        ["return", {"state": "item.state"}],
    ],
)
NOMINATE = dict(
    decision="nominate", task="State of first selected item", inputs={}, answer={"state": "open"}
)


class Records(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        folder = Path(temp.name).resolve() / "project"
        folder.mkdir()
        self.enterContext(patch.dict(os.environ, HOME=str(folder.parent)))
        (folder / ".mcp.json").write_text(
            json.dumps({"mcpServers": {"db": {"command": sys.executable}}})
        )
        self.p = Project(folder)
        self.calls = []
        self.parent = {"entries": [{"id": "a"}]}
        self.row = {"id": "a", "state": "open"}

    def reader(self, name, args):
        self.calls.append((name, args))
        return self.parent if name == LIST else self.row

    def start(self):
        self.p.install(ALLOW, {"records": deepcopy(RULES)}, TOOLS)
        return Session(self.p, self.reader)

    def learn(self):
        s = self.start()
        s.call(LIST, {})
        s.call(GET, {"id": "a"})
        key = s.call("finish", NOMINATE)["pending"]
        self.assertNotIn("records", review(self.p, key))
        register(self.p, key, PLAN)
        self.calls.clear()
        return Session(Project(self.p.folder), self.reader)

    def test_denied_before_dispatch(self):
        s = self.start()
        for args in ({"id": "foreign"}, {"id": "a", "expand": True}, {}, {"id": True}):
            with self.assertRaises(ValueError):
                s.call(GET, args)
        self.assertEqual(self.calls, [])
        self.assertEqual(s.events, [])
        self.assertFalse(s.clean)
        self.assertEqual(s.call(GET, {"id": "a"}), self.row)

    def test_parent_never_enters_trace(self):
        for bad in (
            {"entries": [{"id": "a"}, {"id": "foreign"}]},
            {"entries": [{"id": "a", "extra": "foreign"}]},
            {"entries": "a"},
            {"entries": [{}]},
            {"entries": [], "more": True},
        ):
            with self.subTest(bad=bad):
                s = self.start()
                self.parent = bad
                with self.assertRaises(ValueError):
                    s.call(LIST, {})
                self.assertEqual(s.events, [])
                with self.assertRaises(ValueError):
                    s.call("finish", NOMINATE)
                self.assertFalse(list(self.p.state.glob("pending-*")))

    def test_misbound_allowed_id(self):
        s = self.start()
        self.row["id"] = "b"
        with self.assertRaises(ValueError):
            s.call(GET, {"id": "a"})
        self.assertEqual(len(self.calls), 1)
        self.assertEqual(s.events, [])

    def test_saved_direct_and_search_stop_before_child(self):
        s = self.learn()
        self.parent["entries"].append({"id": "foreign"})
        with self.assertRaises(ValueError):
            s.call("selected_state", {})
        s.call("search_tools", {"query": "selected_state"})
        with self.assertRaises(ValueError):
            s.call("call_saved", {"name": "selected_state", "arguments": {}})
        self.assertEqual(self.calls, [(LIST, {}), (LIST, {})])
        self.assertEqual(s.events, [])
        self.assertEqual(s.call(GET, {"id": "a"}), self.row)
        self.assertFalse(s.clean)

    def test_saved_changed_mismatch_and_regrant(self):
        s = self.learn()
        self.parent["entries"][0]["id"] = "b"
        with self.assertRaises(ValueError):
            s.call("selected_state", {})
        self.assertEqual(s.events, [])
        self.row = {"id": "b", "state": "closed"}
        self.assertEqual(s.call("selected_state", {}), {"state": "closed"})
        r = deepcopy(RULES)
        r[GET].pop()
        self.p.install(ALLOW, {"records": r}, TOOLS)
        with self.assertRaises(ValueError):
            s.call("selected_state", {})
        fresh = Session(Project(self.p.folder), self.reader)
        self.assertNotIn("selected_state", fresh.mounted)
        with self.assertRaises(ValueError):
            fresh.call(GET, {"id": "b"})

    def test_no_partial_or_ambiguous_policy(self):
        for bad in (
            None,
            {},
            {GET: RULES[GET]},
            {**RULES, "other": []},
            {**RULES, LIST: []},
            {**RULES, LIST: RULES[LIST] * 2},
            {**RULES, GET: [{"args": {}, "result": {}}]},
            {**RULES, LIST: [{"args": {}, "result": {"entries": ["any"]}}]},
        ):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                self.p.install(ALLOW, {"records": bad}, TOOLS)
        self.assertFalse(self.p.path.exists())

    def test_finish_is_not_a_second_input_channel(self):
        s = self.start()
        s.call(LIST, {})
        s.call(GET, {"id": "a"})
        with self.assertRaises(ValueError):
            s.call("finish", dict(NOMINATE, answer={"id": "foreign"}))
        self.assertFalse(list(self.p.state.glob("pending-*")))
