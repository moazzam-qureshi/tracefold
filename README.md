![Tracefold — A JIT compiler for AI agents](docs/tracefold.png)

**Turn successful agent traces into searchable tools your agents can run again.**

> Why was order ORD-482 declined? What should the customer do?

The first time, your agent needs the payment ID to find the latest attempt, the attempt ID to get the bank code, and the code to look up the fix. Each result goes back to the model before it can pick the next call.

Tracefold turns that trace into **`explain_decline(order)`**. Next time, the agent can choose one tool. The tool still reads all four records. It just doesn't need a model between them.

<img src="docs/agent-replay.gif" width="900" alt="An agent makes four dependent calls. Their arguments become references in one workflow. The same agent picks it in a fresh session and answers in 15.02 seconds instead of 37.36.">

**37.36s → 15.02s** in this local replay. Same answer, five model turns down to two. Building and checking the workflow took 6.26s once. When the customer tried again, the same tool returned a different answer.

[Watch the MP4](https://raw.githubusercontent.com/moazzam-qureshi/tracefold/main/docs/agent-replay.mp4) · [Run the demo](#quickstart) · [See the measurements](examples/decline/) · [Install](#install) · [How it works](#how-it-works) · [Search and share](#search-and-share) · [MIT](LICENSE)

## Quickstart

On Linux with [uv](https://docs.astral.sh/uv/):

```sh
git clone https://github.com/moazzam-qureshi/tracefold.git
cd tracefold
sh demo.sh
```

This reruns the tools on synthetic records, using [recorded model decisions and times](examples/decline/recording.json). No API key needed. [Use a local model](examples/decline/#run-live) to measure it yourself. This example used Qwen3 1.7B on CPU without prompt caching, with a constrained local compiler in place of Opus. It’s one task, not a general speed estimate.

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

1. **Solve the problem.** Your agent calls the tools you granted it. The skill helps it decide whether the successful work is worth saving.
2. **Compile the useful part.** You review the nominated trace. In the Claude Code flow, approved traces go to Opus to propose a workflow. For instance, `bank_code("ATT-03")` becomes `bank_code(step2.attempt)`. Tracefold checks the calls, arguments and final answer against the trace before saving the tool.
3. **Use it when it fits.** Your agents can find the workflow and call it with a new order ID. They can still use the original tools. If you ask for just the payment ID, there's no reason to read the bank response.

### Where does the reasoning go?

Code handles the predictable parts: passing values between tools, walking lists and selecting fields. When a step needs judgment, a program can use a [TypeSafe Jev](examples/relay/README.md) decision between reads. It chooses from a fixed set of labels or defers. The agent handles the rest of the task.

## Search and share

Tracefold stores approved programs and their descriptions in a local **LanceDB** registry. Claude sees three recent tools at startup. It can search the rest with `search_tools` and run a match with `call_saved`.

`tracefold setup-search` downloads and verifies [BGE-small-en-v1.5](https://huggingface.co/Xenova/bge-small-en-v1.5) once. Search then combines keywords and meaning locally. Skip the download and you still get full-text search. You can try either from the project directory:

```sh
tracefold search 'declined order' --mode fts
tracefold search 'Why did checkout fail?' --mode vector
tracefold search 'Why did the bank decline my payment?' --mode hybrid
```

**Take the procedure to another project.** In a persistent project with `explain_decline` registered, review and export it:

```sh
tracefold export explain_decline decline.json
```

Give your teammate just that file. In their own initialized project with matching reads, they supply an order ID in `inputs.json` (for example `{"order":"ORD-482"}`) and run:

```sh
tracefold import decline.json --inputs inputs.json
```

The recipient reviews the program, approves a test on their own data and checks the result before saving it. The file contains the program, descriptions, bindings and schema fingerprints. Review the text for private details. No trace, prior result or grant is attached. Only read programs travel in this alpha, not JavaScript or model decisions.

## Let your agents build on saved tools

Who’s on call for an incident? One saved tool maps the incident to its owning squad. Another checks the squad’s rotation. Once your agent uses both successfully, it can propose a single `incident_primary(incident)` tool. The next agent can choose it without knowing how your team organizes its rosters.

On relays that offer `finish` → `compose`, review and compile the proposal as usual. The trace shows each saved call and its result, not its internal steps. Tracefold checks the original approvals and reads current records every time. The tool itself makes no model calls.

This is available **from source on main**, not in the v0.1.0a2 download. In a separate environment, run `uv tool install .` from this checkout. Compositions stay within one grant. They support straight-line reads up to four tool levels and 32 underlying reads, without loops, JavaScript, model decisions or exporting the composition.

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