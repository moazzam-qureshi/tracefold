"""Offline tests for the relay TypeSafe Jev capability. Synthetic data only, no network."""

import json
import os
import stat
import tempfile
import unittest
from copy import deepcopy
from pathlib import Path
from unittest import mock

from tracefold.jev_choice import JevChoice
from tracefold.relay import decision
from tracefold.typed_choice import Abstain, lower
from tracefold.workflows._choice import JevCapability

SPEC = {
    "source": "getTicket",
    "field": "body",
    "sink": "getPolicy",
    "argument": "topic",
    "labels": ["refund", "shipping", "defer"],
    "revision": "jev-1.14.0",
}
API = {"getTicket": ["id"], "getPolicy": ["topic"]}
CRITERIA = {"refund": "asks for money back", "shipping": "asks where it is", "defer": "unclear"}


_ROOT = tempfile.TemporaryDirectory(prefix="relay-decision-tests-")


def tearDownModule():
    _ROOT.cleanup()  # Removes every synthetic state dir and synthetic key.


def scratch(prefix):
    return Path(tempfile.mkdtemp(prefix=prefix, dir=_ROOT.name))


def private_state():
    root = scratch("relay-decision-")
    os.chmod(root, 0o700)
    return root


class CapabilityTests(unittest.TestCase):
    def setUp(self):
        self.state = private_state()

    def test_factory_returns_existing_capability_without_key(self):
        cap = decision.capability(dict(SPEC), self.state, lambda: None)
        self.assertIs(type(cap), JevCapability)
        self.assertEqual(cap.provider_revision, "jev-1.14.0")
        self.assertEqual(cap.contract(API)["labels"], ["defer", "refund", "shipping"])
        self.assertEqual(len(cap.pin(API)), 64)
        self.assertFalse((self.state / "jev.key").exists())

    def test_rejects_inexact_spec_and_unsafe_state(self):
        for bad in (
            dict(SPEC, extra=1),
            {k: v for k, v in SPEC.items() if k != "revision"},
            dict(SPEC, labels=["refund", "shipping"]),
            dict(SPEC, labels=["refund", "shipping", "other"]),
            dict(SPEC, labels=("refund", "shipping", "defer")),
            dict(SPEC, revision="jev-latest"),
            dict(SPEC, sink="getTicket"),
        ):
            with self.assertRaises(ValueError):
                decision.capability(bad, self.state, lambda: None)
        os.chmod(self.state, 0o755)
        with self.assertRaises(PermissionError):
            decision.capability(dict(SPEC), self.state, lambda: None)
        os.chmod(self.state, 0o700)
        link = scratch("relay-link-") / "link"
        link.symlink_to(self.state)
        with self.assertRaises(PermissionError):
            decision.capability(dict(SPEC), link, lambda: None)
        with self.assertRaises(PermissionError):
            decision.capability(dict(SPEC), Path(__file__).resolve().parent, lambda: None)

    def test_state_inside_working_project_is_refused_but_home_cwd_is_not_a_project(self):
        parent = scratch("relay-project-")
        inside = parent / "state"
        inside.mkdir(mode=0o700)
        old = os.getcwd()
        os.chdir(parent)
        try:
            with self.assertRaises(PermissionError):
                decision.capability(dict(SPEC), inside, lambda: None)
            with mock.patch.object(decision.Path, "home", lambda: parent):
                cap = decision.capability(dict(SPEC), inside, lambda: None)
            self.assertIs(type(cap), JevCapability)
        finally:
            os.chdir(old)


class NoSend:
    """Replace the only send path. Any call is recorded, never a network request."""

    def __init__(self, result=None):
        self.calls = []
        self.result = result

    def __enter__(self):
        outer = self

        def fake(choice, body, remaining):
            outer.calls.append((choice.revision, body, remaining, choice._key))
            if outer.result is None:
                raise AssertionError("send attempted")
            return dict(outer.result)

        def refuse(*_a, **_k):
            raise AssertionError("subprocess attempted")

        self._patches = [
            mock.patch.object(JevChoice, "_predict", fake),
            mock.patch("tracefold.jev_choice.subprocess.run", refuse),
        ]
        for p in self._patches:
            p.start()
        return self

    def __exit__(self, *exc):
        for p in self._patches:
            p.stop()


def guard(callback, *args):
    # Same literal-True rule as the VM's _guard.
    if callback(*deepcopy(args)) is not True:
        raise ValueError("workflow contract not satisfied")


class RefusalTests(unittest.TestCase):
    def setUp(self):
        self.state = private_state()
        self.cap = decision.capability(dict(SPEC), self.state, lambda: None)
        program = [
            ["read", "t", "getTicket", {"id": "id"}],
            ["decide", "d", "t.body", "Classify the ticket.", CRITERIA],
            ["read", "p", "getPolicy", {"topic": "d"}],
            ["return", {"policy": "p.text"}],
        ]
        _steps, self.choose = lower(program, self.cap.policy)
        self.questions = {
            "decision": {
                "type": "choice",
                "instructions": "Classify the ticket.",
                "criteria": dict(CRITERIA),
            }
        }

    def test_missing_receipt_denies_before_send_and_records_pending(self):
        self.assertIsNone(decision.pending(self.state))
        with NoSend() as sent, self.assertRaises(ValueError):
            self.cap.infer("synthetic ticket text", self.questions, guard)
        self.assertEqual(sent.calls, [])
        self.assertEqual(
            decision.pending(self.state),
            {"spec": SPEC, "text": "synthetic ticket text", "questions": self.questions},
        )
        names = sorted(p.name for p in self.state.iterdir())
        self.assertEqual(names, ["jev.pending"])  # no receipt auto-written
        info = (self.state / "jev.pending").lstat()
        self.assertEqual(stat.S_IMODE(info.st_mode), 0o600)

    def test_choose_abstains_without_approval(self):
        def predict(text, questions):
            return self.cap.infer(text, questions, guard)

        with NoSend() as sent, self.assertRaises(Abstain):
            self.choose("synthetic ticket text", predict)
        self.assertEqual(sent.calls, [])
        self.assertEqual(decision.pending(self.state)["questions"], self.questions)

    def test_pending_rejects_tampered_or_linked_file(self):
        with NoSend(), self.assertRaises(ValueError):
            self.cap.infer("synthetic ticket text", self.questions, guard)
        path = self.state / "jev.pending"
        os.chmod(path, 0o644)
        with self.assertRaises(PermissionError):
            decision.pending(self.state)
        os.chmod(path, 0o600)
        os.link(path, self.state / "second")
        with self.assertRaises(PermissionError):
            decision.pending(self.state)


KEY = "synthetic-not-a-live-key"
TEXT = "synthetic ticket: where is my parcel"


def answer(choice, top):
    rest = (1 - top) / 2
    probs = {k: (top if k == choice else rest) for k in CRITERIA}
    return {"type": "choice", "choice": choice, "probabilities": probs, "confidence": top}


class ConsentTests(unittest.TestCase):
    def setUp(self):
        RefusalTests.setUp(self)

        def check():
            if getattr(self, "revoked", False):
                raise PermissionError("revoked")

        self.cap = decision.capability(dict(SPEC), self.state, check)
        self.write_key()

    def write_key(self, mode=0o600):
        fd = os.open(self.state / "jev.key", os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode)
        with os.fdopen(fd, "w") as f:
            f.write(KEY + "\n")
        os.chmod(self.state / "jev.key", mode)

    def predict(self, text, questions):
        return self.cap.infer(text, questions, guard)

    def test_owner_receipt_allows_exactly_one_send(self):
        out = decision.approve(self.state, dict(SPEC), TEXT, self.questions)
        self.assertNotIn(KEY, repr(out))
        receipt = (self.state / "jev.receipt").read_bytes()
        self.assertNotIn(KEY.encode(), receipt)
        with NoSend(answer("shipping", 0.9)) as sent:
            self.assertEqual(self.choose(TEXT, self.predict), "shipping")
        self.assertEqual(len(sent.calls), 1)
        revision, body, remaining, key = sent.calls[0]
        self.assertEqual((revision, key), ("jev-1.14.0", KEY))
        self.assertEqual(body["state"], TEXT)
        self.assertEqual(body["questions"], self.questions)
        self.assertTrue(0 < remaining <= decision.TIMEOUT_S)
        self.assertFalse((self.state / "jev.receipt").exists())
        with NoSend(answer("shipping", 0.9)) as sent, self.assertRaises(Abstain):
            self.choose(TEXT, self.predict)
        self.assertEqual(sent.calls, [])  # consumed

    def test_replayed_receipt_is_refused(self):
        decision.approve(self.state, dict(SPEC), TEXT, self.questions)
        saved = (self.state / "jev.receipt").read_bytes()
        with NoSend(answer("shipping", 0.9)):
            self.choose(TEXT, self.predict)
        fd = os.open(self.state / "jev.receipt", os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(saved)
        with NoSend(answer("shipping", 0.9)) as sent, self.assertRaises(Abstain):
            self.choose(TEXT, self.predict)
        self.assertEqual(sent.calls, [])

    def test_expired_or_mismatched_receipt_is_denied_before_send(self):
        decision.approve(self.state, dict(SPEC), TEXT, self.questions)
        later = decision._clock() + decision.RECEIPT_TTL_S + 1
        with mock.patch.object(decision, "_clock", lambda: later):
            with NoSend(answer("shipping", 0.9)) as sent, self.assertRaises(Abstain):
                self.choose(TEXT, self.predict)
        self.assertEqual(sent.calls, [])
        decision.approve(self.state, dict(SPEC), TEXT, self.questions)
        with NoSend(answer("shipping", 0.9)) as sent, self.assertRaises(Abstain):
            self.choose(TEXT + " and refund", self.predict)
        self.assertEqual(sent.calls, [])
        self.assertEqual(decision.pending(self.state)["text"], TEXT + " and refund")

    def test_forged_receipt_is_denied_before_send(self):
        decision.approve(self.state, dict(SPEC), TEXT, self.questions)
        path = self.state / "jev.receipt"
        record = json.loads(path.read_bytes())
        record["mac"] = "0" * 64
        path.write_text(json.dumps(record))
        with NoSend(answer("shipping", 0.9)) as sent, self.assertRaises(Abstain):
            self.choose(TEXT, self.predict)
        self.assertEqual(sent.calls, [])

    def test_revocation_blocks_send_even_after_approval(self):
        decision.approve(self.state, dict(SPEC), TEXT, self.questions)
        self.revoked = True
        with NoSend(answer("shipping", 0.9)) as sent, self.assertRaises(Abstain):
            self.choose(TEXT, self.predict)
        self.assertEqual(sent.calls, [])
        # Revocation after the pre-check but before the send also blocks it.
        calls = {"n": 0}

        def late_check():
            calls["n"] += 1
            if calls["n"] > 2:
                raise PermissionError("revoked")

        cap = decision.capability(dict(SPEC), self.state, late_check)
        with NoSend(answer("shipping", 0.9)) as sent, self.assertRaises(Abstain):
            self.choose(TEXT, lambda t, q: cap.infer(t, q, guard))
        self.assertEqual(sent.calls, [])
        self.assertGreater(calls["n"], 2)

    def test_semantic_uncertainty_abstains(self):
        for result in (answer("defer", 0.9), answer("refund", 0.5), answer("refund", 0.4)):
            decision.approve(self.state, dict(SPEC), TEXT, self.questions)
            with NoSend(result) as sent, self.assertRaises(Abstain):
                self.choose(TEXT, self.predict)
            self.assertEqual(len(sent.calls), 1)

    def test_key_is_only_loaded_at_invocation_and_must_be_private(self):
        decision.approve(self.state, dict(SPEC), TEXT, self.questions)
        (self.state / "jev.key").unlink()
        self.assertIs(self.cap.allow_external(TEXT, deepcopy(self.questions)), True)
        with NoSend(answer("shipping", 0.9)) as sent, self.assertRaises(Abstain):
            self.choose(TEXT, self.predict)
        self.assertEqual(sent.calls, [])
        self.write_key(0o644)
        with self.assertRaises(PermissionError):
            decision.approve(self.state, dict(SPEC), TEXT, self.questions)
        (self.state / "jev.key").unlink()
        target = self.state / "elsewhere"
        os.close(os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))
        (self.state / "jev.key").symlink_to(target)
        with self.assertRaises(PermissionError):
            decision.approve(self.state, dict(SPEC), TEXT, self.questions)

    def test_approve_rejects_requests_outside_spec(self):
        bad = deepcopy(self.questions)
        bad["decision"]["criteria"]["other"] = "x"
        with self.assertRaises(ValueError):
            decision.approve(self.state, dict(SPEC), TEXT, bad)
        with self.assertRaises(ValueError):
            decision.approve(self.state, dict(SPEC), "", self.questions)
        with self.assertRaises(ValueError):
            decision.approve(self.state, dict(SPEC, revision="jev-latest"), TEXT, self.questions)
        self.assertFalse((self.state / "jev.receipt").exists())
        # A receipt for another model pin never authorizes this capability.
        decision.approve(self.state, dict(SPEC, revision="jev-2.0"), TEXT, self.questions)
        with NoSend(answer("shipping", 0.9)) as sent, self.assertRaises(Abstain):
            self.choose(TEXT, self.predict)
        self.assertEqual(sent.calls, [])


class DeadlineTests(unittest.TestCase):
    """The receipt deadline must hold at dispatch,
    not only when the receipt is claimed. Synthetic fixture clock, no real time."""

    def setUp(self):
        RefusalTests.setUp(self)
        ConsentTests.write_key(self)
        self.now = [10000.25]
        patch = mock.patch.object(decision, "_clock", lambda: self.now[0])
        patch.start()
        self.addCleanup(patch.stop)
        self.expires = decision.approve(self.state, dict(SPEC), TEXT, self.questions)["expires"]
        self.assertEqual(self.expires, 10300)
        self.now[0] = 10299.75

    def run_choice(self, check):
        cap = decision.capability(dict(SPEC), self.state, check)
        with NoSend(answer("shipping", 0.9)) as sent, self.assertRaises(Abstain):
            self.choose(TEXT, lambda t, q: cap.infer(t, q, guard))
        return sent.calls

    def test_expiry_during_final_check_blocks_dispatch(self):
        moved = []

        def check():
            # The final check is the first one after the ledger is written.
            if (self.state / "jev.used").exists() and not moved:
                moved.append(True)
                self.now[0] += 0.50

        self.assertEqual(self.run_choice(check), [])
        self.assertEqual(moved, [True])
        self.assertGreater(self.now[0], self.expires)

    def test_expiry_during_ledger_write_blocks_dispatch(self):
        real = decision._write_private

        def slow_write(root, name, value):
            real(root, name, value)
            if name == decision.USED:
                self.now[0] += 0.50

        with mock.patch.object(decision, "_write_private", slow_write):
            self.assertEqual(self.run_choice(lambda: None), [])
        self.assertFalse((self.state / "jev.receipt").exists())  # consumed, not reusable

    def test_receipt_still_valid_at_dispatch_sends_once(self):
        def check():
            if (self.state / "jev.used").exists():
                self.now[0] = 10299.99

        cap = decision.capability(dict(SPEC), self.state, check)
        with NoSend(answer("shipping", 0.9)) as sent:
            self.assertEqual(self.choose(TEXT, lambda t, q: cap.infer(t, q, guard)), "shipping")
        self.assertEqual(len(sent.calls), 1)

    def test_abstain_subclasses_from_decode_propagate_unwrapped(self):
        class Deferred(Abstain):
            pass

        decision.approve(self.state, dict(SPEC), TEXT, self.questions)

        def fake(choice, body, remaining):
            raise Deferred("synthetic defer")

        cap = decision.capability(dict(SPEC), self.state, lambda: None)
        with mock.patch.object(JevChoice, "_predict", fake):
            with self.assertRaises(Deferred):
                cap.predict(TEXT, deepcopy(self.questions))


if __name__ == "__main__":
    unittest.main()
