"""Bounded path VM; one optional isolated function. No authority bindings."""

import re
from collections.abc import Callable
from dataclasses import dataclass

from ..typed_choice import PRIVATE, lower
from ._contract import ident, parameters, require, snapshot, text

LANGUAGE = """Use ASCII identifiers beginning with a letter, then letters, digits or _, max 63.
parameters is an object JSON Schema as in read_api: 0-6 required string properties in
required order, optional descriptions <=200 characters, no extras. program is an array
of up to 24 instructions starting with read. Bind each variable once; args, records,
session are reserved. Top-level error is reserved for refusal. Use only these forms:
["read",dest,primitive,{arg:ref,...}] (all arguments, exactly as declared)
["each",var,ref,[instructions...]] (list in order, lexical scope, depth <=3)
["emit",{key:ref,...}] (append scalar fields to records)
["return",{key:ref,...}] (exactly once, last at top level; 1-8 fields as for emit).
A ref is a string: args.property for a declared input, an earlier variable with optional
.field or .0 list paths, or records for the whole emitted list in return. No literals.
Use every parameter. Host binds authority. Abort on any error or over 32 reads, 64 rows,
512 executed instructions or 64 KiB per value. Inputs are nonblank strings <=512 chars.
"""


def _description(value):
    require(text(value, 300) and value.isprintable())
    for label in ("Use only:", "Returns:", "Not for:"):
        require(value.count(label) == 1)
    sections = re.fullmatch(r"Use only: (.+) Returns: (.+) Not for: (.+)", value)
    require(sections is not None and all(any(c.isalnum() for c in s) for s in sections.groups()))


def _validate(steps, api, params, pure=None):
    bound = {"args", "records", "session"}
    used = set()
    count = 0
    origins = {}
    transform = []

    def ref(path, scope):
        require(text(path, 200))
        root, *parts = path.split(".")
        if root == "args":
            require(len(parts) == 1 and parts[0] in params)
            used.add(parts[0])
        else:
            require(
                root in scope
                and all(ident(p) or re.fullmatch(r"0|[1-9][0-9]{0,2}", p) for p in parts)
            )

    def bind(name, scope):
        require(ident(name) and name not in bound)
        bound.add(name)
        scope.add(name)

    def block(body, scope, depth):
        nonlocal count
        require(type(body) is list and bool(body) and depth <= 3)
        for i, step in enumerate(body):
            count += 1
            require(count <= 24 and type(step) is list and bool(step))
            last = depth == 0 and i == len(body) - 1
            require((step[0] == "return") == last)
            match step:
                case ["read", dest, name, dict() as args]:
                    require(name in api and set(args) == set(api[name]))
                    for path in args.values():
                        ref(path, scope)
                    bind(dest, scope)
                    origins[dest] = name
                case ["pure", dest, src, impl]:
                    require(
                        depth == 0
                        and pure is not None
                        and not transform
                        and src in scope
                        and origins[src] in pure.fields
                    )
                    require(impl == "capture" or (type(impl) is dict and set(impl) == {"source"}))
                    transform.append((origins[src], impl))
                    bind(dest, scope)
                case ["each", var, path, inner]:
                    ref(path, scope)
                    local = scope.copy()
                    bind(var, local)
                    block(inner, local, depth + 1)
                case ["return" | "emit", dict() as fields]:
                    require(not last or "error" not in fields)
                    require(1 <= len(fields) <= 8 and all(ident(k) for k in fields))
                    for path in fields.values():
                        if not (last and path == "records"):
                            ref(path, scope)
                case _:
                    raise ValueError("unsupported instruction")

    block(steps, set(), 0)
    require(steps[0][0] == "read" and used == set(params))
    return transform


@dataclass
class Plan:
    tool: dict
    pin: str | dict | None = None
    choose: Callable | None = None


def prepare(raw, api, choice, pure=None, events=(), stored=None):
    tool = snapshot(raw, 16384, public=True)
    require(type(tool) is dict and set(tool) == {"name", "description", "parameters", "program"})
    require(tool["name"] not in api)
    _description(tool["description"])
    params = parameters(tool)
    steps = tool["program"]
    if choice is not None and any(s and s[0] == "decide" for s in steps):
        require(not any("compute" in e for e in events))
        # The raw tree was checked for the reserved name *before* lowering. Validate
        # bindings on the lowered shape but never add that primitive to dispatch.
        lowered, choose = lower(steps, choice.policy)
        _validate(lowered, api | {PRIVATE: ["state"]}, params)
        return Plan(tool, choice.pin(api), choose)
    transform = _validate(steps, api, params, pure)
    if transform:
        ((name, impl),) = transform
        calls = [e for e in events if "compute" in e]
        if impl == "capture":
            if stored is None:
                (event,) = calls
                require(event["args"]["input_read"] == name)
                source = event["args"]["source"]
                require(event["pin"] == pure.pin(name, source))
            else:
                source = stored["pin"]["source"]
        else:
            require(not calls)
            source = impl["source"]
        return Plan(tool, pure.pin(name, source))
    require(not any("compute" in e for e in events))
    return Plan(tool)


def execute(plan, args, fetch, predict, compute=None):
    records = []
    reads = work = 0

    def get(path, env):
        if path == "records":
            return records
        root, *parts = path.split(".")
        value = env[root]
        for key in parts:
            if type(value) is list and key.isdecimal():
                value = value[int(key)]
            else:
                require(type(value) is dict)
                value = value[key]
        return value

    def run(block, env):
        nonlocal reads, work
        for step in block:
            work += 1
            require(work <= 512)
            match step:
                case ["pure", dest, src, _]:
                    env[dest] = compute(plan.pin, get(src, env))
                case ["decide", dest, path, _, _]:
                    env[dest] = plan.choose(get(path, env), predict)
                case ["read", dest, name, bindings]:
                    reads += 1
                    require(reads <= 32)
                    env[dest] = fetch(name, {k: get(v, env) for k, v in bindings.items()})
                case ["each", var, path, body]:
                    values = get(path, env)
                    require(type(values) is list)
                    for value in values:
                        run(body, env | {var: value})
                case [op, fields]:
                    row = {k: get(v, env) for k, v in fields.items()}
                    if op == "return":
                        return snapshot(row)
                    require(
                        len(records) < 64 and all(type(v) not in (dict, list) for v in row.values())
                    )
                    records.append(row)

    return run(plan.tool["program"], {"args": args})
