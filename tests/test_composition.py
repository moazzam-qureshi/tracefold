"""Incident -> deployed revision -> PR -> review team, using prior approvals."""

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
from tracefold.relay.engine import Session, register, registry, review
from tracefold.relay.transfer import export_tool
from tracefold.workflows._store import digest

STEPS = [
    ("incident", "ticket", "service"),
    ("deployment", "service", "revision"),
    ("change", "revision", "pr"),
    ("reviewer", "pr", "team"),
]
CHILD, PARENT, ROOT = "incident_revision", "incident_pr", "incident_team"


def params(arg):
    return dict(
        type="object",
        properties={arg: {"type": "string"}},
        required=[arg],
        additionalProperties=False,
    )


def candidate(name, first, second, link, field):
    return dict(
        name=name,
        description=f"Use only: find {field} for an incident ticket. Returns: {field}. Not for: change history.",
        parameters=params("ticket"),
        program=[
            ["read", "start", first, {"ticket": "args.ticket"}],
            ["read", "end", second, {link: "start." + link}],
            ["return", {field: "end." + field}],
        ],
    )


BASE = candidate(CHILD, "db__incident", "db__deployment", "service", "revision")
PR = candidate(PARENT, CHILD, "db__change", "revision", "pr")
TEAM = candidate(ROOT, PARENT, "db__reviewer", "pr", "team")


class Composition(unittest.TestCase):
    def setUp(self):
        home = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        self.enterContext(patch.dict(os.environ, HOME=str(home)))
        folder = home / "repo"
        folder.mkdir()
        (folder / ".mcp.json").write_text(
            json.dumps({"mcpServers": {"db": {"command": sys.executable}}})
        )
        self.p = Project(folder)
        self.allow = ["db." + n for n, _, _ in STEPS]
        specs = [
            dict(name=n, inputSchema=params(arg), annotations={"readOnlyHint": True})
            for n, arg, _ in STEPS
        ]
        self.tools = catalog({"db": specs}, self.allow)
        self.rules = {
            "db__" + n: [{"args": {a: a + i}, "result": {b: b + i}} for i in ("1", "2")]
            for n, a, b in STEPS
        }
        self.p.install(self.allow, {"records": self.rules}, self.tools)
        self.log = []
        self.save(BASE)

    def read(self, name, args):
        self.log.append((name, args))
        return next(x["result"] for x in self.rules[name] if x["args"] == args)

    def propose(self, plan, decision=None, search=False):
        s = Session(self.p, self.read)
        first, second, ret = plan["program"]
        inputs = {"ticket": "ticket1"}
        if search:
            s.call("search_tools", {"query": first[2]})
            v = s.call("call_saved", {"name": first[2], "arguments": inputs})
        else:
            v = s.call(first[2], inputs)
        answer = s.call(second[2], v)
        return s.call(
            "finish",
            dict(
                decision=decision or ("nominate" if plan == BASE else "compose"),
                task="From ticket get " + next(iter(ret[1])),
                inputs=inputs,
                answer=answer,
            ),
        )["pending"]

    def save(self, plan, **opts):
        key = self.propose(plan, **opts)
        packet = review(self.p, key)
        register(self.p, key, plan)
        return packet

    def test_composed_twice_recomputes_fresh_and_records_only_visible_steps(self):
        packet = self.save(PR)
        self.assertEqual([e["read"] for e in packet["trace"]], [CHILD, "db__change"])
        self.assertNotIn("service1", json.dumps(packet))
        self.assertEqual(packet["dependencies"], {CHILD: digest(registry(self.p).get(CHILD))})
        self.assertEqual(packet["read_api"][CHILD]["inputSchema"], params("ticket"))
        self.save(TEAM, search=True)
        self.log.clear()
        s = Session(Project(self.p.folder), self.read)
        self.assertEqual(s.call(ROOT, {"ticket": "ticket2"}), {"team": "team2"})
        self.assertEqual(self.log, [("db__" + n, {a: a + "2"}) for n, a, _ in STEPS])
        self.assertEqual(s.call("finish", {"decision": "skip"}), {"closed": True})
        with self.assertRaises(ValueError):
            export_tool(self.p, ROOT)

    def test_never_implicitly_compose_or_resave_a_single_tool(self):
        self.assertIn(
            "compose",
            next(t for t in Session(self.p, self.read).menu() if t["name"] == "finish")[
                "inputSchema"
            ]["properties"]["decision"]["enum"],
        )
        with self.assertRaises(ValueError):
            self.propose(PR, decision="nominate")
        with self.assertRaises(ValueError):
            self.propose(BASE, decision="compose")
        s = Session(self.p, self.read)
        s.call(CHILD, {"ticket": "ticket1"})
        with self.assertRaises(ValueError):
            s.call(
                "finish",
                dict(
                    decision="compose",
                    task="Again",
                    inputs={"ticket": "ticket1"},
                    answer={"revision": "revision1"},
                ),
            )
        s.call("finish", {"decision": "skip"})
        s.call("db__incident", {"ticket": "ticket1"})
        s.call("db__deployment", {"service": "service1"})
        key = s.call(
            "finish",
            dict(
                decision="nominate",
                task="Revision",
                inputs={"ticket": "ticket1"},
                answer={"revision": "revision1"},
            ),
        )["pending"]
        self.assertNotIn("dependencies", review(self.p, key))

    def test_changed_dependency_after_search_stops_before_io(self):
        self.save(PR)
        self.save(TEAM)
        s = Session(self.p, self.read)
        s.call("search_tools", {"query": ROOT})
        self.log.clear()
        (s.index.approvals / (CHILD + ".json")).write_text('"changed"')
        with self.assertRaises(ValueError):
            s.call("call_saved", {"name": ROOT, "arguments": {"ticket": "ticket2"}})
        self.assertEqual(self.log, [])
        self.assertNotIn(ROOT, Session(self.p, self.read).mounted)

    def test_stale_before_registration_and_wrong_candidate(self):
        key = self.propose(PR)
        wrong = deepcopy(PR)
        wrong["program"][-1][-1] = {"pr": "start.revision"}
        with self.assertRaises(ValueError):
            register(self.p, key, wrong)
        (registry(self.p).approvals / (CHILD + ".json")).write_text('"changed"')
        with self.assertRaises(ValueError):
            register(self.p, key, PR)
        self.assertFalse(registry(self.p).exists(PARENT))

    def test_grant_and_result_rules_apply_to_nested_reads(self):
        self.save(PR)
        self.log.clear()
        s = Session(self.p, self.read)
        with self.assertRaises(ValueError):
            s.call(PARENT, {"ticket": "forbidden"})
        self.assertEqual(self.log, [])

        def changed(n, args):
            result = self.read(n, args)
            return {"revision": "revision2"} if n == "db__deployment" else result

        with self.assertRaises(ValueError):
            Session(self.p, changed).call(PARENT, {"ticket": "ticket1"})
        self.assertEqual(len(self.log), 2)
        self.p.install(self.allow, {}, self.tools)
        self.assertNotIn(PARENT, Session(self.p, self.read).mounted)
        with self.assertRaises(ValueError):
            s.call(PARENT, {"ticket": "ticket1"})
        self.assertEqual(len(self.log), 2)

    def test_sibling_saved_tools_as_steps(self):
        # Two approved lookups. The parent must preserve both inputs, not reuse a result.
        s = Session(self.p, self.read)
        for i in ("1", "2"):
            s.call(CHILD, {"ticket": "ticket" + i})
        key = s.call(
            "finish",
            dict(
                decision="compose",
                task="Compare two incident revisions",
                inputs={"left": "ticket1", "right": "ticket2"},
                answer={"left": "revision1", "right": "revision2"},
            ),
        )["pending"]
        p = deepcopy(BASE)
        p.update(
            name="compare_revisions",
            description="Use only: compare two ticket revisions. Returns: left and right revision. Not for: change history.",
            parameters=dict(
                params("left"),
                properties={k: {"type": "string"} for k in ("left", "right")},
                required=["left", "right"],
            ),
            program=[["read", k, CHILD, {"ticket": "args." + k}] for k in ("left", "right")]
            + [["return", {"left": "left.revision", "right": "right.revision"}]],
        )
        register(self.p, key, p)
        self.log.clear()
        self.assertEqual(
            Session(self.p, self.read).call(p["name"], {"left": "ticket2", "right": "ticket1"}),
            {"left": "revision2", "right": "revision1"},
        )
        self.assertEqual(len(self.log), 4)

    def test_expanded_read_budget_counts_every_occurrence(self):
        for count in (16, 17):
            s = Session(self.p, self.read)
            for _ in range(count):
                s.call(CHILD, {"ticket": "ticket1"})
            args = dict(
                decision="compose",
                task="Revisions",
                inputs={"ticket": "ticket1"},
                answer={"revision": "revision1"},
            )
            if count == 16:
                self.assertIn("pending", s.call("finish", args))
            else:
                with self.assertRaises(ValueError):
                    s.call("finish", args)

    def test_reject_oversized_or_invalid_graph_before_any_read(self):
        self.save(PR)
        self.save(TEAM)
        index = registry(self.p)
        child = index.get(ROOT)
        for name in ("layer_four", "layer_five"):
            link = child["tool"]["name"]
            plan = deepcopy(BASE)
            plan.update(
                name=name,
                program=[
                    ["read", "first", link, {"ticket": "args.ticket"}],
                    ["read", "second", link, {"ticket": "args.ticket"}],
                    ["return", {"team": "second.team"}],
                ],
            )
            child = dict(
                tool=plan, pin=None, bindings={link: ["ticket"]}, dependencies={link: digest(child)}
            )
            index.add(child)
        s = Session(self.p, self.read)
        self.assertIn("layer_four", s.mounted)
        self.assertNotIn("layer_five", s.mounted)
        self.log.clear()
        with self.assertRaises(ValueError):
            s.call("layer_five", {"ticket": "ticket1"})
        self.assertEqual(self.log, [])

    def test_approval_is_not_a_substitute_for_original_pin(self):
        self.save(PR)
        lib = registry(self.p)
        record = lib.get(PARENT)
        record["tool"]["name"] = "modified"
        record["dependencies"][CHILD] = "0" * 64
        lib.add(record)
        s = Session(self.p, self.read)
        self.assertNotIn("modified", s.mounted)
        self.assertIn(PARENT, s.mounted)
        self.assertNotIn(
            "modified", [t["name"] for t in s.call("search_tools", {"query": "modified"})["tools"]]
        )

    def test_reject_emit_hidden_in_composed_tool(self):
        key = self.propose(PR)
        candidate = deepcopy(PR)
        # An unused emit would leave the witnessed trace unchanged.
        candidate["program"].insert(-1, ["emit", {"id": "end.pr"}])
        with self.assertRaises(ValueError):
            register(self.p, key, candidate)

    def test_judgment_teaches_compose_without_overwriting_existing_skill(self):
        skill = self.p.folder / ".claude/skills/tracefold-judgment/SKILL.md"
        self.assertIn("compose", skill.read_text())
        old = skill.read_text().split("Use decision compose")[0]
        skill.write_text(old)
        self.p.install(self.allow, {"records": self.rules}, self.tools)
        self.assertEqual(skill.read_text(), old)
        skill.write_text("manually customized")
        with self.assertRaises(ValueError):
            self.p.install(self.allow, {"records": self.rules}, self.tools)
        self.assertEqual(skill.read_text(), "manually customized")

    def test_primitive_cannot_be_relabelled_as_a_dependency(self):
        from tracefold.relay.records import check_trace

        with self.assertRaises(ValueError):
            check_trace(
                self.p,
                dict(
                    inputs={},
                    answer={},
                    trace=[dict(read="db__incident", args={"ticket": "forbidden"}, result={})],
                ),
                {"db__incident": object()},
            )

    def test_non_linear_child_can_run_but_cannot_be_composed(self):
        modified = deepcopy(BASE)
        modified["name"] = "emit_revision"
        modified["program"].insert(-1, ["emit", {"id": "end.revision"}])
        register(self.p, self.propose(BASE), modified)
        with self.assertRaises(ValueError):
            self.propose(candidate("emit_pr", "emit_revision", "db__change", "revision", "pr"))

    def test_owner_auto_search_finds_composed_tool(self):
        from argparse import Namespace
        from contextlib import chdir, redirect_stdout
        from io import StringIO

        from tracefold.relay.__main__ import dispatch

        self.save(PR)
        output = StringIO()
        with chdir(self.p.folder), redirect_stdout(output):
            dispatch(Namespace(cmd="search", mode="auto", query=PARENT))
        response = json.loads(output.getvalue())
        self.assertEqual("fts", response["mode"])
        self.assertEqual(PARENT, response["tools"][0]["name"])
