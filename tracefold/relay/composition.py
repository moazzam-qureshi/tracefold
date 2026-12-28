"""Resolve straight-line saved reads against one grant; never inherit authority."""

from ..workflows._contract import require
from ..workflows._program import prepare
from ..workflows._store import digest

CONTROL = {"finish", "search_tools", "call_saved", "pure_js"}
MAX_LEVELS = 4
MAX_READS = 32


def linear(record):
    steps = record["tool"]["program"]
    return (
        record["pin"] is None
        and steps[-1][0] == "return"
        and all(s[0] == "read" for s in steps[:-1])
    )


def reads(record):
    require(linear(record))
    return [s[2] for s in record["tool"]["program"][:-1]]


def resolve(index, bindings, dependencies, calls, root=None):
    """Check every reachable approval before I/O, counting shared subtrees per use.

    At nomination the root is the actual observed sequence, not a program yet.
    Only descendants are returned. The caller validates the root separately.
    """
    granted = index.p.grant["tools"]
    cached = {}
    plans = {}
    remaining = MAX_READS

    def walk(api, pins, names, path):
        nonlocal remaining
        require(len(path) <= MAX_LEVELS and set(names) == set(api))
        require(type(pins) is dict and set(api) - set(granted) == set(pins))
        for name in names:
            if name in granted:
                remaining -= 1
                require(remaining >= 0)
                continue
            require(name not in path and name not in CONTROL)
            if name not in cached:
                child = index.get(name)
                cached[name] = child
                plans[name] = prepare(child["tool"], child["bindings"], None)
            child = cached[name]
            require(pins[name] == digest(child))
            require(api[name] == sorted(child["tool"]["parameters"]["required"]))
            walk(child["bindings"], child.get("dependencies", {}), reads(child), (*path, name))

    walk(bindings, dependencies, calls, (root,))
    return plans


def children(index, record):
    if "dependencies" not in record:
        return {}
    return resolve(
        index, record["bindings"], record["dependencies"], reads(record), record["tool"]["name"]
    )
