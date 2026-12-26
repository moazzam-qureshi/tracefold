"""Serial read-only workflows. Supply trusted callbacks; not a Python sandbox."""

from copy import deepcopy
from dataclasses import dataclass
from pathlib import Path

from ._choice import DECISION, JevCapability
from ._contract import COMPILER, JUDGMENT, parameters, require, snapshot, text
from ._program import LANGUAGE, execute, prepare
from ._store import Store


@dataclass(frozen=True)
class Scope:
    """Authenticated identity, tenant/permission boundary and host policy/API revision."""

    principal: str
    access: str
    revision: str

    def __post_init__(self):
        require(all(text(s) for s in (self.principal, self.access, self.revision)))


@dataclass
class Outcome:
    """Only answer goes to the user. Events are private authorized host reads."""

    answer: object
    events: list
    saved: str | None


class Host:
    """Bind one authenticated scope in a private, single-writer directory.

    session() returns the current Scope. reads lists function schemas; read(name,
    args) implements fresh primitives only. For primitives AND saved operations,
    allow(name, args) authorizes before dispatch, check(name, args, value) verifies
    all output including nested references before use. Do not log unverified data.
    success(trace) verifies completion. consent(packet) approves exact teacher input.
    validate(tool) must independently approve semantics, scope, data flow and all
    text for persistence and use, both before save and on every load. All gates
    require literal True. Never grant access based on a predicted label.
    """

    def __init__(
        self, *, store, session, reads, allow, read, check, success, consent, validate, choice=None
    ):
        require(all(callable(f) for f in (session, allow, read, check, success, consent, validate)))
        self._session = session
        self._scope = session()
        require(type(self._scope) is Scope)
        self._reads = snapshot(reads, public=True)
        require(type(reads) is list and 1 <= len(reads) <= 64)
        self._api = {}
        for item in self._reads:
            require(
                type(item) is dict and set(item) == {"type", "name", "description", "parameters"}
            )
            require(item["type"] == "function" and item["name"] not in self._api)
            self._api[item["name"]] = parameters(item)
        self._allow, self._read, self._check = allow, read, check
        self._success, self._consent, self._validate = success, consent, validate
        self._store = Store(Path(store), self._scope, self._reads)
        self._choice = choice
        if choice is not None:
            require(type(choice) is JevCapability)
            choice.contract(self._api)

    def _current(self):
        require(self._session() == self._scope)

    def _guard(self, callback, *args):
        self._current()
        require(callback(*deepcopy(args)))
        self._current()

    def _fetch(self, name, args, events):
        require(set(args) == set(self._api[name]) and all(text(v) for v in args.values()))
        self._guard(self._allow, name, args)
        value = snapshot(self._read(name, args.copy()))
        require(value is not None and not (type(value) is dict and "error" in value))
        self._guard(self._check, name, args, value)
        events.append(dict(read=name, args=args, result=deepcopy(value)))
        return value

    def _approve(self, raw, *, stored=None):
        plan = prepare(raw, self._api, self._choice)
        if stored is not None:
            require(set(stored) == {"tool", "pin"} and plan.pin == stored["pin"])
        self._guard(self._validate, plan.tool)
        return plan

    def _reload(self):
        try:
            self._current()
            items = self._store.load()
        except Exception:  # noqa: BLE001 - a bad store must not strand primitive reads
            return {}
        tools = {}
        for item in items:
            try:
                plan = self._approve(item["tool"], stored=item)
                tools[plan.tool["name"]] = plan
            except Exception:  # noqa: BLE001 - reject this optional tool
                continue
        try:
            self._current()  # a later approval may have invalidated earlier ones
        except Exception:  # noqa: BLE001 - never export stale registrations
            return {}
        return tools

    def run(self, request, agent, teacher=None):
        """agent(instructions, request, menu, call) returns {answer, workflow}.

        Pass instructions before the first turn. call(name, args) is serial and
        valid only inside this callback. teacher(packet) returns a single parsed
        tool object or None. Supplying no teacher disables learning, not reuse.
        """
        request = snapshot(request, 524288)
        events = []
        active, eligible = True, True
        tools = self._reload()
        menu = deepcopy(self._reads)
        for plan in tools.values():
            tool = plan.tool
            menu.append(
                dict(
                    type="function",
                    name=tool["name"],
                    description=tool["description"],
                    parameters=deepcopy(tool["parameters"]),
                )
            )

        def fetch(name, args):
            return self._fetch(name, args, events)

        def call(name, args):
            nonlocal eligible
            try:
                require(active and text(name) and type(args) is dict)
                args = snapshot(args)
                if name in self._api:
                    return fetch(name, args)
                eligible = False
                plan = tools[name]
                require(
                    set(args) == set(parameters(plan.tool)) and all(text(v) for v in args.values())
                )
                self._guard(self._allow, name, args)
                result = execute(plan, args, fetch, self._predict)
                self._guard(self._check, name, args, result)
                return result
            except Exception:  # noqa: BLE001 - never disclose backend errors
                eligible = False
                return {"error": "Unavailable; use ordinary reads or clarify."}

        try:
            final = agent(JUDGMENT, deepcopy(request), menu, call)
        finally:
            active = False
        outcome = Outcome(final["answer"], events, None)
        if eligible and teacher is not None and len(events) >= 2:
            try:
                outcome.saved = self._learn(request, final, events, teacher)
            except Exception:  # noqa: BLE001 - learning must never replace a completed answer
                pass
        return outcome

    def _predict(self, text, questions):
        result = self._choice.infer(text, questions, self._guard)
        self._current()
        return result

    def _learn(self, request, final, events, teacher):
        require(type(final) is dict and set(final) == {"answer", "workflow"})
        decision = snapshot(final["workflow"])
        require(type(decision) is dict and set(decision) == {"decision", "task"})
        require(decision["decision"] == "nominate" and text(decision["task"], 500))
        trace = snapshot([{"request": request}, *events, {"answer": final["answer"]}], 524288)
        self._guard(self._success, trace)
        packet = dict(
            instructions=COMPILER + LANGUAGE,
            goal=decision["task"],
            trace=trace,
            read_api=deepcopy(self._reads),
        )
        if self._choice is not None:
            packet["instructions"] += DECISION
            packet["choice"] = self._choice.contract(self._api)
        self._guard(self._consent, packet)
        raw = teacher(packet)
        if raw is not None:
            plan = self._approve(raw)
            self._store.add(dict(tool=plan.tool, pin=plan.pin))
            return plan.tool["name"]
