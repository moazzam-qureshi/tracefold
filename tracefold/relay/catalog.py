"""Bind only selected read declarations. MCP hints are not an authorization system."""

import json
import re
from contextlib import ExitStack, contextmanager

from jsonschema import Draft202012Validator
from referencing import Registry

from ..workflows._contract import ident, require, snapshot, text
from .config import parse, same
from .records import allowed_result, check_result


def schema(rule):
    require(type(rule) is dict and rule.get("type") == "object")
    # No network resolution, including nested remote schemas.
    Draft202012Validator.check_schema(rule)
    return Draft202012Validator(rule, registry=Registry())


def catalog(servers, allow, unmarked=()):
    out = {}
    for key in allow:
        host, name = key.split(".", 1)
        (tool,) = [t for t in servers[host] if t["name"] == name]
        alias = re.sub("[^A-Za-z0-9_]", "_", host + "__" + name)
        require(ident(alias) and alias not in out)
        hints = tool.get("annotations", {})
        require(
            hints.get("readOnlyHint") is True or (key in unmarked and "readOnlyHint" not in hints)
        )
        require(hints.get("destructiveHint", False) is False)
        schema(tool["inputSchema"])
        if "outputSchema" in tool:
            schema(tool["outputSchema"])
        out[alias] = snapshot(dict(server=host, tool=tool), public=True)
    return out


def result(info, reply):
    require(type(reply) is dict and reply.get("isError", False) is False)
    if "structuredContent" in reply:
        value = reply["structuredContent"]
        require(type(value) is dict)
    else:
        (item,) = reply["content"]
        require(item["type"] == "text" and text(item["text"], 65536))
        try:
            value = parse(item["text"])
        except json.JSONDecodeError:
            value = {"text": item["text"]}
    if "outputSchema" in info:
        require(schema(info["outputSchema"]).is_valid(value))
    require(type(value) in (dict, list) and not (type(value) is dict and "error" in value))
    return snapshot(value, public=True)


@contextmanager
def connect(folder, servers, check):
    from .stdio import Client

    with ExitStack() as stack:
        clients = {}
        for host, conf in servers.items():
            check()
            clients[host] = stack.enter_context(Client(conf["argv"], cwd=str(folder)))
        yield clients


def discover(clients, allow, options):
    return catalog(
        {name: c.list_tools() for name, c in clients.items()}, allow, options.get("unmarked", [])
    )


class Sources:
    def __init__(self, project, clients):
        self.p = project
        self.clients = clients
        self.g = project.grant
        self.tools = self.g["tools"]
        self.check()

    def check(self):
        self.p.check()
        require(same(discover(self.clients, self.g["allow"], self.g["options"]), self.tools))
        self.p.check()

    def read(self, name, args):
        entry = self.tools[name]
        host = entry["server"]
        tool = entry["tool"]
        require(schema(tool["inputSchema"]).is_valid(snapshot(args, public=True)))
        self.check()
        rule = allowed_result(self.p, name, args)
        reply = self.clients[host].call(tool["name"], args)
        self.p.check()
        return check_result(rule, result(tool, reply))
