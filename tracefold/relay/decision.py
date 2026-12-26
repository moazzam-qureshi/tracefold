"""Optional TypeSafe Jev decision capability for the relay. Owner-approved, one-use.

The agent never sees this module's state. The owner reviews pending(state) and runs
approve(state, spec, text, questions) out of agent reach; inference only consumes.
"""

import hashlib
import hmac
import json
import os
import re
import secrets
import stat
import time
from pathlib import Path
from time import monotonic

from ..jev_choice import JevChoice
from ..typed_choice import ChoicePolicy
from ..workflows._choice import JevCapability
from ..workflows._store import digest

SPEC_KEYS = frozenset({"source", "field", "sink", "argument", "labels", "revision"})
TIMEOUT_S = 30.0
MARGIN_S = 1.0
MIN_CONFIDENCE = 0.62  # Matches typed_choice's conservative acceptance threshold.
RECEIPT_TTL_S = 300
LEDGER_MAX = 256
LIMIT = 65536
KEY = "jev.key"
PENDING = "jev.pending"
RECEIPT = "jev.receipt"
USED = "jev.used"
_clock = time.time
_IDENT = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,62}")
_REVISION = re.compile(r"jev-[0-9]+(?:\.[0-9]+){1,3}")
_REPO = Path(__file__).resolve().parents[2]


def _ident(value):
    return type(value) is str and _IDENT.fullmatch(value) is not None


def _spec(spec):
    if not (type(spec) is dict and set(spec) == SPEC_KEYS):
        raise ValueError("invalid Jev spec")
    labels = spec["labels"]
    if not (
        all(_ident(spec[k]) for k in ("source", "field", "sink", "argument"))
        and spec["source"] != spec["sink"]
        and type(labels) is list
        and 3 <= len(labels) <= 10
        and len(set(labels)) == len(labels)
        and all(_ident(x) for x in labels)
        and "defer" in labels
        and type(spec["revision"]) is str
        and _REVISION.fullmatch(spec["revision"]) is not None
    ):
        raise ValueError("invalid Jev spec")
    return {k: (list(v) if k == "labels" else v) for k, v in spec.items()}


def _state(state):
    """Private owner directory, never a link, never inside this repo or the working
    project (the cwd, unless the cwd is the home or root directory, not a project)."""
    if not (isinstance(state, Path) and state.is_absolute()):
        raise ValueError("invalid Jev state")
    info = state.lstat()
    resolved = state.resolve()
    project = Path.cwd().resolve()
    if project in (Path.home().resolve(), Path("/")):
        project = _REPO
    if not (
        stat.S_ISDIR(info.st_mode)
        and info.st_uid == os.geteuid()
        and stat.S_IMODE(info.st_mode) == 0o700
        and resolved == state
        and not resolved.is_relative_to(_REPO)
        and not resolved.is_relative_to(project)
    ):
        raise PermissionError("Jev state must be a private directory outside the project")
    return state


def _questions(spec, text, questions):
    """The exact single bounded decision lower() emits for this spec, nothing else."""
    ok = type(text) is str and 0 < len(text) <= 512 and bool(text.strip())
    q = (
        questions.get("decision")
        if type(questions) is dict and set(questions) == {"decision"}
        else None
    )
    ok = ok and type(q) is dict and set(q) == {"type", "instructions", "criteria"}
    ok = ok and q["type"] == "choice" and type(q["instructions"]) is str
    ok = ok and type(q["criteria"]) is dict and set(q["criteria"]) == set(spec["labels"])
    ok = ok and all(
        type(v) is str and 0 < len(v) <= 512 and v.strip()
        for v in [q["instructions"], *q["criteria"].values()]
    )
    if not ok:
        raise ValueError("Jev request outside spec")


def _canon(value):
    return json.dumps(value, allow_nan=False, ensure_ascii=False, sort_keys=True).encode()


def _request(spec, text, questions):
    return hashlib.sha256(_canon(["relay-jev-request-v1", spec, text, questions])).hexdigest()


def _read_private(path):
    """Read an owner-only 0600 regular file with no links; None if absent."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    except FileNotFoundError:
        return None
    except OSError:
        raise PermissionError("unsafe Jev state file") from None
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        if not (
            stat.S_ISREG(info.st_mode)
            and info.st_uid == os.geteuid()
            and stat.S_IMODE(info.st_mode) == 0o600
            and info.st_nlink == 1
            and info.st_size <= LIMIT
        ):
            raise PermissionError("unsafe Jev state file")
        data = stream.read(LIMIT + 1)
    if len(data) > LIMIT:
        raise PermissionError("unsafe Jev state file")
    return data


def _write_private(state, name, value):
    data = _canon(value)
    if len(data) > LIMIT:
        raise ValueError("Jev state record too large")
    tmp = state / (".tmp-" + secrets.token_hex(16))
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp, state / name)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def _key(root):
    """Operator-managed state/jev.key: owner 0600, regular, one link. Never logged."""
    data = _read_private(root / KEY)
    if data is None or len(data) > 4096:
        raise PermissionError("Jev key unavailable")
    try:
        key = data.decode("ascii")
    except UnicodeDecodeError:
        raise PermissionError("Jev key unavailable") from None
    return key[:-1] if key.endswith("\n") else key


def _mac(key, request, nonce, expires):
    message = _canon(["relay-jev-receipt-v1", request, nonce, expires])
    return hmac.new(key.encode("ascii"), message, hashlib.sha256).hexdigest()


def _parse_receipt(data, request):
    record = json.loads(data)
    if not (
        type(record) is dict
        and set(record) == {"v", "request", "nonce", "expires", "mac"}
        and record["v"] == 1
        and all(type(record[k]) is str for k in ("request", "nonce", "mac"))
        and type(record["expires"]) is int
    ):
        raise ValueError("invalid Jev receipt")
    now = _clock()
    fresh = now < record["expires"] <= now + RECEIPT_TTL_S
    return record if fresh and hmac.compare_digest(record["request"], request) else None


def _used(root):
    data = _read_private(root / USED)
    used = {} if data is None else json.loads(data)
    if not (type(used) is dict and all(type(v) is int for v in used.values())):
        raise ValueError("invalid Jev receipt ledger")
    now = _clock()
    return {k: v for k, v in used.items() if v > now}


def _receipt(root, request):
    """Non-destructive pre-check: a fresh, unconsumed receipt for this exact request."""
    data = _read_private(root / RECEIPT)
    record = None if data is None else _parse_receipt(data, request)
    if record is None or record["nonce"] in _used(root):
        return None
    return record


def _consume(root, request, key):
    """Atomically claim the one receipt. Returns its claimed deadline only for a
    verified, unused receipt, else None. The caller rechecks it before sending."""
    claim = root / (".claim-" + secrets.token_hex(16))
    try:
        os.rename(root / RECEIPT, claim)
    except FileNotFoundError:
        return None
    try:
        data = _read_private(claim)
    finally:
        claim.unlink(missing_ok=True)
    record = None if data is None else _parse_receipt(data, request)
    if record is None:
        return None
    expected = _mac(key, request, record["nonce"], record["expires"])
    if not hmac.compare_digest(record["mac"], expected):
        return None
    used = _used(root)
    if record["nonce"] in used or len(used) >= LEDGER_MAX:
        return None
    used[record["nonce"]] = record["expires"]
    _write_private(root, USED, used)
    return record["expires"]


def approve(state, spec, text, questions):
    """Owner-only, run out of agent reach AFTER reviewing pending(state). No prompts.

    Writes one short-lived, single-use receipt bound to this exact spec, text and
    questions, MACed with the operator key. Returns only non-secret metadata.
    """
    spec = _spec(spec)
    root = _state(state)
    _questions(spec, text, questions)
    request = _request(spec, text, questions)
    key = _key(root)
    nonce = secrets.token_hex(16)
    expires = int(_clock()) + RECEIPT_TTL_S
    record = {
        "v": 1,
        "request": request,
        "nonce": nonce,
        "expires": expires,
        "mac": _mac(key, request, nonce, expires),
    }
    _write_private(root, RECEIPT, record)
    return {"request": request, "expires": expires}


def pending(state):
    """Latest denied request for the owner to review: {spec, text, questions}, or None."""
    state = _state(state)
    data = _read_private(state / PENDING)
    if data is None:
        return None
    record = json.loads(data)
    if not (type(record) is dict and set(record) == {"spec", "text", "questions"}):
        raise ValueError("invalid Jev pending request")
    spec = _spec(record["spec"])
    _questions(spec, record["text"], record["questions"])
    return {"spec": spec, "text": record["text"], "questions": record["questions"]}


def capability(spec, state, check):
    """Build the host-owned JevCapability. Loads no secret; check() raises on revocation."""
    spec = _spec(spec)
    state = _state(state)
    if not callable(check):
        raise ValueError("invalid Jev revocation check")
    check()

    def allow_external(text, questions):
        check()
        _questions(spec, text, questions)
        root = _state(state)
        if _receipt(root, _request(spec, text, questions)) is not None:
            return True
        # Never approve here. Record the exact request for the owner and deny.
        _write_private(root, PENDING, {"spec": spec, "text": text, "questions": questions})
        return False

    def predict(text, questions):
        start = monotonic()
        check()
        _questions(spec, text, questions)
        root = _state(state)
        request = _request(spec, text, questions)
        if _receipt(root, request) is None:
            raise PermissionError("Jev request not approved")
        key = _key(root)  # The only secret read, at invocation, after approval exists.

        def consent(sent_text, sent_questions):
            # JevChoice calls this with the exact outgoing payload, just before sending.
            check()
            if _request(spec, sent_text, sent_questions) != request:
                return False
            deadline = _consume(root, request, key)
            if deadline is None:
                return False
            check()
            # Last step before JevChoice dispatches: the claimed deadline must still
            # hold after ledger I/O and the final revocation check.
            return _clock() < deadline

        choice = JevChoice(key, revision=spec["revision"], consent=consent)
        remaining = TIMEOUT_S - MARGIN_S - (monotonic() - start)
        return choice(text, questions, timeout_s=remaining)

    return JevCapability(
        policy=ChoicePolicy(
            spec["source"], spec["field"], spec["sink"], spec["argument"], frozenset(spec["labels"])
        ),
        policy_revision="relay-decision-v1:" + digest(sorted(spec.items())),
        provider_revision=spec["revision"],
        timeout_s=TIMEOUT_S,
        min_confidence=MIN_CONFIDENCE,
        allow_external=allow_external,
        predict=predict,
    )
