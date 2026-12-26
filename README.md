![Tracefold — A JIT compiler for AI agents](docs/tracefold.png)

**What if your agent could build its own tools as it works?**

Tracefold gives Claude Code a way to learn from tasks it has already solved, without retraining. The agent picks out a procedure worth keeping. With your approval, Claude Opus compiles it into a program. Tracefold checks it against the original run and adds it to the agent’s toolbox for future sessions.

[Install](#install) · [Watch the 34s demo](docs/replay.gif) · [Run it locally](#quickstart) · [How it works](#how-it-works) · [MIT](LICENSE)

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
uv tool install --python 3.12 https://github.com/moazzam-qureshi/tracefold/releases/download/v0.1.0a1/tracefold_local-0.1.0a1-py3-none-any.whl
tracefold --help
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
| Reuse | Run `tracefold launch` again. The saved tool is available alongside the originals. `tracefold revoke` stops future reads. |

A grant permits all valid arguments unless you [restrict it to specific records](examples/relay/README.md#limit-a-read-to-particular-records). Live compilation and optional Jev decisions can send data to external providers and incur charges.

[Setup guide](examples/relay/README.md) · [Security and privacy](SECURITY.md) · [Evidence and limitations](docs/evidence.md) · [Releases](https://github.com/moazzam-qureshi/tracefold/releases)
