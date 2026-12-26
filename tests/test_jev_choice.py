import unittest

from tracefold.jev_choice import JevChoice

QUESTIONS = {
    "decision": {
        "type": "choice",
        "criteria": {"track": "shipping", "cancel": "cancellation", "defer": "unclear"},
        "instructions": "Classify.",
    }
}


class JevTests(unittest.TestCase):
    def test_no_consent_no_call(self):
        seen = []

        def deny(text, q):
            seen.append((text, q))
            return False

        p = JevChoice("not-a-live-key", revision="jev-1.14.0", consent=deny)
        with self.assertRaises(PermissionError):
            p("where", QUESTIONS, timeout_s=2)
        self.assertEqual(seen, [("where", QUESTIONS)])
        self.assertNotIn("not-a-live-key", repr(p))

    def test_return_only_typed_decision_from_recorded_jev(self):
        p = JevChoice("not-a-live-key", revision="jev-1.14.0", consent=lambda *_: False)
        observed = {
            "type": "choice",
            "choice": "track",
            "confidence": 1.0,
            "probabilities": {"track": 1.0, "cancel": 0.0, "defer": 0.0},
        }
        data = {"model": "jev-1.14.0", "answers": {"decision": observed}}
        out = p._decode(data, QUESTIONS["decision"]["criteria"])
        self.assertEqual(out, observed)
        with self.assertRaises(ValueError):
            p._decode(dict(data, model="jev-1.16.0"), QUESTIONS["decision"]["criteria"])
        with self.assertRaises(ValueError):
            p._decode(data, {"unrelated"})

    def test_no_network_if_expired_or_invalid(self):
        p = JevChoice("not-a-live-key", revision="jev-1.14.0", consent=lambda *_: True)
        with self.assertRaises(TimeoutError):
            p("where", QUESTIONS, timeout_s=0)
        with self.assertRaises(ValueError):
            p("where", {"route": QUESTIONS["decision"]}, timeout_s=1)
