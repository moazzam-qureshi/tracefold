import json
import sys
import unittest
from unittest.mock import patch

import test_lance
from test_relay_records import GET, LIST

from tracefold.relay import __main__ as cli


class Routes(unittest.TestCase):
    def test_codex_explicit(self):
        with patch.object(sys, "argv", ["tracefold", "codex", "--jev"]):
            self.assertTrue(cli.arguments().jev)
        with patch.object(sys, "argv", ["tracefold", "compile", "id", "--provider", "codex"]):
            self.assertEqual(cli.arguments().provider, "codex")
        with patch.object(sys, "argv", ["tracefold", "compile", "id"]):
            self.assertEqual(cli.arguments().provider, "claude")


class Filter(unittest.TestCase):
    setUp = test_lance.LibraryTests.setUp
    fresh = test_lance.LibraryTests.fresh
    project = test_lance.LibraryTests.project

    def test_scoped_recovery(self):
        from tracefold.relay.relevance import Filtered, selection

        session = Filtered(self.p, self.fresh, selection(self.p, ["selected_state"]))
        self.assertEqual(
            {t["name"] for t in session.menu()},
            {"selected_state", "finish", "search_tools", "call_saved"},
        )
        self.assertRaises(ValueError, session.call, LIST, {})
        args = {"name": LIST, "arguments": {}}
        self.assertRaises(ValueError, session.call, "call_saved", args)
        results = session.call("search_tools", {"query": "selected"})
        self.assertIn(LIST, {t["name"] for t in results["tools"]})
        self.assertEqual(self.calls, [])
        self.assertEqual(session.call("call_saved", args), {"entries": [{"id": "b"}]})
        self.assertEqual(session.call("selected_state", {}), {"state": "closed"})
        self.assertEqual(self.calls, [(LIST, {}), (LIST, {}), (GET, {"id": "b"})])
        self.p.path.rename(self.p.state / "revoked")
        self.assertRaises(OSError, session.call, "call_saved", args)
        self.assertEqual(len(self.calls), 3)

    def test_batch_and_fallback(self):
        from tracefold.relay import relevance as rank

        def reply(payload, check):
            check()
            self.assertEqual(payload["state"], {"request": "selected state"})
            self.assertEqual(set(payload["questions"]), {LIST, GET, "selected_state"})
            self.assertNotIn("program", json.dumps(payload))
            self.assertNotIn(str(self.home), json.dumps(payload))
            return {
                "model": "jev-1.14.0",
                "answers": {
                    n: {"type": "noul", "noul": 0.9 if n == "selected_state" else 0.1}
                    for n in payload["questions"]
                },
            }

        with patch.object(rank, "request_scores", side_effect=reply) as send:
            flag, token = rank.configure(self.p, "selected state")
            self.assertEqual(send.call_count, 1)
            self.assertEqual(flag, "--menu")
            self.assertEqual(json.loads(token)["names"], ["selected_state"])
            self.assertNotIn("selected state", token)
        for bad in [{}, {"model": "another"}, {"model": "jev-1.14.0", "answers": {}}]:
            with patch.object(rank, "request_scores", return_value=bad):
                self.assertEqual(rank.configure(self.p, "selected state"), [])
        with patch.object(rank, "request_scores", side_effect=TimeoutError):
            self.assertEqual(rank.configure(self.p, "selected state"), [])

    def test_hidden_guess_cannot_create_a_nomination(self):
        from tracefold.relay.relevance import Filtered, selection

        s = Filtered(self.p, self.fresh, selection(self.p, [LIST]))
        with self.assertRaises(ValueError):
            s.call(GET, {"id": "b"})
        self.assertFalse(s.clean)
        self.assertEqual(self.calls, [])

    def test_invalid_result_or_empty_match(self):
        from tracefold.relay.relevance import pick

        for value in (True, 1.1, -0.5, None, float("nan")):
            reply = {"model": "jev-1.14.0", "answers": {GET: {"type": "noul", "noul": value}}}
            self.assertRaises(ValueError, pick, {GET}, reply)
        none = {"model": "jev-1.14.0", "answers": {GET: {"type": "noul", "noul": 0.1}}}
        self.assertEqual(pick({GET}, none), [])

    def test_declined_export_stays_offline(self):
        from tracefold.relay import relevance as rank

        with (
            patch("sys.stdin.isatty", return_value=True),
            patch("sys.stdout.isatty", return_value=True),
            patch("builtins.input", return_value="no"),
            patch("builtins.print"),
            patch.object(rank.http.client, "HTTPSConnection") as connect,
        ):
            self.assertEqual(rank.configure(self.p, "selected state"), [])
            connect.assert_not_called()

    def test_select_older_hit_not_on_initial_menu(self):
        from tracefold.relay.engine import Session, registry
        from tracefold.relay.relevance import Filtered, selection, shortlist

        lib = registry(self.p)
        item = lib.get("selected_state")
        for i in range(4):
            lib.add(
                dict(
                    item,
                    tool=dict(
                        item["tool"],
                        name=f"temp_{i}",
                        description="Use only: temperature check. Returns: weather. Not for: billing.",
                    ),
                )
            )
        self.assertNotIn("selected_state", Session(self.p, self.fresh).mounted)
        hits = shortlist(self.p, "selected")
        self.assertIn("selected_state", {tool["name"] for tool in hits})
        menu = selection(self.p, ["selected_state"])
        session = Filtered(self.p, self.fresh, menu)
        self.assertEqual(self.calls, [])
        self.assertEqual(session.call("selected_state", {}), {"state": "closed"})
        self.assertRaises(ValueError, Filtered, self.project("other"), self.fresh, menu)

    def test_one_preview_one_request_and_no_key_in_output(self):
        from tracefold.relay import relevance as rank

        reply = {"model": "jev-1.14.0", "answers": {GET: {"type": "noul", "noul": 0.7}}}
        with (
            patch("sys.stdin.isatty", return_value=True),
            patch("sys.stdout.isatty", return_value=True),
            patch("builtins.input", return_value="yes"),
            patch("builtins.print") as preview,
            patch.object(rank.getpass, "getpass", return_value="sample"),
            patch.object(rank.http.client, "HTTPSConnection") as connect,
        ):
            client = connect.return_value
            response = client.getresponse.return_value
            response.status = 200
            response.read.return_value = json.dumps(reply).encode()
            body = {"state": {"request": "selected state"}}
            result = rank.request_scores(body, self.p.check)
            self.assertEqual(rank.pick({GET}, result), [GET])
            client.request.assert_called_once()
            method, path, sent, _ = client.request.call_args.args
            self.assertEqual((method, path), ("POST", "/v1/systemone"))
            self.assertEqual(json.loads(sent), json.loads(preview.call_args.args[0]))
            self.assertNotIn("sample", str(preview.call_args_list))
            client.close.assert_called_once()
