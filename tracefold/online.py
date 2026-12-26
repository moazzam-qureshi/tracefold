"""Serial, opt-in learning around a trusted, read-only agent.

One private local registry per immutable scope, tool version and policy revision.
Never salvage an interrupted registry. Raw observations stay in memory.
"""

import hashlib
import json
import os
import re
import stat
import tempfile
from collections import deque
from dataclasses import dataclass
from pathlib import Path

from .mine import IDENT, encodable, mine, valid_pattern, valid_source, valid_text
from .optimize import optimize
from .runtime import ReplayPolicy, Runtime


@dataclass(frozen=True)
class Outcome:
    value: str
    event: str
    model_turns: int
    fast_reads: int = 0


def _fingerprint(value):
    # Total and injective on str: identical to UTF-8 for well-formed text, so
    # existing digests are unchanged; a lone surrogate can never raise here.
    return hashlib.sha256(value.encode("utf-8", "surrogatepass")).hexdigest()


def _slot(query, value):
    """Span of the single whole-identifier occurrence of ``value``, else None.

    Token boundaries match ``_masks``: ``lay`` inside ``Display`` is not a slot.
    """
    if type(value) is not str or not re.fullmatch(IDENT, value):
        return None
    spans = [m.span() for m in re.finditer(r"(?<![\w-])" + re.escape(value) + r"(?![\w-])", query)]
    return spans[0] if len(spans) == 1 else None


def _digest(data):
    return _fingerprint(json.dumps(data, sort_keys=True))


def _shape(pattern):
    # Argument renames, alternate tools and teacher aliases cannot reset a veto.
    return _fingerprint(re.sub(r"\{[^{}]+\}", "{}", pattern))


def _masks(query):
    # A rejected language may intersect another pattern with a different slot.
    if valid_text(query) and len(query) <= 320:
        for token in re.finditer(r"(?<![\w-])" + IDENT + r"(?![\w-])", query):
            yield _shape(query[: token.start()] + "{}" + query[token.end() :])


def _reads(row):
    return [s for s in row["observations"] if s["type"] == "TOOL"]


def _field(row):
    fields = [key for key, v in _reads(row)[-1]["output"].items() if v == row["output"]]
    return fields[0] if len(fields) == 1 else None


@dataclass(frozen=True)
class _Caller:
    key: str
    value: str
    pattern: str


def _caller(query, reads):
    """Require one independent input. A previous result is never a tie-breaker."""
    outputs = set()
    roots = []
    for step in reads:
        roots.extend((k, v) for k, v in step["input"].items() if v not in outputs)
        outputs.update(v for v in step["output"].values() if type(v) is str)
    if len(roots) != 1:
        return None
    key, value = roots[0]
    span = _slot(query, value)
    if span is None:
        return None
    slot = "{" + key + "}"
    pattern = query[: span[0]] + slot + query[span[1] :]
    return _Caller(key, value, pattern) if valid_pattern(pattern, slot) else None


def _check(plan, row, policy):
    """Shadow the complete call chain against the host's reads, never a second lookup."""
    calls = deque(_reads(row))

    def recorded(name):
        def read(**kwargs):
            step = calls.popleft()
            if step["name"] != name or step["input"] != kwargs:
                raise ValueError("trace divergence")
            return step["output"]

        return read

    readers = {s["name"]: recorded(s["name"]) for s in calls}
    result = Runtime([plan], readers, policy=policy).run(row["input"])
    return (
        not calls
        and result.path == "compiled"
        and result.value == row["output"]
        and _field(row) == plan["outputs"][0]
    )


class _ScopeMismatch(ValueError):
    pass


class _Registry:
    """Single writer, trusted directory, local POSIX filesystem.

    Durably mark a dispatch *before* speculating or learning. A failed replace
    may leave a perfectly parseable but invalid active plan behind. The marker
    survives that failure, including when no further write can succeed. Never
    clear someone else's marker. A checksum detects damage, not hostile edits.
    """

    def __init__(self, path, identity):
        self.path = path
        self.pending = path.with_name(path.name + ".pending")
        self.identity = identity
        self.snapshot = None

    def _read(self):
        try:
            info = self.path.lstat()
        except FileNotFoundError:
            return None
        if not stat.S_ISREG(info.st_mode) or info.st_mode & 0o077 or info.st_uid != os.getuid():
            raise PermissionError("expected a private registry")
        return self.path.read_bytes()

    def load(self):
        if self.pending.exists():
            raise OSError("interrupted registry")
        self.snapshot = self._read()
        if self.snapshot is None:
            return [], set(), {}
        data = json.loads(self.snapshot)
        if data.pop("checksum") != _digest(data):
            raise ValueError("damaged registry")
        if data["identity"] != self.identity:
            raise _ScopeMismatch
        return data["entries"], set(data["veto"]), data["evidence"]

    def _sync_parent(self):
        fd = os.open(self.path.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)

    def begin(self):
        if self._read() != self.snapshot:
            raise OSError("stale worker")
        with self.pending.open("xb") as handle:
            os.fsync(handle.fileno())
        self._sync_parent()

    def commit(self, entries, veto, evidence):
        data = dict(identity=self.identity, entries=entries, veto=sorted(veto), evidence=evidence)
        payload = json.dumps({**data, "checksum": _digest(data)}, sort_keys=True).encode()
        if payload != self.snapshot and (self.snapshot or entries or veto or evidence):
            with tempfile.NamedTemporaryFile(dir=self.path.parent, delete=False) as handle:
                handle.write(payload)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(handle.name, self.path)
            self._sync_parent()
            if self._read() != payload:
                raise OSError("registry commit not visible")
            self.snapshot = payload
        # Commit point. No fallible work after this. Losing the unlink on a
        # crash can only resurrect a veto, never an old (already synced) plan.
        self.pending.unlink()


class AgentJIT:
    """Only a host-supplied ReplayPolicy can authorize hits. Serial use only."""

    def __init__(self, tools, original, path, *, version, policy=None, teacher=None, decide=None):
        if not valid_text(version):
            raise ValueError("nonempty host version required")
        self.tools = dict(tools)
        self.original = original
        self.teacher = teacher
        self.decide = decide
        self.version = version
        self.policy = policy
        self.path = Path(path)
        self.history = deque(maxlen=64)
        self._disable("unsupported")
        if type(policy) is ReplayPolicy:
            self._store = _Registry(self.path, self._identity())
            try:
                self.entries, self.veto, self.evidence = self._store.load()
                self.disabled = None
            except _ScopeMismatch:
                self._disable("scope_mismatch")
            except (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError):
                self._disable("state_error")

    def _identity(self):
        return dict(
            # Earlier snapshots cannot prove valid promotion IDs or complete vetoes.
            format=3,
            version=self.version,
            scope=self.policy.scope,
            revision=self.policy.revision,
            tools=sorted(self.tools),
        )

    def _disable(self, event):
        self.disabled = event
        self.entries = []
        self.history.clear()
        self.evidence = {}
        self.veto = set()

    def _begin(self):
        if self.disabled:
            return False
        try:
            if type(self.policy) is not ReplayPolicy or self._identity() != self._store.identity:
                raise ValueError("scope changed")
            self._store.begin()
        except (OSError, ValueError, TypeError):
            self._disable("state_error")
            return False
        return True

    def _finish(self):
        try:
            self._store.commit(self.entries, self.veto, self.evidence)
        except (OSError, ValueError, TypeError, RecursionError):
            self._disable("state_error")

    def _routes(self, query):
        matches = []
        for entry in self.entries:
            engine = Runtime([entry["plan"]], {})
            for rx, _, _, _ in engine.routes:
                if match := rx.fullmatch(query):
                    matches.append((entry, match[1]))
        return matches

    @staticmethod
    def _bound(match, bindings):
        entry, value = match
        key = Runtime([entry["plan"]], {}).routes[0][1]
        return bindings == {key: value}

    def _original(self, query):
        row = self.original(query)
        if row.get("input") != query:
            raise ValueError("agent returned an unrelated trace")
        return row

    def run(self, query, *, bindings=None):
        if not encodable(query):
            # Unlearnable: no marker, matching, hashing or learning. Hand the
            # unchanged input to the host once; never catch or retry its errors.
            row = self._original(query)
            return Outcome(row["output"], self.disabled or "unsupported", row.get("model_turns", 0))
        if not self._begin():
            row = self._original(query)
            return Outcome(row["output"], self.disabled, row.get("model_turns", 0))
        try:
            result = self._dispatch(query, bindings)
        finally:
            # Never catch/retry a host exception, even a host OSError.
            self._finish()
        if not self.disabled:
            return result
        if result.event == "hit":
            row = self._original(query)
            return Outcome(
                row["output"], self.disabled, row.get("model_turns", 0), result.fast_reads
            )
        return Outcome(result.value, self.disabled, result.model_turns, result.fast_reads)

    def _dispatch(self, query, bindings):
        matches = self._routes(query)
        reads = 0
        event = None
        if self.veto and not self.veto.isdisjoint(_masks(query)):
            event = "quarantined"
        elif len(matches) > 1:
            event = "ambiguous"
        elif matches and bindings is not None and not self._bound(matches[0], bindings):
            event = "conflict"
        elif matches and matches[0][0]["active"]:
            entry, _ = matches[0]
            runtime = Runtime([entry["plan"]], self.tools, policy=self.policy)
            result = runtime.run(query, bindings=bindings)
            if result.path == "compiled":
                return Outcome(result.value, "hit", 0, result.calls)
            reads = result.calls
            self._retire(entry)
            event = "invalidated"
        row = self._original(query)
        # Even a forced fallback may contradict another interpretation of the text.
        learned = self._observe(row, select=True, bindings=bindings, blocked=event)
        return Outcome(row["output"], event or learned, row.get("model_turns", 0), reads)

    def _retire(self, entry):
        for other in self.entries:
            if other["family"] == entry["family"]:
                self.veto.update(map(_shape, other["plan"]["patterns"]))
        self.entries = [e for e in self.entries if e["family"] != entry["family"]]
        self.history.clear()

    def observe(self, row):
        """Ingest one trusted trace, including normalized OTLP records."""
        if not self._begin():
            return self.disabled
        try:
            event = self._observe(row)
        finally:
            self._finish()
        return self.disabled or event

    def _assess(self, row, *, remember):
        """Record actual structural evidence before any route can interpret it.

        An ambiguous observation can contradict a future pair on any plausible
        slot, but cannot supply a binding. Bad IDs can only contribute negatives.
        """
        query = row["input"]
        try:
            reads = _reads(row)
            if (
                not reads
                or not valid_text(row.get("output"))
                or row.get("level") == "ERROR"
                or any(s.get("level") == "ERROR" for s in row["observations"])
                or any(s["name"] not in self.tools for s in reads)
            ):
                raise ValueError("incomplete trace")
            caller = _caller(query, reads)
            field = _field(row)
            signature = _digest([field, [(s["name"], sorted(s["input"])) for s in reads]])
        except (TypeError, KeyError, AttributeError, IndexError, ValueError):
            self.veto.update(_masks(query))
            return None, None

        # A normalized argument can uniquely match a *fixed* word while the
        # request contains another spelling of it. Keep all possible negatives;
        # only an existing exact template can disambiguate by position then.
        if caller and _slot(query.casefold(), caller.value.casefold()):
            shapes = {_shape(caller.pattern)}
        else:
            shapes = set(_masks(query))
            caller = None
        if field is None or any(self.evidence.get(s, signature) != signature for s in shapes):
            self.veto.update(shapes)
        elif remember:
            self.evidence.update(dict.fromkeys(shapes, signature))
        return field, caller

    def _observe(self, row, *, select=False, bindings=None, blocked=None):
        query = row.get("input")
        if not encodable(query):
            return "unsupported"
        if self.veto and not self.veto.isdisjoint(_masks(query)):
            blocked = blocked or "quarantined"
        source_ok = valid_source(row.get("id"))
        field, caller = self._assess(row, remember=source_ok and not blocked)

        # Contradictions take precedence over freshness, missing IDs and binding
        # conflicts. Check *every* matching family, even when none may promote.
        matches = self._routes(query)
        rejected = False
        for entry, _ in matches:
            if field is None or not _check(entry["plan"], row, self.policy):
                self._retire(entry)
                rejected = True
        if rejected:
            return "rejected"
        if blocked:
            return blocked
        if field is None or not source_ok:
            return "unsupported"
        if not self.veto.isdisjoint(_masks(query)):
            return "quarantined"
        if len(matches) > 1:
            return "ambiguous"
        if matches:
            # The full template fixed the slot before this trace arrived, and
            # _check verified the exact bound input, chain and current policy.
            entry, value = matches[0]
            if _fingerprint(value) in entry["seen"] or _fingerprint(row["id"]) in entry["source"]:
                return "not_fresh"
            if entry["active"]:
                return "verified"
            entry["active"] = True
            return "promoted"

        if caller is None:
            return "disagreed" if select and self.decide is not None else "observed"
        if bindings is not None and bindings != {caller.key: caller.value}:
            return "conflict"
        # Normal mining and its shadow checks cannot be skipped by a selector.
        event = self._learn(row, field)
        if select and event == "observed" and (entry := self._suggest(query)):
            return self._validate_suggestion(entry, row, caller)
        return event

    def _learn(self, row, field):
        for previous in reversed(self.history):
            if _field(previous) != field:
                continue
            pair = [previous, row]
            drafts = mine(pair, set(self.tools))
            if len(drafts) != 1 or len(drafts[0]["patterns"]) != 1:
                continue
            plan = drafts[0]
            shape = _shape(next(iter(plan["patterns"])))
            if shape in self.veto:
                return "quarantined"
            if not all(_check(plan, r, self.policy) for r in pair):
                self.veto.add(shape)
                return "rejected"
            return self._stage(plan, pair)
        self.history.append(row)
        return "observed"

    def _stage(self, draft, pair):
        plan = draft
        if self.teacher:
            try:
                plan = optimize(draft, self.teacher)
            except Exception:  # noqa: BLE001 - malformed/failed teacher cannot suppress agent output
                return "teacher_error"
        rx = Runtime([draft], {}).routes[0][0]
        seen = [_fingerprint(rx.fullmatch(r["input"])[1]) for r in pair]
        source = [_fingerprint(r["id"]) for r in pair]
        known = {_shape(p) for e in self.entries for p in e["plan"]["patterns"]}
        family = _digest(draft)
        for pattern, field in plan["patterns"].items():
            if _shape(pattern) not in known | self.veto:
                self.entries.append(
                    {
                        "plan": {**plan, "patterns": {pattern: field}},
                        "active": False,
                        "family": family,
                        "source": source,
                        "seen": seen,
                    }
                )
        return "candidate"

    def _suggest(self, query):
        if not self.decide:
            return None
        distinct = {
            e["family"]: e for e in self.entries if e["active"] and e["plan"].get("description")
        }
        if not distinct:
            return None
        candidates = {f"plan{i}": e for i, e in enumerate(distinct.values())}
        options = {k: e["plan"]["description"] for k, e in candidates.items()}
        options["none"] = "Request is not completely covered."
        try:
            answer = self.decide(query, options)
            if isinstance(answer, str):
                label = answer
            else:
                label, score = answer
                if type(score) not in (int, float) or not 0.9 <= score <= 1:
                    return None
            return candidates.get(label)
        except Exception:  # noqa: BLE001 - an optional router cannot interrupt the host
            return None

    def _validate_suggestion(self, entry, row, caller):
        # Never use the proposed tool index or argument key to read the trace.
        plan = entry["plan"]
        proposed = {**plan, "patterns": {caller.pattern: plan["outputs"][0]}}
        if not _check(proposed, row, self.policy):
            self.veto.add(_shape(caller.pattern))
            return "disagreed"
        if (
            _fingerprint(row["id"]) in entry["source"]
            or _fingerprint(caller.value) in entry["seen"]
        ):
            return "not_fresh"
        self.entries.append({**entry, "plan": proposed})
        return "confirmed_new"
