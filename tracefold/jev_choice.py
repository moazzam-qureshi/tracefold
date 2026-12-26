"""Explicit TypeSafe Jev opt-in for an internal choice, never an agent router."""

import json
import re
import subprocess
import sys
from copy import deepcopy
from http.client import HTTPSConnection
from pathlib import Path
from time import monotonic


class JevChoice:
    """Use with Host's choice capability. Consent covers both state and criteria.

    Host must be authorized to send these to TypeSafe. Keep credentials and consent
    callbacks out of the store; revision must be the actual resolved model ID.
    """

    def __init__(self, key, *, revision, consent):
        if not (
            isinstance(key, str)
            and key
            and key.isascii()
            and key.isprintable()
            and not any(c.isspace() for c in key)
            and callable(consent)
            and re.fullmatch(r"jev-[0-9]+(?:\.[0-9]+){1,3}", revision)
        ):
            raise ValueError("invalid Jev configuration")
        self._key = key
        self.revision = revision
        self._consent = consent

    def __call__(self, text, question, *, timeout_s):
        self.last_usage = None
        start = monotonic()
        body = deepcopy({"state": text, "model": "jev-latest", "questions": question})
        if self._consent(text, deepcopy(body["questions"])) is not True:
            raise PermissionError("Jev request not approved")
        return self._predict(body, timeout_s - (monotonic() - start))

    def _decode(self, data, labels):
        if data.get("model") != self.revision or set(data.get("answers", {})) != {"decision"}:
            raise ValueError("unexpected Jev response or model drift")
        choice = data["answers"]["decision"]
        conf = choice.get("confidence")
        if (
            choice.get("type") != "choice"
            or choice.get("choice") not in labels
            or type(conf) not in (int, float)
            or not 0 <= conf <= 1
            or set(choice["probabilities"]) != set(labels)
        ):
            raise ValueError("invalid choice")
        # The host primitive validates scores, winner, margin and abstention.
        self.last_usage = {
            k: v
            for k, v in data.get("usage", {}).items()
            if k in ("input_tokens", "output_tokens") and type(v) is int
        }
        return {k: choice[k] for k in ("type", "choice", "probabilities", "confidence")}

    def _predict(self, body, remaining):
        if not 0 < remaining <= 120:
            raise TimeoutError("Jev deadline")
        q = body["questions"]
        if (
            set(q) != {"decision"}
            or q["decision"]["type"] != "choice"
            or "defer" not in q["decision"]["criteria"]
        ):
            raise ValueError("expected one bounded internal decision")
        # An isolated, single-shot helper puts DNS and slow reads under the same
        # wall clock deadline. Never send the credential in argv or environment.
        try:
            result = subprocess.run(
                [sys.executable, "-ISB", str(Path(__file__).resolve())],
                env={},
                input=json.dumps([self._key, body], allow_nan=False).encode(),
                timeout=remaining,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                check=False,
            )
        except subprocess.TimeoutExpired:
            raise TimeoutError("Jev deadline") from None
        if result.returncode:
            raise RuntimeError("Jev request unavailable")
        return self._decode(json.loads(result.stdout), q["decision"]["criteria"])


def _send():
    key, body = json.load(sys.stdin)
    conn = HTTPSConnection("api.typesafe.ai", timeout=10)
    try:
        conn.request(
            "POST",
            "/v1/systemone",
            json.dumps(body),
            {"Content-Type": "application/json", "Authorization": "Bearer " + key},
        )
        res = conn.getresponse()
        if res.status != 200:
            raise SystemExit(1)
        data = res.read(65537)
        if len(data) > 65536:
            raise SystemExit(1)
        sys.stdout.buffer.write(data)
    finally:
        conn.close()


if __name__ == "__main__":
    _send()
