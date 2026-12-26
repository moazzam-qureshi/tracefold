"""A deterministic fast path for trusted, side-effect-free read tools only."""

import re
from collections.abc import Callable
from copy import deepcopy
from dataclasses import dataclass
from inspect import iscoroutinefunction, isgeneratorfunction

from .mine import IDENT, valid_text


@dataclass(frozen=True)
class ReplayPolicy:
    """Host assertion, not a classifier. Certify the exact projection on these reads.

    ``allows(query, field, steps)`` must be pure and synchronous. Only literal
    True authorizes an answer. Reads must enforce permissions independently.
    Change revision when semantics change; never reuse a permission scope.
    """

    scope: str
    revision: str
    allows: Callable

    def __post_init__(self):
        if not valid_text(self.scope) or not valid_text(self.revision):
            raise ValueError("nonempty scope and policy revision required")
        if not callable(self.allows) or any(
            iscoroutinefunction(fn) or isgeneratorfunction(fn)
            for fn in (self.allows, self.allows.__call__)
        ):
            raise ValueError("synchronous eligibility predicate required")


@dataclass(frozen=True)
class Result:
    path: str
    value: object
    reason: str
    calls: int


class Runtime:
    def __init__(self, plans, tools, fallback=None, *, policy=None, decide=None, threshold=0.9):
        self.policy = policy if type(policy) is ReplayPolicy else None
        if not 0 < threshold <= 1:
            raise ValueError("bad threshold")
        self.threshold = threshold
        self.decide = decide
        self.semantic = {}

        self.tools = dict(tools)
        self.fallback = fallback
        self.routes = []
        for i, plan in enumerate(plans):
            if plan.get("description") and len(plan["outputs"]) == 1:
                self.semantic[f"plan{i}"] = plan
            for pattern, field in plan["patterns"].items():
                prefix, rest = pattern.split("{")
                key, suffix = rest.split("}")
                rx = re.compile(re.escape(prefix) + f"({IDENT})" + re.escape(suffix))
                self.routes.append((rx, key, plan, field))

    def run(self, query, *, bindings=None):
        matches = [
            (key, m[1], plan, field)
            for rx, key, plan, field in self.routes
            if (m := rx.fullmatch(query))
        ]
        if not matches and self.policy and self.decide and self.semantic and bindings:
            return self._select(query, bindings)
        if len(matches) != 1:
            return self._miss(query, "ambiguous" if matches else "uncovered", 0)
        key, value, plan, field = matches[0]
        if bindings is not None and bindings != {key: value}:
            return self._miss(query, "binding_conflict", 0)
        return self._read(query, key, value, plan, field, "exact")

    def _select(self, query, bindings):
        # Only the host can supply semantic route arguments. The model picks a label.
        options = {k: p["description"] for k, p in self.semantic.items()}
        options["none"] = "Different intent, extra request, multiple targets or not fully covered."
        try:
            label, score = self.decide(query, options)
            if (
                type(score) not in (int, float)
                or not self.threshold <= score <= 1
                or label not in self.semantic
            ):
                raise ValueError("abstain")
            plan = self.semantic[label]
            (key,) = [
                v[6:] for c in plan["calls"] for v in c["args"].values() if v.startswith("input.")
            ]
            value = bindings[key]
            token = r"(?<![A-Za-z0-9_-])" + re.escape(value) + r"(?![A-Za-z0-9_-])"
            if (
                len(bindings) != 1
                or not re.fullmatch(IDENT, value)
                or len(re.findall(token, query)) != 1
            ):
                raise ValueError("ambiguous binding")
        except Exception:  # noqa: BLE001 - extension errors deoptimize; never suppress fallback errors
            return self._miss(query, "abstain", 0)
        return self._read(query, key, value, plan, plan["outputs"][0], "semantic")

    def _miss(self, query, reason, count):
        # Presence, not truthiness: a provided callable may be falsey. Called
        # exactly once; its exceptions propagate unchanged.
        value = None if self.fallback is None else self.fallback(query)
        return Result("fallback", value, reason, count)

    def _read(self, query, key, value, plan, field, reason):
        if self.policy is None:
            return self._miss(query, "uncertified", 0)
        steps = []
        results = {"input": {key: value}}
        count = 0
        if any(c["tool"] not in self.tools for c in plan["calls"]):
            return self._miss(query, "unbound", count)
        try:
            for i, call in enumerate(plan["calls"]):
                args = {}
                for name, ref in call["args"].items():
                    node, prop = ref.split(".")
                    arg = results[node][prop]
                    if not valid_text(arg):
                        raise ValueError("bad binding")
                    args[name] = arg
                count += 1
                row = self.tools[call["tool"]](**args)
                if type(row) is not dict:
                    raise TypeError("bad row")
                row = deepcopy(row)
                steps.append({"name": call["tool"], "input": args, "output": row})
                results[str(i)] = row
            answer = results[str(len(plan["calls"]) - 1)][field]
            if not valid_text(answer):
                raise ValueError("bad answer")
            permitted = self.policy.allows(query, field, tuple(steps)) is True
        except Exception:  # noqa: BLE001 - extension errors deoptimize; never suppress fallback errors
            return self._miss(query, "read_failed", count)
        if not permitted:
            return self._miss(query, "ineligible", count)
        return Result("compiled", answer, reason, count)
