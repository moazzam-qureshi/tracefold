"""Exercise the installed CLI with a separate SDK client/server and a reviewed test plan.

No network service, actor inference, compiler inference or real account involved.
Run from a separate environment with the official mcp package installed.
"""

import asyncio
import json
import subprocess
import sys
import tempfile
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

SAMPLE = Path(__file__).resolve().parent
# The test supplies only the candidate that would normally come back from Opus.
# Validate it through the very same registration path against ACTUAL tool calls.
PLAN = {
    "name": "current_release",
    "description": "Use only: selected build release and status. Returns: release and status. Not for: historical builds or ID only.",
    "parameters": {
        "type": "object",
        "properties": {},
        "required": [],
        "additionalProperties": False,
    },
    "program": [
        ["read", "a", "ci__current_build", {}],
        ["read", "b", "ci__build_status", {"build": "a.build"}],
        ["return", {"release": "b.release", "status": "b.status"}],
    ],
}
REGISTER = """
import json,sys
from pathlib import Path
from tracefold.relay.config import Project
from tracefold.relay.engine import register
register(Project(Path.cwd()),*json.load(sys.stdin))
"""


async def exercise(home, launch):
    project = home / "a clean project"
    project.mkdir()
    data = project / "builds.json"
    data.write_bytes((SAMPLE / "builds.json").read_bytes())
    spec = {"command": sys.executable, "args": ["-I", "-B", str(SAMPLE / "projects.py")]}
    config = project / ".mcp.json"
    config.write_text(
        json.dumps({"mcpServers": {"ci": spec, "ignored": {"command": "/no/such/tool"}}})
    )
    original = config.read_bytes()
    env = {"HOME": str(home), "PATH": "/usr/bin:/bin"}

    def cli(*args, code=0):
        proc = subprocess.run(
            [launch, *args], cwd=project, env=env, capture_output=True, text=True, timeout=30
        )
        assert proc.returncode == code, (proc.returncode, proc.stdout, proc.stderr)
        return proc.stdout

    seen = json.loads(cli("inspect", "ci"))
    assert {t["tool"] for t in seen} == {"ci.current_build", "ci.build_status", "ci.deploy"}
    cli("init", "--allow", "ci.deploy", code=2)
    boot = json.loads(cli("init", "--allow", "ci.current_build", "--allow", "ci.build_status"))
    conf = json.loads(Path(boot["config"]).read_text())["mcpServers"]["tracefold"]
    assert (
        config.read_bytes() == original
        and (project / ".claude/skills/tracefold-judgment/SKILL.md").is_file()
    )
    print("Discovered:", [row["tool"] for row in seen], "Granted:", boot["granted"])

    async def session(stage):
        params = StdioServerParameters(**conf, cwd=project, env=env)
        async with stdio_client(params) as (r, w), ClientSession(r, w) as c:
            await c.initialize()
            names = {t.name for t in (await c.list_tools()).tools}
            assert "ci__deploy" not in names and "ci__current_build" in names

            async def call(n, a):
                reply = await c.call_tool(n, a)
                assert not reply.isError, (n, reply.content)
                return json.loads(reply.content[0].text)

            if stage == 0:
                assert "current_release" not in names
                a = await call("ci__current_build", {})
                b = await call("ci__build_status", a)
                assert b == {"status": "passed", "release": "r14"}
                rec = await call(
                    "finish",
                    {
                        "decision": "nominate",
                        "inputs": {},
                        "task": "Current build release and status, only for the selected build.",
                        "answer": b,
                    },
                )
                key = rec["pending"]
                assert cli("pending").splitlines() == [key]
                packet = json.loads(cli("review", key))
                assert packet["trace"] == [
                    {"read": "ci__current_build", "args": {}, "result": a},
                    {"read": "ci__build_status", "args": a, "result": b},
                ]
                print("Source calls:", packet["trace"])
                return key
            assert "current_release" in names
            direct = await call("current_release", {})
            print("New process", stage, "→ current_release:", direct)
            if stage == 1:
                assert direct == {"release": "r14", "status": "passed"}
            else:
                assert direct == {"release": "r15", "status": "pending"}
                found = await call("search_tools", {"query": "selected build release"})
                assert found["tools"][0]["name"] == "current_release"
                assert (
                    await call("call_saved", {"name": "current_release", "arguments": {}}) == direct
                )
                cli("revoke")
                assert (await c.call_tool("current_release", {})).isError
                assert (await c.call_tool("ci__current_build", {})).isError
                print("Revoked during session: saved and ordinary reads blocked.")

    key = await session(0)
    subprocess.run(
        [conf["command"], "-I", "-B", "-c", REGISTER],
        input=json.dumps([key, PLAN]),
        text=True,
        check=True,
        cwd=project,
        env=env,
        timeout=30,
    )
    assert not cli("pending").strip(), "registered item still pending"
    await session(1)
    values = json.loads(data.read_text())
    values["current"] = "b2"
    data.write_text(json.dumps(values))
    await session(2)
    assert original == config.read_bytes()
    print("PASS: independent SDK; reviewed plan fixture, no provider calls.")


if __name__ == "__main__":
    if not __debug__ or len(sys.argv) != 2:
        raise SystemExit("Run without -O: check.py /path/to/installed/tracefold")
    with tempfile.TemporaryDirectory() as root:
        asyncio.run(exercise(Path(root).resolve(), Path(sys.argv[1]).absolute()))
