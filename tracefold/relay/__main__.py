"""Owner controls are only on the CLI, never on the agent's tool menu."""

import argparse
import json
import os
import shutil
import sys
from pathlib import Path

from ..workflows._contract import require
from .catalog import connect, discover
from .config import Project, binding, parse, raw, server_name, server_spec, target
from .engine import register, review


def arguments():
    parser = argparse.ArgumentParser(
        prog="tracefold", description="Find and run tools compiled from successful agent traces."
    )
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser(
        "inspect", help="Start only named trusted local servers and list their tools"
    ).add_argument("servers", nargs="+")
    init = sub.add_parser(
        "init",
        help="Grant trusted read-only tools; without a records policy ALL valid arguments are allowed",
    )
    init.add_argument("--allow", action="append", required=True, metavar="SERVER.TOOL")
    init.add_argument(
        "--unmarked",
        action="append",
        default=[],
        help="Explicitly trust a listed read when readOnlyHint is missing",
    )
    init.add_argument(
        "--options", type=Path, help="Optional records, numerical, choice or search grants"
    )
    server = sub.add_parser("serve")
    server.add_argument("--project", required=True, type=Path)
    server.add_argument("--menu", help=argparse.SUPPRESS)
    server.add_argument("--grant-scope", help=argparse.SUPPRESS)
    codex = sub.add_parser("codex", help="Ask Codex one question using granted MCP tools")
    codex.add_argument("--jev", action="store_true", help="Review and rank tools with TypeSafe Jev")
    for cmd in ["pending", "launch", "revoke", "approve-jev"]:
        sub.add_parser(cmd)
    sub.add_parser(
        "setup-search", help="Download and verify the local BGE encoder from Hugging Face (~35 MB)"
    )
    search = sub.add_parser(
        "search", help="Look up approved tools in this project without executing them"
    )
    search.add_argument("query")
    search.add_argument("--mode", choices=("auto", "fts", "vector", "hybrid"), default="auto")
    export = sub.add_parser("export", help="Review and write one portable read program")
    export.add_argument("name")
    export.add_argument("file", type=Path)
    load = sub.add_parser(
        "import", help="Review, run on local data and approve a portable read program"
    )
    load.add_argument("file", type=Path)
    load.add_argument("--inputs", required=True, type=Path, help="Local JSON argument object")
    sub.add_parser("review").add_argument("key")
    comp = sub.add_parser(
        "compile",
        help="Review, compile with Opus or Codex, validate and approve registration",
    )
    comp.add_argument("key")
    comp.add_argument("--provider", choices=("claude", "codex"), default="claude")
    comp.add_argument(
        "--subscription",
        choices=("personal", "team"),
        default="personal",
        help="Use a signed-in personal plan (default), or confirm a Team identity for this export only.",
    )
    comp.add_argument("--claude", default=shutil.which("claude"))
    return parser.parse_args()


def show(obj):
    print(json.dumps(obj, indent=2, ensure_ascii=True, allow_nan=False))


def confirm(prompt):
    require(sys.stdin.isatty() and sys.stdout.isatty())
    require(input(prompt + " Type yes to continue: ") == "yes")


def dispatch(args):
    folder = Path.cwd().resolve()
    if args.cmd == "inspect":
        info = parse(raw(folder / ".mcp.json", False))["mcpServers"]
        servers = {server_name(n): server_spec(info[n], folder) for n in args.servers}
        with connect(folder, servers, lambda: None) as clients:
            for name, c in clients.items():
                declarations = c.list_tools()
                for t in declarations:
                    require(target(name + "." + t["name"], info) == name)
                show(
                    [
                        {
                            "tool": name + "." + t["name"],
                            "annotations": t.get("annotations", {}),
                            "inputSchema": t["inputSchema"],
                        }
                        for t in declarations
                    ]
                )
        return
    if args.cmd == "setup-search":
        from .models import setup

        show({"encoder": str(setup()), "search": "hybrid on next query"})
        return
    p = Project(folder)
    if args.cmd == "init":
        opts = parse(raw(args.options, False)) if args.options else {}
        require(
            not set(opts) - {"numeric", "choice", "bge", "records"}
            and set(args.unmarked) <= set(args.allow)
        )
        opts["unmarked"] = args.unmarked
        servers = binding(folder, args.allow)

        def current():
            require(binding(folder, args.allow) == servers)

        with connect(folder, servers, current) as clients:
            tools = discover(clients, args.allow, opts)
        current()
        p.install(args.allow, opts, tools)
        info = {
            "granted": list(tools),
            "scope": "restricted-records" if "records" in opts else "all-valid-arguments",
            "config": str(p.state / "client.json"),
            "next": "tracefold launch",
        }
        if "choice" in opts:
            from .engine import choice_dir

            info["jev_key_path"] = str(choice_dir(p) / "jev.key")
        show(info)
    elif args.cmd == "search":
        from .engine import available, declaration, registry
        from .models import managed

        p.check()
        require(bool(args.query.strip()))
        mode = args.mode
        if mode != "fts":
            encoder_path = p.grant["options"].get("bge") or managed()
            if mode == "auto":
                mode = "hybrid" if encoder_path else "fts"
            elif not encoder_path:
                print("Run tracefold setup-search first.", file=sys.stderr)
                raise ValueError("Missing encoder")
        show(
            {
                "mode": mode,
                "tools": [declaration(r) for r in available(registry(p), args.query, mode)],
            }
        )
    elif args.cmd == "export":
        from .transfer import export_tool

        pkg = export_tool(p, args.name)
        show(pkg)
        confirm("Review all text and identifiers for sensitive values. Write this exact file?")
        p.check()
        with args.file.open("xb") as f:
            f.write(json.dumps(pkg, indent=2, ensure_ascii=True).encode())
        print("Exported. Share only with a trusted recipient.")
    elif args.cmd == "import":
        from .catalog import Sources
        from .transfer import import_tool, inspect_tool

        pkg = parse(raw(args.file, False))
        inputs = parse(raw(args.inputs, False))
        inspect_tool(p, pkg, inputs)
        show({"untrusted_package": pkg, "local_inputs": inputs})
        confirm("Verify the source and data flow. Run these reads on this project now?")

        def approve_result(answer):
            show({"local_result": answer})
            confirm("Is this the expected result? Approve this tool for this project?")

        with connect(folder, p.grant["servers"], p.check) as clients:
            import_tool(p, pkg, inputs, Sources(p, clients).read, approve_result)
        print("Registered locally. Start a new session or use search_tools.")
    elif args.cmd == "revoke":
        require(p.grant is not None)
        os.rename(p.path, p.state / ("revoked-" + os.urandom(16).hex()))
        print("Revoked. No saved tool is callable under this grant.")
    elif args.cmd == "serve":
        from .bridge import serve

        require(folder == args.project.resolve(strict=True))
        serve(p, args.menu, args.grant_scope)
    elif args.cmd == "codex":
        from .codex import launch

        p.check()
        launch(p, use_jev=args.jev)
    elif args.cmd == "launch":
        p.check()
        claude = shutil.which("claude")
        require(claude is not None and Path(claude).is_absolute())
        config = p.state / "client.json"
        require(parse(raw(config)) == p.client())
        os.execv(
            claude,
            [
                claude,
                "--tools",
                "Skill",
                "--setting-sources",
                "project",
                "--strict-mcp-config",
                "--mcp-config",
                str(config),
            ],
        )
    elif args.cmd == "pending":
        p.check()
        for path in sorted(p.state.glob("pending-*.json")):
            key = path.stem[8:]
            try:
                review(p, key)
            except ValueError:
                continue
            print(key)
    elif args.cmd == "review":
        show(review(p, args.key))
    elif args.cmd == "approve-jev":
        from .decision import approve, pending
        from .engine import choice_dir, exclusive

        state = choice_dir(p)
        request = pending(state)
        require(request is not None and request["spec"] == p.grant["options"]["choice"])
        show(request)
        confirm("Allow this exact request to TypeSafe Jev once?")
        with exclusive(p):
            require(request == pending(state))
            show(approve(state, **request))
    elif args.cmd == "compile":
        from .teacher import TeacherError, compile_tool

        if args.provider == "codex":
            require(args.subscription == "personal")
        provider = "Codex" if args.provider == "codex" else "Claude Opus"
        packet = review(p, args.key)
        show(packet)
        confirm(
            f"Verify successful source operation. Send this exact trace (including values) to {provider}?"
        )
        require(packet == review(p, args.key))

        def confirm_team(account, organization):
            print("Local Team identity (not sent in the packet):", ascii(account), organization)
            confirm(
                "Use this Team account for this export only? Verify permission and that paid overage is disabled."
            )
            p.check()
            require(packet == review(p, args.key))
            return True

        try:
            if args.provider == "codex":
                from .codex import propose

                candidate = propose(packet)
            else:
                candidate = compile_tool(
                    packet,
                    claude=args.claude,
                    team_consent=confirm_team if args.subscription == "team" else None,
                )
        except TeacherError as exc:
            if str(exc) == "auth":
                print(
                    "Check the first-party sign-in and subscription. Team requires --subscription team. API credentials are not supported.",
                    file=sys.stderr,
                )
            raise
        if candidate is None:
            print("Compiler declined. No registration.")
            return
        show(candidate)
        p.check()
        confirm(
            "Check scope, exclusions, data flow and any arithmetic. Validate locally and register this exact tool?"
        )
        register(p, args.key, candidate)
        print("Registered. Start another session with tracefold codex or tracefold launch.")


def main():
    os.umask(0o077)
    args = arguments()
    try:
        dispatch(args)
    except Exception as exc:  # noqa: BLE001 - filter upstream or private data
        print(
            f"Refused {args.cmd} ({type(exc).__name__}); check the grant, schemas, provider and permissions.",
            file=sys.stderr,
        )
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
