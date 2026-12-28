"""Finite, owner-defined record grants. No inferred IDs, wildcards, or partial results."""

from ..workflows._contract import encode, require, snapshot
from .config import same


def _scalar(value):
    return value is None or type(value) in (str, bool, int)


def _check(rule):
    if type(rule) is dict:
        for field in rule.values():
            _check(field)
    elif type(rule) is list:
        require(len(rule) >= 2)
        if rule[0] == "each":
            require(len(rule) == 2)
            _check(rule[1])
        else:
            require(rule[0] == "one" and len(rule) <= 257 and all(map(_scalar, rule[1:])))
    else:
        require(_scalar(rule))


def _matches(rule, value):
    if type(rule) is dict:
        return (
            type(value) is dict
            and value.keys() == rule.keys()
            and all(_matches(sub, value[k]) for k, sub in rule.items())
        )
    if type(rule) is list:
        if rule[0] == "each":
            return type(value) is list and all(_matches(rule[1], v) for v in value)
        return _scalar(value) and any(type(value) is type(x) and value == x for x in rule[1:])
    return type(value) is type(rule) and value == rule


def check_records(records, tools):
    from .catalog import schema

    records = snapshot(records, 245760)
    require(type(records) is dict and bool(records) and records.keys() == tools.keys())
    for name, cases in records.items():
        require(type(cases) is list and 0 < len(cases) <= 256)
        validator = schema(tools[name]["tool"]["inputSchema"])
        seen = set()
        for case in cases:
            require(type(case) is dict and set(case) == {"args", "result"})
            args, rule = case["args"], case["result"]
            require(type(args) is dict and validator.is_valid(args))
            # No wildcard or range arguments. Only a single policy per exact tuple.
            require(all(type(v) is str for v in args.values()))
            key = tuple(sorted(args.items()))
            require(key not in seen)
            seen.add(key)
            require(type(rule) is dict or (type(rule) is list and rule[:1] == ["each"]))
            _check(rule)


def allowed_result(project, name, args):
    require(name in project.grant["tools"])
    opts = project.grant["options"]
    if "records" not in opts:
        return None
    (case,) = [c for c in opts["records"][name] if same(args, c["args"])]
    return case["result"]


def check_result(rule, value):
    if rule is not None:
        require(_matches(rule, value))
    return value


def authorized_read(project, read, name, args):
    project.check()
    args = snapshot(args, public=True)
    rule = allowed_result(project, name, args)
    value = snapshot(read(name, args), public=True)
    project.check()
    return check_result(rule, value)


def _leaves(value):
    if type(value) is dict:
        for child in value.values():
            yield from _leaves(child)
    elif type(value) is list:
        for child in value:
            yield from _leaves(child)
    else:
        yield encode(value)


def check_trace(project, packet, resolved=()):
    if "records" not in project.grant["options"]:
        return
    inputs, results = set(), set()
    for event in packet["trace"]:
        if "read" in event:
            # A resolved saved call is a projection of already checked reads.
            # Never accept a packet marker in place of a primitive's policy.
            if event["read"] in resolved:
                require(event["read"] not in project.grant["tools"])
            else:
                rule = allowed_result(project, event["read"], event["args"])
                check_result(rule, event["result"])
            inputs.update(_leaves(event["args"]))
        results.update(_leaves(event["result"]))
    require(set(_leaves(packet["inputs"])) <= inputs)
    require(set(_leaves(packet["answer"])) <= results)
