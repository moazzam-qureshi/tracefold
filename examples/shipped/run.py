"""Did it ship? Replay Codex's recorded choices through the installed Tracefold relay."""

import argparse
import asyncio
import json
import os
import subprocess
import sys
import tempfile
from contextlib import asynccontextmanager
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from tracefold.relay.config import Project, same
from tracefold.relay.engine import register, registry, review

HERE = Path(__file__).resolve().parent
CLI = Path(sys.executable).with_name("tracefold")


def init(folder, refresh):
    server = {"command": sys.executable, "args": ["-IB", str(HERE / "sources.py")]}
    if refresh:
        server["args"].append("--refresh")
    (folder / ".mcp.json").write_text(json.dumps({"mcpServers": {"web": server}}))
    flags = []
    for name in ("pypi_latest", "pull_request", "tag_commit", "compare"):
        flags.extend(["--allow", "web." + name])
    boot = json.loads(subprocess.check_output([CLI, "init", *flags], cwd=folder, timeout=60))
    spec = json.loads(Path(boot["config"]).read_text())["mcpServers"]["tracefold"]
    return StdioServerParameters(**spec, cwd=folder, env=dict(os.environ))


@asynccontextmanager
async def session(params):
    async with stdio_client(params) as (r, w), ClientSession(r, w) as client:
        await client.initialize()
        yield client


async def call(client, name, args):
    reply = await client.call_tool(name, args)
    if reply.isError:
        raise RuntimeError(f"{name} failed; cannot verify release ancestry")
    return json.loads(reply.content[0].text)


def show_read(step):
    tool = step["read"].removeprefix("web__")
    args = ", ".join(v[:7] if k in {"base", "head"} else v for k, v in step["args"].items())
    key = {
        "pypi_latest": "version",
        "pull_request": "merge_sha",
        "tag_commit": "sha",
        "compare": "status",
    }[tool]
    result = step["result"][key]
    print(f"  {tool}({args}) -> {result[:7] if key.endswith('sha') else result}")


def verdict(number, answer):
    contains = answer["status"] in {"ahead", "identical"}
    assert contains == (answer["behind_by"] == 0)
    label = "YES" if contains else "NO"
    print(f"  merge...tag: {answer['merge_sha'][:7]}...{answer['release_sha'][:7]}")
    print(
        f"  #{number}: {label} (uv {answer['version']}, "
        f"{answer['ahead_by']} ahead, {answer['behind_by']} behind)"
    )
    return contains


async def replay(home, refresh):
    os.environ.clear()
    os.environ.update(
        HOME=str(home), PATH=os.defpath, LANCEDB_DISABLE_TELEMETRY="true", HF_HUB_OFFLINE="1"
    )
    folder = home / "project"
    folder.mkdir()
    params = init(folder, refresh)
    project = Project(folder)
    record = json.loads((HERE / "recording.json").read_text())
    plan = json.loads((HERE / "approved.json").read_text())
    capture, finish, reuse = record["capture"], record["finish"], record["reuse"]
    name = plan["name"]
    reads = folder / "reads.json"
    audit = folder / "audit.jsonl"

    print("Did the release tag contain the PR merge?  astral-sh/uv")
    print("Recorded sources and Codex decisions | real Tracefold execution | no inference")
    print("\n1. Replay the original lookups")
    reads.write_text(json.dumps(capture))
    async with session(params) as client:
        assert name not in {tool.name for tool in (await client.list_tools()).tools}
        for step in capture:
            value = await call(client, step["read"], step["args"])
            assert same(value, step["result"])
            show_read(step)
        pending = await call(client, "finish", finish)

    packet = review(project, pending["pending"])
    assert same(packet["trace"], capture)
    before = verdict(packet["inputs"]["number"], packet["answer"])
    register(project, pending["pending"], plan)
    assert same(registry(project).get(name)["tool"], plan)
    print(f"\n2. Validated against the trace.\n   Registered: {name}")
    for _, _, tool, bindings in plan["program"][:-1]:
        links = [
            f"{key} = {value}" for key, value in bindings.items() if not value.startswith("args.")
        ]
        if links:
            print(f"   {tool.removeprefix('web__')}: {', '.join(links)}")

    print(f"\n3. New relay process, same tool, different PR: #{reuse['args']['number']}")
    reads.write_text(json.dumps(record["inside"]))

    async def invoke():
        async with session(params) as client:
            assert name == reuse["read"] and name in {
                t.name for t in (await client.list_tools()).tools
            }
            answer = await call(client, name, reuse["args"])
            await call(client, "finish", {"decision": "skip"})
            return answer

    answer = await invoke()

    events = [json.loads(row) for row in audit.read_text().splitlines()]
    assert same(events, capture + record["inside"])
    assert same(answer, reuse["result"])
    inside = events[len(capture) :]
    print(
        f"  1 saved call, {len(inside)} source reads: "
        + " -> ".join(step["read"].removeprefix("web__") for step in inside)
    )
    after = verdict(reuse["args"]["number"], answer)
    assert before and not after
    print("\nPASS: both traces and the six returned fields match the recording.")
    times = record["recorded_seconds"]
    print(
        f"Recorded Codex times for #{reuse['args']['number']}: {times['baseline']:.2f}s direct, {times['reuse']:.2f}s saved."
    )
    print(f"One pair, not a benchmark. Compilation ({times['compiler']:.2f}s) and review excluded.")

    if refresh:
        print("\n4. Live public sources: PyPI and GitHub (no inference)", flush=True)
        (folder / "refresh").touch()
        try:
            latest = await invoke()
        except* RuntimeError:
            raise SystemExit(
                "Public refresh failed. Check connectivity, tag format and API limits."
            ) from None
        live = [json.loads(row) for row in audit.read_text().splitlines()[len(events) :]]
        assert [x["read"] for x in live] == [x["read"] for x in inside]
        verdict(reuse["args"]["number"], latest)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument(
        "--refresh", action="store_true", help="also check #24198 against PyPI and GitHub now"
    )
    options = parser.parse_args()
    if not __debug__:
        raise SystemExit("Run without -O to keep replay checks enabled.")
    with tempfile.TemporaryDirectory() as root:
        asyncio.run(replay(Path(root).resolve(), options.refresh))
