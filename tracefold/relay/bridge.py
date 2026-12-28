"""One serial stdio session. No file, command, credential or approval tools."""

import sys

from ..workflows._contract import encode, require
from .catalog import Sources, connect
from .config import LIMIT, parse
from .engine import Session

VERSIONS = ("2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05")


def send(rid, result=None, error=None):
    out = dict(jsonrpc="2.0", id=rid)
    if error is not None:
        out["error"] = dict(code=error, message="Unsupported or invalid request")
    else:
        out["result"] = result
    sys.stdout.buffer.write(encode(out) + b"\n")
    sys.stdout.buffer.flush()


def wire(session):
    phase = "start"
    while True:
        line = sys.stdin.buffer.readline(LIMIT + 1)
        if not line:
            return
        require(len(line) <= LIMIT and line.endswith(b"\n"))
        request = parse(line)
        require(request.get("jsonrpc") == "2.0")
        rid = request.get("id")
        method = request["method"]
        params = request.get("params", {})
        if "id" not in request:
            if method == "notifications/initialized":
                require(phase == "init")
                phase = "ready"
            continue
        require(type(rid) in (str, int) and type(params) is dict)
        if method == "ping":
            send(rid, {})
        elif phase == "start" and method == "initialize":
            v = params["protocolVersion"]
            send(
                rid,
                dict(
                    protocolVersion=v if v in VERSIONS else VERSIONS[0],
                    capabilities={"tools": {}},
                    serverInfo={"name": "tracefold", "version": "0.1.0"},
                    instructions="Use tracefold-judgment before tasks. Saved tools are optional. Close each task with finish; skip anything sensitive or already covered. Use compose only for new repeatable combinations of saved and further reads.",
                ),
            )
            phase = "init"
        elif phase == "ready" and method == "tools/list":
            send(rid, {"tools": session.menu()})
        elif phase == "ready" and method == "tools/call":
            try:
                value = session.call(params["name"], params.get("arguments", {}))
                send(
                    rid,
                    dict(content=[dict(type="text", text=encode(value).decode())], isError=False),
                )
            except Exception:  # noqa: BLE001 - never echo private upstream failures
                send(
                    rid,
                    dict(
                        content=[
                            dict(
                                type="text",
                                text="Unavailable; use authorized ordinary reads or clarify.",
                            )
                        ],
                        isError=True,
                    ),
                )
        else:
            send(rid, error=-32601)


def serve(project, menu=None, grant_scope=None):
    from ..workflows._store import digest

    project.check()
    # The client may have been authorized before revocation and re-initialization.
    if grant_scope is not None:
        require(grant_scope == digest(project.grant))
    if menu is not None:
        require(parse(menu)["scope"] == digest(project.grant))
    with connect(project.folder, project.grant["servers"], project.check) as clients:
        sources = Sources(project, clients)
        if menu is None:
            wire(Session(project, sources.read))
        else:
            from .relevance import Filtered

            wire(Filtered(project, sources.read, menu))
