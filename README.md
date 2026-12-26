![Tracefold — A JIT compiler for AI agents](docs/tracefold.png)

**Your agent solved it once. Why make it figure out the same steps tomorrow?**

Tracefold is a JIT compiler for AI agents. It turns successful execution traces into **searchable tools**. The next time a task comes up, Claude Code can find the tool and run it on fresh data instead of working out which calls to make, in what order, and how to connect their results.

You can also give the tool to another project. It learns the procedure without needing your original conversation, your credentials or your access to the data.

[Install](#install) · [Watch the 34s demo](docs/replay.gif) · [Run it locally](#quickstart) · [How it works](#how-it-works) · [Search and share](#search-and-share) · [MIT](LICENSE)

## Install

From the root of your project, install the **Tracefold skill** for Claude Code:

```sh
npx skills add moazzam-qureshi/tracefold --skill tracefold -a claude-code -y
```

Start a new Claude Code session and ask:

> /tracefold Help me set up the CLI for this project. Show me which reads you need before I grant access.

The [skill](skills/tracefold/SKILL.md) teaches Claude how to set up and use the CLI. The **CLI** runs the tools, records the work you choose to save and validates new tools. You approve access and decide what leaves your machine.

<details>
<summary>Install the CLI yourself instead of asking Claude</summary>

On Linux with [uv](https://docs.astral.sh/uv/), install the official wheel:

```sh
uv tool install --python 3.12 https://github.com/moazzam-qureshi/tracefold/releases/download/v0.1.0a2/tracefold_local-0.1.0a2-py3-none-any.whl
tracefold --help
tracefold setup-search  # One-time BGE download (~35 MB) for local hybrid search
```

Make sure uv’s tool directory is on your PATH. Use the linked wheel rather than similarly named packages on npm or PyPI. The skill installer needs Node.js 22.20 or newer. [Connect a trusted local server](examples/relay/README.md#use-a-project-with-an-existing-server).

</details>

## How it works

Say you ask Claude to investigate a failed deployment. Part of that job is finding out which release is in CI and whether it passed. That same lookup comes up in release notes, incident reports and morning standups.

**The first time**, Claude finds the selected build and checks its status. The project skill helps it decide whether that part of the task is worth saving.

**At review**, you inspect the successful run. If you approve, Opus writes a program that takes the build ID from the first result and uses it in the second lookup. Tracefold checks the calls, arguments and answer before registering `current_release()`.

**Next session**, Claude can call `current_release()` in the middle of a different task. When `b2` replaces `b1`, the tool follows the new ID. Claude makes one call and the server still gets two fresh reads.

<picture>
  <source media="(max-width: 600px)" srcset="docs/calls-mobile.png">
  <img src="docs/calls.png" alt="First run: current_build and build_status return r14 passed. Next session: current_release returns r15 pending.">
</picture>

The agent can still use the original tools. If you ask about *last week’s* build, `current_release()` is the wrong choice.

### Where does the reasoning go?

Code handles the predictable parts: passing values between tools, walking lists and selecting fields. When a step needs judgment, a program can use a [TypeSafe Jev](examples/relay/README.md) decision between reads. It chooses from a fixed set of labels or defers. The agent handles the rest of the task.

## Search and share

Tracefold stores approved programs and their descriptions in a local **LanceDB** registry. Claude sees three recent tools at startup. It can search the rest with `search_tools` and run a match with `call_saved`.

`tracefold setup-search` downloads and verifies [BGE-small-en-v1.5](https://huggingface.co/Xenova/bge-small-en-v1.5) once. Search then combines keywords and meaning locally. Skip the download and you still get full-text search. You can try either from the project directory:

```sh
tracefold search 'selected build' --mode fts
tracefold search 'Did the latest deployment pass CI?' --mode vector
tracefold search 'Did the latest deployment pass CI?' --mode hybrid
```

**Take the procedure to another project.** Say a teammate wants the same release check against their CI server. Once `current_release` is registered, review and export it:

```sh
tracefold export current_release release.json
```

Give them just that file. In their own initialized project, with matching read names and schemas, they supply local inputs (`{}` for this tool) and run:

```sh
tracefold import release.json --inputs inputs.json
```

The recipient reviews the program, approves a test on their own data and checks the result before saving it. The file contains the program, descriptions, bindings and schema fingerprints. Review the text for private details. No trace, prior result or grant is attached. Only read programs travel in this alpha, not JavaScript or model decisions.

## Quickstart

Try the local example on Linux with [uv](https://docs.astral.sh/uv/). No Claude account or API key required.

```sh
git clone https://github.com/moazzam-qureshi/tracefold.git
cd tracefold
sh demo.sh
```

Expect `r14 · passed`, then `r15 · pending`, then a blocked read after access is revoked. This demo uses a [fixed program](examples/relay/check.py) instead of a live model. It tests execution on fresh data, not whether an agent chooses to save or reuse the tool.

## Use it in your project

The current alpha supports Claude Code and trusted local stdio MCP servers. The setup skill guides the agent through the commands below. The owner controls permissions and export approvals.

| Stage | What happens |
| --- | --- |
| Connect | Review the executable in `.mcp.json` before `tracefold inspect SERVER` starts it. `tracefold init --allow SERVER.READ` grants a read and installs the in-session `tracefold-judgment` skill. |
| Solve | `tracefold launch` opens a restricted Claude Code session. Claude can propose a repeatable read-only task after it succeeds. |
| Review | `tracefold pending` lists proposals. `tracefold review KEY` shows the exact data locally. |
| Compile | `tracefold compile KEY` asks before sending the trace to Opus and again before validating and registering the proposed tool. |
| Reuse | Run `tracefold launch` again. Search the registry or call a recent tool directly. `tracefold revoke` stops future reads. |

A grant permits all valid arguments unless you [restrict it to specific records](examples/relay/README.md#limit-a-read-to-particular-records). Live compilation and optional Jev decisions can send data to external providers and incur charges.

[Setup guide](examples/relay/README.md) · [Security and privacy](SECURITY.md) · [Evidence and limitations](docs/evidence.md) · [Releases](https://github.com/moazzam-qureshi/tracefold/releases)
