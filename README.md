# Tracefold

Turn a successful sequence of read-only MCP calls into a tool you can use again. The tool fetches current data each time.

![Tracefold demo: the same tool follows a changed build and stops when access is revoked](docs/replay.gif)

Suppose you ask which release is in CI. The agent looks up the selected build, takes its ID and checks its status. Tomorrow you want the same lookup, but yesterday’s build ID is exactly the wrong thing to remember.

Tracefold saves the dependency between those reads. One call to `current_release()` still makes **two fresh reads**. The agent can use the original tools instead.

## Run the demo

On Linux with [uv](https://docs.astral.sh/uv/), from the repository root:

```sh
sh demo.sh
```

The first run downloads Python dependencies. It starts a disposable project and a real local MCP server. It needs no model account. The script supplies a small reviewable program in place of a live compiler response. It checks the original trace, restarts the relay, changes the selected build and revokes access during the last session.

| Source state | Same saved tool |
| --- | --- |
| Build `b1` selected | `r14` · passed |
| Build `b2` selected | `r15` · pending |
| Grant revoked | Both the saved tool and ordinary reads stop |

See the [server](examples/relay/projects.py), [fixture and assertions](examples/relay/check.py) and [input data](examples/relay/builds.json). The demo checks the mechanism. It does not measure a model’s ability to learn or select the tool.

## Use it with Claude Code

[Follow the setup guide](examples/relay/README.md) to install from this checkout, inspect a local stdio server and choose the reads you trust. **Do not install by bare package name.** This project is distributed from this repository.

1. `tracefold init` grants selected reads and installs a project skill. `tracefold launch` starts a restricted Claude Code session. It does not scrape previous conversations.
2. The agent can nominate a successful trace. You review the packet before `tracefold compile` sends it to Claude Opus. A second review covers the resulting program. Tracefold checks it against the captured reads and answer before registration.
3. The next session can call the saved operation, search for it, or use ordinary tools. Each read checks the current grant. A failure returns control to the caller.

A program can follow structured fields, iterate a bounded list and return a projection. Optional TypeSafe Jev support puts a fixed-choice decision between two reads, with explicit disclosure approval and a refusal path. The choice cannot grant access. See the [program interpreter](tracefold/workflows/_program.py) and [decision boundary](tracefold/relay/decision.py).

## What to trust

This experimental release targets trusted local servers. By default a named read grant covers **every valid argument**. For a finite set of records, [specify exact request and response rules](examples/relay/README.md#limit-a-read-to-particular-records). A bad parent result then stops before the next lookup. Tracefold cannot replace your server’s access controls.

The live compiler and optional Jev path can send data to third parties and can incur costs. Use synthetic data first. Read [security and data handling](SECURITY.md) before granting tools.

## Evidence and limits

The offline checks cover capture, replay, restarts, scope and revocation. A real Claude Code client could see the saved tool in a clean profile. We have **not** verified autonomous compilation through the current Team client followed by live Jev reuse on this release. Earlier experiments used different builds. In one matched AgentDojo Travel comparison the baseline and the reuse arm each made 48 model calls. No workflow was saved. We make no general speed or cost claim. [What we measured](docs/evidence.md).

Run the included tests after installing the project:

```sh
python -m unittest discover -s tests -v
```

Optional local embedding and Docker tests need their own prerequisites. See [the test notes](docs/evidence.md#reproducing-the-checks). Contributions should include a case where reuse is correct and a nearby case where it must stop.
