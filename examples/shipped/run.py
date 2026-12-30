"""Did it ship? Replay Codex → Qwen3-1.7B or run your own local receiver."""

import argparse
import asyncio
import json
import os
import subprocess
import sys
import tempfile
from contextlib import asynccontextmanager, closing
from http.client import HTTPConnection, HTTPException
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


def menu_for(tools):
    return [
        dict(
            type="function",
            function=dict(name=t.name, description=t.description, parameters=t.inputSchema),
        )
        for t in tools
        if t.name != "finish"
    ]


def infer(settings, messages, tools):
    # Opt-in, fixed loopback destination. No proxies, redirects, or inherited credentials.
    data = json.dumps(dict(settings, messages=messages, tools=tools)).encode()
    with closing(HTTPConnection("127.0.0.1", 18849, timeout=150)) as conn:
        conn.request("POST", "/v1/chat/completions", data, {"Content-Type": "application/json"})
        reply = conn.getresponse()
        if reply.status != 200:
            raise RuntimeError(f"Local llama-server: HTTP {reply.status}")
        return json.loads(reply.read(262144))["choices"][0]["message"]


async def choose(client, evidence, arm, live):
    trial = evidence["original"][arm]
    tools = menu_for((await client.list_tools()).tools)
    expected = evidence["tools"][:-1] if arm == "raw" else evidence["tools"]
    assert same(tools, expected)
    if live:
        messages = [
            dict(role="system", content=evidence["original"]["system"]),
            dict(role="user", content=trial["prompt"]),
        ]
        try:
            response = infer(evidence["settings"], messages, tools)
        except (OSError, ValueError, KeyError, TypeError, IndexError, HTTPException) as exc:
            raise RuntimeError("Check the local llama-server on 127.0.0.1:18849.") from exc
    else:
        response = trial["messages"][0]
    calls = response.get("tool_calls") or []
    if len(calls) != 1 or calls[0]["function"]["name"] not in {
        t["function"]["name"] for t in tools
    }:
        raise RuntimeError("Expected a single available tool. No scripted fallback.")
    choice = calls[0]
    fn = choice["function"]
    args = json.loads(fn["arguments"])
    print("  Qwen chose", fn["name"], ascii(args), flush=True)
    result = await client.call_tool(fn["name"], args)
    if result.isError:
        print("  Rejected by the adapter. No result.")
        return fn["name"], args, None
    value = json.loads(result.content[0].text)
    if not live:
        received = trial["messages"][1]
        assert received["role"] == "tool" and received["tool_call_id"] == choice["id"]
        assert same(json.loads(received["content"]), value)
    await call(client, "finish", {"decision": "skip"})
    return fn["name"], args, value


async def replay(home, refresh, live):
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
    evidence = json.loads((HERE / "qwen.json").read_text())
    trials = evidence["original"]
    assert trials["raw"]["prompt"] == trials["offered"]["prompt"] == trials["task"]
    print("Codex → Qwen3-1.7B | Recorded Codex trace | real Tracefold execution")
    if live:
        print("Local model choices |", "live public reads" if refresh else "recorded reads")
    else:
        print("Recorded sources and Qwen choices | no inference")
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
    print("\n2. Qwen with the original tools:", trials["task"])
    reads.write_text(json.dumps(trials["offered"]["reads"]))
    if live and refresh:
        (folder / "refresh").touch()
    async with session(params) as client:
        first, args, value = await choose(client, evidence, "raw", live)
        if not live:
            assert (
                first == "web__tag_commit"
                and args == {"repo": "astral-sh/uv", "tag": "24198"}
                and value is None
            )
            print('  tag_commit(tag="24198"): the PR number is not a release tag.')
        elif value is not None:
            print("  First lookup returned:", ascii(value))
    register(project, pending["pending"], plan)
    assert same(registry(project).get(name)["tool"], plan)
    print(f"\n3. Validated against the Codex trace.\n   Registered: {name}")
    for _, _, tool, bindings in plan["program"][:-1]:
        links = [
            f"{key} = {value}" for key, value in bindings.items() if not value.startswith("args.")
        ]
        if links:
            print(f"   {tool.removeprefix('web__')}: {', '.join(links)}")

    print("\n4. Same question, original tools plus the saved check")

    def history():
        return [json.loads(row) for row in audit.read_text().splitlines()]

    start = len(history())
    if not live:
        assert same(history(), capture)
    async with session(params) as client:
        selected, args, answer = await choose(client, evidence, "offered", live)
    if selected != name or not same(args, reuse["args"]) or answer is None:
        raise RuntimeError(
            "No verified transfer: the model did not use the saved check as recorded."
        )
    inside = history()[start:]
    assert same([s["read"] for s in inside], [s["read"] for s in capture])
    release, pull, tag, comparison = inside
    assert release["args"] == {"package": args["package"]}
    assert pull["args"] == {"repo": args["repo"], "number": args["number"]}
    assert tag["args"] == {"repo": args["repo"], "tag": release["result"]["version"]}
    assert comparison["args"] == dict(
        repo=args["repo"], base=pull["result"]["merge_sha"], head=tag["result"]["sha"]
    )
    assert same(
        answer,
        dict(
            version=release["result"]["version"],
            merge_sha=pull["result"]["merge_sha"],
            release_sha=tag["result"]["sha"],
            **comparison["result"],
        ),
    )
    if not (live and refresh):
        assert same(inside, trials["offered"]["reads"]) and same(answer, reuse["result"])
    print(f"  1 saved call, {len(inside)} source reads:")
    for step in inside:
        show_read(step)
    print("  The demo computes the verdict from Git history, not model prose:")
    after = verdict(args["number"], answer)
    if not live:
        assert before and not after
        prose = trials["offered"]["messages"][2]["content"]
        assert prose.startswith("Yes,")
        print(f"  Qwen's recorded reply (wrong verdict): {prose}")
    print("\n5. Narrow control:", trials["version"]["prompt"])
    start = len(history())
    async with session(params) as client:
        chosen, args, value = await choose(client, evidence, "version", live)
    if chosen != "web__pypi_latest" or args != {"package": "uv"} or value is None:
        raise RuntimeError("Model did not take the narrow path.")
    assert same(history()[start:], [dict(read=chosen, args=args, result=value)])
    print("  version only: web__pypi_latest →", value["version"])
    print("PASS: checked tool selection and underlying reads; verdict rendered by code.")
    if refresh and not live:
        print("\n6. Live public sources, recorded call (no inference)", flush=True)
        (folder / "refresh").touch()
        async with session(params) as client:
            latest = await call(client, name, reuse["args"])
            await call(client, "finish", {"decision": "skip"})
        assert [x["read"] for x in history()[start + 1 :]] == [x["read"] for x in inside]
        verdict(reuse["args"]["number"], latest)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument(
        "--refresh", action="store_true", help="also check #24198 against PyPI and GitHub now"
    )
    parser.add_argument(
        "--qwen",
        action="store_true",
        help="fresh first choices via llama-server on 127.0.0.1:18849; no model paraphrase",
    )
    options = parser.parse_args()
    if not __debug__:
        raise SystemExit("Run without -O to keep replay checks enabled.")
    with tempfile.TemporaryDirectory() as root:
        asyncio.run(replay(Path(root).resolve(), options.refresh, options.qwen))
