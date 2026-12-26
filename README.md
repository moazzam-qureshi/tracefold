![Tracefold — Workflow compiler for Claude Code](docs/tracefold.png)

**Turn a Claude Code workflow into a single MCP tool.**

In your editor, *Extract Function* turns a block of code into a function you can call again. Tracefold does the same for the tool calls behind a task Claude just finished.

[Quickstart](#quickstart) · [Claude Code setup](examples/relay/README.md#use-a-project-with-an-existing-server) · [Watch the 34s demo](docs/replay.gif) · [Releases](https://github.com/moazzam-qureshi/tracefold/releases) · [MIT](LICENSE)

## “Did the latest build pass?”

The first time you ask, Claude looks up the current build, takes its ID and passes it to the status tool. Save that workflow as `current_release()` and the next session can do it in one call.

<picture>
  <source media="(max-width: 600px)" srcset="docs/calls-mobile.png">
  <img src="docs/calls.png" alt="First run: current_build and build_status return r14 passed. Next session: current_release returns r15 pending.">
</picture>

The saved tool looks up the ID every time. When the build changes from `b1` to `b2`, it checks `b2`. **One call from Claude, two fresh reads from your server.**

## Quickstart

Run the example on Linux with [uv](https://docs.astral.sh/uv/). No Claude account or API key required.

```sh
git clone https://github.com/moazzam-qureshi/tracefold.git
cd tracefold
sh demo.sh
```

The demo starts a local MCP server, switches builds between sessions, then revokes access. You'll see `r14 · passed`, then `r15 · pending`, then a blocked read. It uses a [fixed program](examples/relay/check.py) instead of calling a model. The first run downloads dependencies.

## Why not just write a skill?

A skill can tell Claude which steps to take. A saved tool **executes** them. If a workflow always starts with “find the current record, then fetch its details,” you can give Claude that whole operation without writing a custom MCP server.

For a one-off question, keep using the original tools. They'll still be there when you need them. Asking about *last week's* build, for example, shouldn't trigger `current_release()`.

## Use it with your own tools

Tracefold works with trusted, local stdio MCP servers in your project's `.mcp.json`. It leaves that file alone.

1. **Run a task.** Choose the read-only tools to allow, then start a restricted session with `tracefold launch`. Claude can suggest saving a workflow after it succeeds.
2. **Review the run.** Use `tracefold pending` to find the workflow and `tracefold review KEY` to inspect the calls, inputs and results.
3. **Compile it.** With your approval, `tracefold compile KEY` sends that example to Claude Opus. You review the proposed program. Tracefold checks it against the original calls and answer before adding the tool to your project.

[Connect your first MCP server →](examples/relay/README.md#use-a-project-with-an-existing-server)

**Before you connect:** This is an alpha. Allowing a tool permits all valid arguments unless you [restrict it to specific records](examples/relay/README.md#limit-a-read-to-particular-records). Run `tracefold revoke` to stop future reads. Live compilation and optional Jev decisions can send data to external providers and incur charges.

[Security and privacy](SECURITY.md) · [What we've tested](docs/evidence.md) · [Run the tests](docs/evidence.md#reproducing-the-checks)
