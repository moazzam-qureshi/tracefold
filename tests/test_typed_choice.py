import unittest

from tracefold.typed_choice import Abstain, ChoicePolicy, lower

POLICY = ChoicePolicy(
    "read_case", "message", "guide", "topic", frozenset({"track", "cancel", "defer"})
)


def steps():
    return [
        ["read", "case", "read_case", {"id": "args.id"}],
        [
            "decide",
            "label",
            "case.message",
            "Select topic",
            {"track": "where", "cancel": "cancel it", "defer": "unclear"},
        ],
        ["read", "g", "guide", {"topic": "label"}],
        ["return", {"title": "g.title"}],
    ]


def prediction(a, b, c, winner="track"):
    return dict(type="choice", choice=winner, probabilities=dict(track=a, cancel=b, defer=c))


class TypedChoiceTest(unittest.TestCase):
    def test_lowering(self):
        s = steps()
        out, choice = lower(s, POLICY)
        self.assertEqual(s, steps())
        self.assertEqual(out[1], ["read", "label", "tfPrivateChoice", {"state": "case.message"}])
        self.assertEqual(out[2], s[2])

        def model(text, q):
            self.assertEqual(text, "where?")
            self.assertEqual(q["decision"]["criteria"], s[1][4])
            return prediction(0.8, 0.1, 0.1)

        self.assertEqual(choice("where?", model), "track")

    def test_abstain(self):
        _, choice = lower(steps(), POLICY)
        for bad in [
            None,
            {},
            prediction(0.6, 0.35, 0.05),
            prediction(0.2, 0.1, 0.7, "defer"),
            prediction(0.8, 0.1, 0.1, "cancel"),
            prediction(float("nan"), 0.1, 0.2),
            prediction(True, 0, 0),
            prediction(0.8, 0.4, 0.1),
            prediction(0.8, 0.1, 0.1, "write"),
        ]:
            with self.assertRaises(Abstain):
                choice("test", lambda *_, response=bad: response)

        def offline(*_):
            raise TimeoutError()

        with self.assertRaises(Abstain):
            choice("test", offline)

    def test_confinement(self):
        for i, j, bad in [
            (0, 2, "tfPrivateChoice"),
            (1, 2, "args.text"),
            (1, 2, "case.owner"),
            (1, 4, {"track": "x"}),
            (2, 2, "write"),
            (2, 3, {"account": "label"}),
            (3, 1, {"title": "case.message"}),
        ]:
            s = steps()
            s[i][j] = bad
            with self.assertRaises(ValueError):
                lower(s, POLICY)
