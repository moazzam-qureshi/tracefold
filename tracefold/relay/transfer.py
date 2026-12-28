"""Portable read programs. Never import an executable environment or its authority."""

from ..workflows._contract import require, snapshot
from ..workflows._program import execute, prepare
from ..workflows._store import digest
from .catalog import schema
from .engine import CONTROL, exclusive, registry, schema_args, validate
from .records import authorized_read, check_trace

FORMAT = "tracefold.read.v1"


def _contract(p, api):
    p.check()
    tools = p.grant["tools"]
    require(type(api) is dict and 1 <= len(api) <= 32 and api.keys() <= tools.keys())
    hashes = {}
    for key, fields in api.items():
        info = tools[key]["tool"]
        rule = info["inputSchema"]
        require(type(fields) is list and fields == sorted(set(fields)))
        require(set(rule.get("required", [])) <= set(fields))
        if rule.get("additionalProperties") is False:
            require(set(fields) <= rule.get("properties", {}).keys())
        hashes[key] = digest([info["name"], rule, info.get("outputSchema")])
    return hashes


def export_tool(p, name):
    entry = registry(p).get(name)
    require(entry["pin"] is None and "dependencies" not in entry)
    api = entry["bindings"]
    plan = prepare(entry["tool"], api, None)
    body = dict(format=FORMAT, tool=plan.tool, bindings=api, schemas=_contract(p, api))
    return dict(body, checksum=digest(body))


def inspect_tool(p, package, args):
    body = snapshot(package, public=True)
    require(
        type(body) is dict and set(body) == {"format", "tool", "bindings", "schemas", "checksum"}
    )
    checksum = body.pop("checksum")
    require(body["format"] == FORMAT and checksum == digest(body))
    api = body["bindings"]
    require(body["schemas"] == _contract(p, api))
    plan = prepare(body["tool"], api, None)
    name = plan.tool["name"]
    require(name not in CONTROL | set(p.grant["tools"]) and not registry(p).exists(name))
    schema_args(plan.tool["parameters"], args)
    return plan, api


def import_tool(p, package, args, read, confirm):
    plan, api = inspect_tool(p, package, args)
    events = []

    def fetch(name, values):
        require(schema(p.grant["tools"][name]["tool"]["inputSchema"]).is_valid(values))
        result = authorized_read(p, read, name, values)
        events.append(dict(read=name, args=values, result=result))
        return result

    answer = execute(plan, args, fetch, None)
    require(2 <= len(events) <= 32 and {e["read"] for e in events} == set(api))
    packet = dict(inputs=args, answer=answer, bindings=api, trace=events)
    check_trace(p, packet)
    record = validate(p, packet, plan.tool)
    confirm(answer)
    with exclusive(p):
        registry(p).add(record)
