"""Offline host contract. Actors, compiler and any predictions are scripted here."""

import json
import subprocess
import sys
import unittest
from copy import deepcopy
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from tracefold.typed_choice import PRIVATE, ChoicePolicy
from tracefold.workflows import Host, JevCapability, Scope

LEVELS = "all_levels"


def schema(*args):
    return dict(
        type="object",
        properties={a: {"type": "string"} for a in args},
        required=list(args),
        additionalProperties=False,
    )


def read(name, description, *args):
    return dict(type="function", name=name, description=description, parameters=schema(*args))


READS = [
    read("index", "List accessible station IDs as ids."),
    read("station", "Read a station by id, returns id and level.", "id"),
]
QUERY = "List every station id with its current level."
GOAL = "List levels for every accessible station."
NOMINATE = {"decision": "nominate", "task": GOAL}
SKIP = {"decision": "skip", "task": ""}

TOOL = dict(
    name=LEVELS,
    description="Use only: All accessible station levels, no inputs. Returns: rows of id and level, up to 31. Not for: subsets or IDs alone.",
    parameters=schema(),
    program=[
        ["read", "stations", "index", {}],
        [
            "each",
            "key",
            "stations.ids",
            [["read", "s", "station", {"id": "key"}], ["emit", {"id": "s.id", "level": "s.level"}]],
        ],
        ["return", {"rows": "records"}],
    ],
)


def repeat(instructions, request, menu, call):
    return dict(answer=call(LEVELS, {}), workflow=SKIP)


def learn(instructions, request, menu, call):
    ids = call("index", {})["ids"]
    return dict(answer=[call("station", {"id": i}) for i in ids], workflow=NOMINATE)


class Sandbox(unittest.TestCase):
    def setUp(self):
        self.tmp = TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = Path(self.tmp.name) / "tools"
        self.db = {"a": 4, "b": 3}
        self.ids = list(self.db)
        self.dispatched = []
        self.sent = []

    def fetch(self, name, args):
        self.dispatched.append((name, args))
        if name == "index":
            return {"ids": self.ids}
        return {"id": args["id"], "level": self.db[args["id"]]}

    def allowed(self, name, args):
        return name in ("index", LEVELS) or (name == "station" and args["id"] in self.db)

    def check(self, name, args, value):
        if name == LEVELS:
            return all(row["id"] in self.db for row in value["rows"])
        if name == "index":
            return all(key in self.db for key in value["ids"])
        return value["id"] == args["id"] and args["id"] in self.db

    def host(self, **kw):
        defaults = dict(
            store=self.store,
            session=lambda: Scope("alpha", "access-a", "v1"),
            reads=READS,
            allow=self.allowed,
            read=self.fetch,
            check=self.check,
            success=lambda trace: True,
            consent=lambda packet: True,
            validate=lambda tool: tool == TOOL,
        )
        return Host(**(defaults | kw))


class Capture(Sandbox):
    def test_judgment_and_single_completed_episode(self):
        order = []

        def actor(instructions, request, menu, call):
            self.assertIn("nominate", instructions)
            self.assertIn("skip", instructions)
            self.assertIn("superset", instructions)
            self.assertEqual((request, menu), (QUERY, READS))
            self.assertFalse(self.dispatched)
            result = learn(instructions, request, menu, call)
            order.append("finished")
            return result

        def gate(name):
            def approve(data):
                order.append(name)
                return True

            return approve

        def decline(packet):
            order.append("teacher")
            self.sent.append(packet)
            return None

        result = self.host(success=gate("success"), consent=gate("consent")).run(
            QUERY, actor, decline
        )
        self.assertEqual(order, ["finished", "success", "consent", "teacher"])
        self.assertEqual(result.answer, [{"id": "a", "level": 4}, {"id": "b", "level": 3}])
        (packet,) = self.sent
        self.assertEqual(packet["read_api"], READS)
        self.assertEqual(packet["goal"], GOAL)
        self.assertIn("Use only:", packet["instructions"])
        self.assertNotIn("decide", packet["instructions"])
        self.assertEqual(
            packet["trace"], [{"request": QUERY}, *result.events, {"answer": result.answer}]
        )
        self.assertEqual([(e["read"], e["args"]) for e in result.events], self.dispatched)
        self.assertEqual(result.events[0]["result"], {"ids": ["a", "b"]})
        self.assertIsNone(result.saved)

    def test_validate_save_and_fresh_optional_call(self):
        seen = []

        def validate(tool):
            seen.append(deepcopy(tool))
            tool.clear()
            return True

        host = self.host(validate=validate)
        candidate = deepcopy(TOOL)
        first = host.run(QUERY, learn, lambda packet: candidate)
        self.assertEqual(first.saved, LEVELS)
        self.assertEqual(seen, [TOOL])
        candidate.clear()
        self.db["a"] = 9
        self.dispatched.clear()

        def actor(instructions, request, menu, call):
            self.assertEqual(request, QUERY)
            self.assertFalse(self.dispatched)
            self.assertEqual(
                menu,
                [
                    *READS,
                    dict(
                        type="function",
                        **{k: TOOL[k] for k in ("name", "description", "parameters")},
                    ),
                ],
            )
            return repeat(instructions, request, menu, call)

        second = self.host(validate=validate).run(QUERY, actor, self.sent.append)
        self.assertEqual(seen, [TOOL, TOOL])
        self.assertEqual(
            second.answer, {"rows": [{"id": "a", "level": 9}, {"id": "b", "level": 3}]}
        )
        self.assertEqual([name for name, _ in self.dispatched], ["index", "station", "station"])
        self.assertFalse(self.sent)


MORE = [
    *READS,
    read("note", "Fetch station note text by id.", "id"),
    read("lookup", "Read public reference card title by topic.", "topic"),
]
POLICY = ChoicePolicy("note", "text", "lookup", "topic", frozenset({"rain", "wind", "defer"}))
MATCH = dict(
    name="reference_card",
    description="Use only: Match a station note by accessible id to a public reference. Returns: one title or error if unclear. Not for: note text or levels.",
    parameters=schema("id"),
    program=[
        ["read", "n", "note", {"id": "args.id"}],
        [
            "decide",
            "kind",
            "n.text",
            "Select the weather topic.",
            {"rain": "precipitation", "wind": "air speed", "defer": "other or unclear"},
        ],
        ["read", "card", "lookup", {"topic": "kind"}],
        ["return", {"title": "card.title"}],
    ],
)
QUESTION = "Get the reference card title for station a's note."


def match_learn(instructions, request, menu, call):
    call("note", {"id": "a"})
    return dict(
        answer=call("lookup", {"topic": "rain"}),
        workflow={"decision": "nominate", "task": "Find a station note's reference card."},
    )


def match(instructions, request, menu, call):
    return dict(answer=call("reference_card", {"id": "a"}), workflow=SKIP)


def prediction(winner="rain", rain=0.8, wind=0.1, defer=0.1):
    return dict(
        type="choice",
        choice=winner,
        confidence=0.9,
        probabilities=dict(rain=rain, wind=wind, defer=defer),
    )


class Mixed(Sandbox):
    def setUp(self):
        super().setUp()
        self.message = "downpour"
        self.predictions = []

    def fetch(self, name, args):
        if name in ("note", "lookup"):
            self.dispatched.append((name, args))
            if name == "note":
                return {"text": self.message}
            return {"title": {"rain": "Precipitation", "wind": "Gusts"}[args["topic"]]}
        return super().fetch(name, args)

    def allowed(self, name, args):
        if name in ("reference_card", "note"):
            return args["id"] in self.db
        if name == "lookup":
            return args["topic"] in ("rain", "wind")
        return super().allowed(name, args)

    def check(self, name, args, value):
        if name == "note":
            return set(value) == {"text"} and type(value["text"]) is str
        if name in ("reference_card", "lookup"):
            return set(value) == {"title"} and value["title"] in ("Precipitation", "Gusts")
        return super().check(name, args, value)

    def predict(self, text, question):
        self.predictions.append((text, question))
        return prediction() if text == "downpour" else prediction("wind", 0.1, 0.8)

    def capability(self):
        return JevCapability(
            POLICY, "p1", "offline-double-v1", 2.0, 0.7, lambda text, questions: True, self.predict
        )

    def mixed(self, **kw):
        defaults = dict(
            reads=MORE,
            validate=lambda tool: tool in (MATCH, TOOL),
            choice=self.capability(),
        )
        return self.host(**(defaults | kw))

    def test_choice_after_reopen_alongside_deterministic(self):
        host = self.mixed()
        self.assertEqual(host.run(QUERY, learn, lambda p: TOOL).saved, LEVELS)

        def teacher(packet):
            self.sent.append(packet)
            return MATCH

        self.assertEqual(host.run(QUESTION, match_learn, teacher).saved, "reference_card")
        (packet,) = self.sent
        self.assertIn("decide", packet["instructions"])
        self.assertIn("TypeSafe Jev", packet["instructions"])
        self.assertEqual(
            packet["choice"],
            dict(
                source="note",
                field="text",
                sink="lookup",
                argument="topic",
                labels=["defer", "rain", "wind"],
            ),
        )
        host = self.mixed()
        self.assertEqual(host.run(QUERY, repeat).answer["rows"][0]["level"], 4)
        self.assertEqual(self.predictions, [])

        def actor(instructions, request, menu, call):
            self.assertEqual(
                [m["name"] for m in menu],
                ["index", "station", "note", "lookup", LEVELS, "reference_card"],
            )
            self.assertNotIn("tfPrivateChoice", str(menu))
            return match(instructions, request, menu, call)

        for message, topic, title in [
            ("downpour", "rain", "Precipitation"),
            ("strong gusts", "wind", "Gusts"),
        ]:
            self.message = message
            self.dispatched.clear()
            outcome = host.run(QUESTION, actor)
            self.assertEqual(outcome.answer, {"title": title})
            self.assertEqual(self.dispatched, [("note", {"id": "a"}), ("lookup", {"topic": topic})])
            self.assertEqual(
                self.predictions[-1],
                (
                    message,
                    {
                        "decision": {
                            "type": "choice",
                            "instructions": MATCH["program"][1][3],
                            "criteria": MATCH["program"][1][4],
                        }
                    },
                ),
            )
        self.assertEqual(len(self.predictions), 2)

    def test_external_jev_requires_explicit_per_prediction_consent(self):
        self.mount()
        seen = []

        def consent(text, questions):
            seen.append((text, questions))
            return False

        base = self.capability()
        with self.assertRaises(ValueError):
            self.mixed(choice=replace(base, allow_external=None))
        for gate in (consent, lambda *args: 1):
            h = self.mixed(choice=replace(base, allow_external=gate))
            self.assertEqual(set(h.run(QUESTION, match).answer), {"error"})
        self.assertEqual(self.dispatched, [("note", {"id": "a"})] * 2)
        self.assertFalse(self.predictions)
        self.assertEqual(seen[0][0], "downpour")
        self.assertEqual(set(seen[0][1]), {"decision"})

    def mount(self):
        host = self.mixed()
        self.assertEqual(host.run(QUERY, learn, lambda p: TOOL).saved, LEVELS)
        self.assertEqual(host.run(QUESTION, match_learn, lambda p: MATCH).saved, MATCH["name"])
        self.dispatched.clear()

    def test_isolated_process_reopen_both_programs(self):
        self.mount()
        code = """
import sys, json
from pathlib import Path
sys.path[:0] = sys.argv[1:3]
from test_scoped_host import Mixed, QUERY, QUESTION, repeat, match
case = Mixed()
case.setUp()
try:
    case.store = Path(sys.argv[3])
    case.db['b'] = 27
    host = case.mixed()
    answers = [host.run(QUERY, repeat).answer, host.run(QUESTION, match).answer]
    case.message = 'strong gusts'
    answers.append(host.run(QUESTION, match).answer)
    print(json.dumps(answers))
finally:
    case.doCleanups()
"""
        tests = Path(__file__).resolve().parent
        data = subprocess.check_output(
            [sys.executable, "-IB", "-c", code, tests.parent, tests, self.store],
            cwd=self.tmp.name,
            timeout=10,
        )
        self.assertEqual(
            json.loads(data),
            [
                {"rows": [{"id": "a", "level": 4}, {"id": "b", "level": 27}]},
                {"title": "Precipitation"},
                {"title": "Gusts"},
            ],
        )

    def test_fail_closed_predictions_and_deadline(self):
        self.mount()

        def timeout(*a, **kw):
            raise TimeoutError("sensitive diagnostics")

        bad = [
            None,
            {},
            prediction("defer", 0.1, 0.1, 0.8),
            prediction("wind", 0.4, 0.55, 0.05),
            prediction("wind"),
            prediction("other"),
            prediction(rain=True),
            prediction(rain=float("nan")),
            prediction() | {"probabilities": {"rain": 1}},
            prediction() | {"action": "other"},
            prediction() | {"confidence": False},
            prediction() | {"confidence": 0.1},
            {k: v for k, v in prediction().items() if k != "confidence"},
        ]

        def refuse(predict):
            self.dispatched.clear()
            choice = replace(self.capability(), predict=predict)
            result = self.mixed(choice=choice).run(QUESTION, match)
            self.assertEqual(set(result.answer), {"error"})
            self.assertNotIn("sensitive", str(result))
            self.assertEqual(self.dispatched, [("note", {"id": "a"})])

        refuse(timeout)
        for value in bad:
            with self.subTest(value=value):
                refuse(lambda *a, response=value, **kw: response)
        with patch("tracefold.workflows._choice.monotonic", side_effect=[10, 12.1]):
            refuse(self.predict)

    def test_source_denied_invalid_or_missing_and_sink_denied(self):
        self.mount()

        def refuse(**kw):
            self.dispatched.clear()
            result = self.mixed(**kw).run(QUESTION, match)
            self.assertEqual(set(result.answer), {"error"})
            self.assertNotIn("lookup", str(self.dispatched))
            return result.events

        self.assertFalse(refuse(allow=lambda n, a: n != "note"))
        self.assertFalse(self.dispatched)
        self.assertFalse(refuse(check=lambda n, a, v: n != "note"))
        self.assertFalse(refuse(read=lambda n, a: {}))
        for self.message in (None, " ", "x" * 513):
            refuse()
        self.assertFalse(self.predictions)
        self.message = "downpour"
        refuse(allow=lambda n, a: n != "lookup")
        self.assertEqual(len(self.predictions), 1)

    def test_capability_is_pinned_but_not_needed_for_deterministic(self):
        self.mount()
        base = self.capability()
        for choice in [
            None,
            replace(base, policy_revision="p2"),
            replace(base, provider_revision="provider2"),
            replace(base, timeout_s=3),
            replace(base, min_confidence=0.8),
            replace(base, policy=replace(POLICY, field="other")),
        ]:
            host = self.mixed(choice=choice)
            self.assertEqual(names(host), [m["name"] for m in MORE] + [LEVELS])
            self.assertEqual(set(host.run(QUESTION, match).answer), {"error"})
        self.assertFalse(self.predictions or self.dispatched)

    def test_no_stale_menu_during_validation(self):
        self.mount()
        current = [Scope("alpha", "access-a", "v1")]

        def approval(tool):
            if tool == MATCH:
                current[0] = Scope("beta", "access-a", "v1")
            return True

        self.assertEqual(
            names(self.mixed(session=lambda: current[0], validate=approval)),
            [m["name"] for m in MORE],
        )

    def test_private_and_invalid_flows_never_approved(self):
        for item in [
            read(PRIVATE, "Not a primitive", "state"),
            read("fake", PRIVATE),
            read("fake", "Not a primitive", PRIVATE),
        ]:
            with self.assertRaises(ValueError):
                self.mixed(reads=[*MORE, item])
        seen = []
        host = self.mixed(validate=seen.append)
        self.assertEqual(
            set(
                host.run(
                    QUESTION, lambda i, q, m, c: {"answer": c(PRIVATE, {"state": "text"})}
                ).answer
            ),
            {"error"},
        )
        self.assertFalse(self.dispatched)
        nested = deepcopy(TOOL)
        nested["program"][1][3][0][2] = PRIVATE
        alt = deepcopy(TOOL)
        alt["program"][1][3][0] = [
            "first",
            "s",
            [["station", {"id": "key"}], [PRIVATE, {"state": "key"}]],
        ]
        candidates = [
            nested,
            alt,
            TOOL | {"name": PRIVATE},
            TOOL | {"description": TOOL["description"] + PRIVATE},
        ]
        for i, j, bad in [
            (0, 2, PRIVATE),
            (1, 2, "n.secret"),
            (1, 2, "args.id"),
            (1, 4, {"bogus": "label"}),
            (2, 2, "station"),
            (2, 3, {"topic": "args.id"}),
            (3, 1, {"out": "n.text"}),
            (0, 3, {"id": "args.missing"}),
            (1, 1, "args"),
            (1, 3, PRIVATE),
        ]:
            candidate = deepcopy(MATCH)
            candidate["program"][i][j] = bad
            candidates.append(candidate)
        for candidate in candidates:
            self.assertIsNone(host.run(QUESTION, match_learn, lambda p, x=candidate: x).saved)
        self.mixed(choice=None, validate=seen.append).run(QUESTION, match_learn, lambda p: MATCH)
        self.assertFalse(seen or self.predictions)


def names(host):
    return host.run("menu", lambda i, q, m, c: {"answer": [x["name"] for x in m]}).answer


class Boundaries(Sandbox):
    def mount(self):
        host = self.host()
        self.assertEqual(host.run(QUERY, learn, lambda p: TOOL).saved, LEVELS)
        self.dispatched.clear()
        return host

    def test_r5a_parent_must_be_clean_before_event_or_child(self):
        host = self.mount()
        self.ids.insert(1, "FOREIGN")

        def actor(i, q, m, call):
            refusal = call(LEVELS, {})
            self.assertEqual(set(refusal), {"error"})
            self.assertEqual(self.dispatched, [("index", {})])
            self.assertEqual(call("index", {}), refusal)
            self.assertEqual(call("station", {"id": "FOREIGN"}), refusal)
            self.assertEqual(self.dispatched, [("index", {}), ("index", {})])
            good = call("station", {"id": "a"})
            self.assertEqual(good, {"id": "a", "level": 4})
            return dict(answer=[refusal, good], workflow=NOMINATE)

        outcome = host.run(QUERY, actor, self.sent.append)
        self.assertFalse(self.sent)
        self.assertEqual(
            outcome.events,
            [{"read": "station", "args": {"id": "a"}, "result": {"id": "a", "level": 4}}],
        )
        self.assertNotIn("FOREIGN", repr(outcome))
        self.assertNotIn(b"FOREIGN", next(self.store.iterdir()).read_bytes())

    def test_failed_inner_read_never_yields_partial_or_retries(self):
        self.mount()

        def read_bad(name, args):
            if args.get("id") == "b":
                self.dispatched.append((name, args))
                raise RuntimeError("FOREIGN")
            return self.fetch(name, args)

        outcome = self.host(read=read_bad).run(QUERY, repeat)
        self.assertEqual(set(outcome.answer), {"error"})
        self.assertNotIn("FOREIGN", repr(outcome))
        self.assertEqual(len(outcome.events), 2)
        self.assertEqual(len(self.dispatched), 3)

    def test_error_envelopes_are_not_data_even_when_check_accepts(self):
        self.mount()
        for error in [None, {"error": "backend failure", "ids": ["a"]}]:

            def unavailable(name, args, data=error):
                if name == "index":
                    return data
                return self.fetch(name, args)

            result = self.host(read=unavailable, check=lambda *a: True).run(QUERY, repeat)
            self.assertEqual(set(result.answer), {"error"})
            self.assertFalse(result.events or self.dispatched)

    def test_primitive_works_when_agent_ignores_saved_tool(self):
        host = self.mount()

        def narrow(i, q, m, call):
            self.assertIn(LEVELS, [x["name"] for x in m])
            return {"answer": call("station", {"id": "b"})["level"], "workflow": SKIP}

        self.assertEqual(host.run("One level only", narrow).answer, 3)
        self.assertEqual(self.dispatched, [("station", {"id": "b"})])

    def test_unavailable_or_non_boolean_guard_fails_closed(self):
        for gate in ("success", "consent", "validate", "allow", "check"):
            with self.assertRaises((ValueError, TypeError)):
                self.host(**{gate: None})
        for gate in ("success", "consent"):
            for wrong in [None, 1, False, "yes"]:
                result = self.host(**{gate: lambda data, value=wrong: value}).run(
                    QUERY, learn, self.sent.append
                )
                self.assertEqual(len(result.answer), 2)
                self.assertFalse(self.sent or result.saved)
        for wrong in [None, 1, False, "yes"]:
            result = self.host(validate=lambda tool, x=wrong: x).run(QUERY, learn, lambda p: TOOL)
            self.assertIsNone(result.saved)
        self.assertFalse(list(self.store.iterdir()))
        self.mount()
        self.assertEqual(names(self.host(validate=lambda t: 1)), ["index", "station"])
        for gate in ("allow", "check"):
            result = self.host(**{gate: lambda *a: 1}).run(QUERY, repeat)
            self.assertEqual(set(result.answer), {"error"})
            self.assertFalse(result.events)
        self.assertEqual(
            set(self.host(check=lambda n, a, v: n != LEVELS).run(QUERY, repeat).answer), {"error"}
        )

    def test_skip_missing_malformed_or_trivial_nomination(self):
        for judgment in [
            SKIP,
            None,
            {},
            {"decision": "nominate", "task": " "},
            NOMINATE | {"extra": True},
        ]:

            def decide(i, q, m, call, j=judgment):
                return learn(i, q, m, call) | {"workflow": j}

            self.assertEqual(len(self.host().run(QUERY, decide, self.sent.append).answer), 2)

        def single(i, q, m, call):
            return {"answer": call("index", {}), "workflow": NOMINATE}

        self.host().run(QUERY, single, self.sent.append)
        self.assertFalse(self.sent)

    def test_detached_calls_trace_consent_and_expiry(self):
        calls = []

        def actor(i, q, m, call):
            calls.append(call)
            first = call("index", {})
            first["ids"].append("forged")
            return dict(answer=call("station", {"id": "a"}), workflow=NOMINATE)

        def approve(packet):
            packet.clear()
            return True

        def broken(packet):
            self.sent.append(packet)
            packet["trace"][-1]["answer"].clear()
            raise RuntimeError("failed")

        outcome = self.host(consent=approve).run(QUERY, actor, broken)
        self.assertEqual(outcome.answer, {"id": "a", "level": 4})
        self.assertEqual(self.sent[0]["trace"][1]["result"], {"ids": ["a", "b"]})
        self.assertEqual(set(calls[0]("index", {})), {"error"})
        self.assertEqual(len(self.dispatched), 2)

    def test_invalid_tools_rejected_before_host_approval(self):
        seen = []
        host = self.host(validate=seen.append)
        for description in [
            "general",
            "Use only: X Returns: . Not for: Y",
            "Use only: X Returns: Y Not for: Z Returns: Q",
            TOOL["description"] + "\n",
        ]:
            host.run(QUERY, learn, lambda packet, d=description: TOOL | {"description": d})
        for bad in [
            {"extra": 1},
            {"program": "print('no')"},
            {"parameters": schema("unused")},
            {"name": "station"},
            {"program": [*TOOL["program"][:-1], ["return", {"error": "records"}]]},
            {"program": [["return", {"x": "records"}]]},
            {"program": [*TOOL["program"][:-1], ["return", {"x": "s.id"}]]},
            {"program": [["read", "x", "missing", {}], ["return", {"x": "x"}]]},
            {
                "program": [
                    ["read", "x", "station", {"id": "session.principal"}],
                    ["return", {"x": "x"}],
                ]
            },
            {"program": [["read", "x", "station", {"id": "a"}], ["return", {"x": "x"}]]},
        ]:
            host.run(QUERY, learn, lambda packet, bad=bad: TOOL | bad)
        self.assertFalse(seen or list(self.store.iterdir()))

    def test_request_snapshot_is_the_original_not_actor_edits(self):
        request = {"text": QUERY}

        def actor(i, q, m, call):
            q["text"] = "replacement"
            return learn(i, q, m, call)

        self.host().run(request, actor, self.sent.append)
        self.assertEqual(self.sent[0]["trace"][0], {"request": {"text": QUERY}})
        self.assertEqual(request, {"text": QUERY})

    def test_invalid_unicode_must_not_alias_a_scope_on_json_roundtrip(self):
        with self.assertRaises(ValueError):
            self.host(session=lambda: Scope("\ud800\udc00", "access-a", "v1"))

    def test_scope_and_menu_drift(self):
        self.mount()
        for scope in [
            Scope("beta", "access-a", "v1"),
            Scope("alpha", "other", "v1"),
            Scope("alpha", "access-a", "v2"),
        ]:
            self.assertEqual(names(self.host(session=lambda s=scope: s)), ["index", "station"])
        self.assertEqual(names(self.host(reads=READS[::-1])), ["station", "index"])
        current = [Scope("alpha", "access-a", "v1")]

        def switch(n, a):
            current[0] = Scope("beta", "access-a", "v1")
            return self.fetch(n, a)

        result = self.host(session=lambda: current[0], read=switch).run(QUERY, repeat)
        self.assertEqual(set(result.answer), {"error"})
        self.assertFalse(result.events)
        self.assertEqual(self.dispatched, [("index", {})])

    def test_private_store_and_integrity(self):
        host = self.mount()
        (path,) = self.store.iterdir()
        self.assertEqual(self.store.stat().st_mode & 0o777, 0o700)
        self.assertEqual(path.stat().st_mode & 0o777, 0o600)
        data = path.read_bytes()
        self.assertEqual(json.loads(data)["items"], [{"tool": TOOL, "pin": None}])
        self.assertNotIn(QUERY.encode(), data)
        path.chmod(0o644)
        self.assertEqual(names(host), ["index", "station"])
        path.chmod(0o600)
        link = self.store.parent / "link"
        link.symlink_to(self.store)
        self.assertEqual(names(self.host(store=link)), ["index", "station"])
        self.store.chmod(0o755)
        self.assertEqual(names(host), ["index", "station"])
        self.store.chmod(0o700)
        path.write_bytes(data.replace(b"all_levels", b"anything"))
        self.assertEqual(names(self.host(validate=lambda t: True)), ["index", "station"])
        self.assertIsNone(host.run(QUERY, learn, lambda p: TOOL).saved)

    def test_read_cap_aborts_without_partial_result(self):
        host = self.mount()
        self.ids = ["a"] * 32
        result = host.run(QUERY, repeat)
        self.assertEqual(set(result.answer), {"error"})
        self.assertEqual(len(self.dispatched), 32)
