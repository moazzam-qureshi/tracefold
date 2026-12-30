![Tracefold — A JIT compiler for AI agents](docs/tracefold.png)

**Turn successful Codex and Claude Code traces into searchable tools your agents can run on fresh data.**

Let a large model work out the steps once. A smaller model can then call the same tool without having to figure out which API to query next or how to wire the results together.

[Run the demo](#run-the-demo) · [Install](#install) · [Codex](docs/codex.md) · [Claude Code](examples/relay/) · [Security](SECURITY.md) · [MIT](LICENSE)

## Can a 1.7B model reuse a Codex run?

Two fixes merged into `astral-sh/uv`. Which merge commits made it into the release on PyPI?

[![Codex checks a uv PR. Local Qwen3-1.7B chooses the saved check for a different PR. Code verifies the answer.](docs/did-it-ship.gif)](https://raw.githubusercontent.com/moazzam-qureshi/tracefold/main/docs/did-it-ship.mp4)

**Codex worked out the steps** for [#24005](https://github.com/astral-sh/uv/pull/24005). It looked up the version on PyPI, fetched the PR merge commit, resolved the release tag and compared the two commits on GitHub. The `0.14.0` tag was 17 commits ahead. The merge was in.

Codex nominated those calls. A separate Codex session proposed a tool that takes a repo, package and PR number. Tracefold validated it against the trace and registered it locally.

**Local Qwen3-1.7B got [#24198](https://github.com/astral-sh/uv/pull/24198).** Same question in two fresh sessions, no tool name in the prompt:

| Tools available to Qwen | What Qwen did |
| --- | --- |
| Original tools | Passed the PR number `24198` as a release tag. The adapter rejected the call. |
| Same tools plus the saved check | Chose the check with `astral-sh/uv`, `24198`, `uv`. One call ran four fresh reads. The release tag was **98 commits behind** the merge. |

Qwen got the evidence but still said “yes.” The demo computes the answer from GitHub’s `behind_by` field instead: **no**. For a version-only question, Qwen skipped the saved check and called PyPI directly.

[Watch the video](https://raw.githubusercontent.com/moazzam-qureshi/tracefold/main/docs/did-it-ship.mp4) · [Inspect the model calls and failures](examples/shipped/qwen.json) · [Run with local Qwen](examples/shipped/#run-local-qwen)

## Run the demo

On Linux with [uv](https://docs.astral.sh/uv/):

```sh
git clone https://github.com/moazzam-qureshi/tracefold.git
cd tracefold
sh demo.sh
```

The default demo replays recorded Codex and Qwen choices against public snapshots. You don't need a model login or API key. Dependency installation may need network access. The demo doesn't grant access to your project.

For a [local Qwen example](examples/decline/), run `sh demo.sh decline`. For the [MCP SDK and revocation check](examples/relay/), run `sh demo.sh ci`.

## Install

Install the CLI on Linux. Use the [GitHub release](https://github.com/moazzam-qureshi/tracefold/releases/tag/v0.1.0), not similarly named packages on npm or PyPI.

```sh
uv tool install --python 3.12 https://github.com/moazzam-qureshi/tracefold/releases/download/v0.1.0/tracefold_local-0.1.0-py3-none-any.whl
tracefold --help
```

The [skill](skills/tracefold/SKILL.md) teaches your agent how to use the CLI. Run the command for your client in your project root (Node.js 22.20+):

```sh
npx skills add moazzam-qureshi/tracefold --skill tracefold -a codex -y
# Or for Claude Code:
npx skills add moazzam-qureshi/tracefold --skill tracefold -a claude-code -y
```

Start a new session and ask: *Use the tracefold skill to help me connect this project's MCP server. Show me which reads you need before I grant access.*

## Save your first tool

1. Review the [local stdio server](examples/relay/README.md#use-a-project-with-an-existing-server) in `.mcp.json`. `tracefold inspect SERVER` starts that executable. Grant only trusted reads with `tracefold init --allow SERVER.READ`, repeating `--allow` as needed. This permits **all valid arguments** unless you [restrict records](examples/relay/README.md#limit-a-read-to-particular-records).
2. Run `tracefold codex` for one task with your signed-in Codex CLI, or `tracefold launch` for Claude Code. The agent can nominate a successful procedure worth repeating. Tracefold only sees calls through its relay.
3. Run `tracefold pending`, then `tracefold review KEY`. Inspect the values before sending them to any provider.
4. Run `tracefold compile KEY --provider codex` or `tracefold compile KEY` for Claude Opus. You review the proposed tool before Tracefold validates and registers it. A match on one trace doesn't prove correctness for all inputs.
5. Start a fresh session. Give it a different input and check which tool it chose. `tracefold revoke` stops future reads.

## Find the right tool

Tracefold stores approved tools in a local LanceDB registry. By default the relay offers granted reads and up to three recent saved tools. Your agents can search for others with `search_tools` and run a match with `call_saved`.

```sh
tracefold search 'merged PR' --mode fts
tracefold setup-search  # One-time download of the pinned BGE encoder (~35 MB)
tracefold search 'Which fixes made it into the release?' --mode hybrid
```

Full-text search works without the encoder. With it, vector and hybrid search run locally.

**Optional:** `tracefold codex --jev` narrows the initial menu for one task. Tracefold shortlists up to seven candidates locally, including up to three saved tools. You review the task and tool summaries before a single TypeSafe Jev scoring request. Search can recover omitted reads. The ranking changes visibility, never permissions. See [Codex setup and data flow](docs/codex.md). Live providers may charge for use.

## Build on what your agents already know

A new task can combine saved tools with other approved reads. When the relay offers `finish` → `compose`, the agent can propose the combination for review. Tracefold checks dependencies under the same grant on every run. Compositions allow up to four tool levels and 32 underlying reads. They don't support loops, JavaScript, model decisions or export.

To transfer a standalone read program, export it from a persistent project where you registered it:

```sh
tracefold export compare_merged_pr_to_latest_pypi_release check.json
```

Review the file for sensitive text before sharing. It carries the program and schema fingerprints, not your grant, trace or prior result. In a project with compatible, independently granted reads, the recipient supplies an `inputs.json` such as `{"repo":"astral-sh/uv","package":"uv","number":"24198"}` and runs:

```sh
tracefold import check.json --inputs inputs.json
```

They review the program before running real reads and check the result before saving it. JavaScript and model decisions stay local to the originating project.

[Security and privacy](SECURITY.md) · [Evidence and limitations](docs/evidence.md) · [Releases](https://github.com/moazzam-qureshi/tracefold/releases)
