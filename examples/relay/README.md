# Tracefold with Claude Code

Use existing, **trusted local stdio MCP servers**. Choose specific reads. Tracefold records calls made through its MCP server; it neither scrapes Claude logs nor rewrites `.mcp.json`. The agent can nominate a successful operation. After you review it, a separate Opus invocation proposes a bounded program. Approval and local validation are both required before another session can use it.

## Run the no-account check first

Linux, Python 3.11+ (tested on 3.12), `uv`. Start at this checkout's root. Install **from this directory** into a new environment; the similarly named public packages are unrelated. The first install downloads dependencies, not model weights.

```sh
uv venv --python 3.12 .venv-relay
uv pip install --python .venv-relay/bin/python .
export PATH="$PWD/.venv-relay/bin:$PATH"
uv run --no-project --python 3.12 --with mcp==1.30.0 python examples/relay/check.py "$(command -v tracefold)"
```

This starts the installed CLI, a separate MCP SDK client, and a standalone SDK server in a disposable project. It checks that `deploy` cannot be granted, performs two reads, nominates them and supplies a **reviewed test program** at the compiler boundary. It checks a new process sees `current_release`, changes only the selected build, and starts another process. Expect `r14 / passed`, then `r15 / pending`. Revoking must block both ordinary and saved reads on the still-open connection. This test makes no Claude or Jev call. It does not measure voluntary agent selection.

## Use a project with an existing server

Run from the root of a trusted disposable project. The example uses an existing `time` entry from `.mcp.json` (tested with the unmodified `mcp-server-time` 2026.12.25 executable); replace the names with your own. The command field must be an absolute executable path, for example:

```json
{"mcpServers":{"time":{"command":"/absolute/path/to/mcp-server-time","args":["--local-timezone","UTC"]}}}
```

1. Review the server executable and arguments yourself. `tracefold inspect time` **starts that server** and shows its tools. No discovery scan of other servers.
2. `tracefold init --allow time.convert_time` grants **all valid arguments** of this named read. Repeat `--allow server.tool` for other reads, including those on other servers. The command adds `.claude/skills/tracefold-judgment/SKILL.md` if absent and writes private state under `~/.tracefold/`. It refuses to overwrite a different skill. Running it with a changed grant starts a new scope.
3. `tracefold launch` starts your installed Claude Code in a restricted session with the Skill built-in and the relay MCP configuration. It is not your normal shell-enabled coding session. Your actual Claude client, project settings, permissions, model usage and account billing apply. Only proceed on a trusted account/project with usage you authorize. The skill is guidance, not enforcement. Use one task per session during evaluation.
4. Try: “I regularly convert meeting times. What are the local date and time with UTC offsets in Kuala Lumpur and London for 12:30 in Karachi on 15 January 2027?” The model may skip nomination; `tracefold pending` lists only submitted proposals. Neither ordinary use nor `finish` invokes a compiler.
5. In your own terminal run `tracefold review KEY`, substituting a complete pending ID. Inspect **every argument, result, input, goal and tool description**. Do not send sensitive data. If appropriate use `tracefold compile KEY`. The first confirmation sends the shown data to a separate, tool-free Claude Code Opus invocation. The second authorizes validation and registration of the displayed program. Check the exclusions and data flow yourself. A decline, refusal or failed validation is not a saved tool. The compiler requires a trusted first-party Claude Code login. Personal Pro/Max is the default. For Team, use `tracefold compile KEY --subscription team`: confirm the local identity, organization and export permission when prompted. It checks the same account again before sending data. Do not proceed if there is paid overage, an unexpected identity, or you lack permission to export that trace. The client uses its real signed-in home; no filesystem sandbox or billing guarantee. Its tool-free stream must pass validation. Known Claude Code 2.1.358 built-in metadata is accepted; unexpected client events or plugins can cause refusal, even after a request. Never paste an unverified result around a refusal.
6. Start `tracefold launch` again. Change all the inputs, e.g. ask for Tokyo and Chicago for 23:45 in London on 14 July 2027. Check the actual tool call, not just the answer. A single-zone request should use the original read, not the pair operation. The agent may choose ordinary reads. Use `tracefold revoke` in the same project to invalidate the grant and subsequent reads. This does not cancel an in-flight call, delete retained files, change `.mcp.json` or uninstall the skill.

## Limit a read to particular records

For trusted local servers with finite access, pass a trusted `--options` file at init.
For example, `tracefold init --allow db.selected --allow db.details --options /absolute/path/to/limits.json`:

```json
{
  "records": {
    "db__selected": [{"args": {}, "result": {"entries": ["each", {"id": ["one", "a", "b"]}]}}],
    "db__details": [
      {"args": {"id": "a"}, "result": {"id": "a", "state": ["one", "open", "closed"]}},
      {"args": {"id": "b"}, "result": {"id": "b", "state": ["one", "open", "closed"]}}
    ]
  }
}
```

Look for `restricted-records` in init output. Without `records`, the scope is `all-valid-arguments`. In restricted mode every granted alias needs 1–256 entries, each with a distinct exact argument object (string values only). Results must be closed objects or arrays. A nested object matches exactly those keys, a scalar is a literal (string, integer, boolean or null), `["one", ...]` permits listed scalar alternatives, and `["each", rule]` checks **every** array member, including rows the program never selects. An empty array is allowed. No wildcards. Express identity explicitly: a request for `a` must return `a`, not just any permitted ID. Pin the full response, including tenant fields. A changed policy requires re-init and invalidates earlier tools.

A disallowed argument stops before dispatch. A bad response stops after that one read, before it can enter the relay trace, return to the agent or trigger a dependent read. A failed task cannot be nominated. This checks structured values, **not** the meaning of prose, server truthfulness, or server-side access logs. The original server still receives authorized requests. Use only a trusted server with independent authorization. If a safe finite contract cannot be expressed, do not grant the read. Keep secrets out of the options, descriptions and traces. Review the entire packet before export.

## What runs, what stays private

- This is a local read-only tool, not a sandbox for hostile servers or other processes running as your user. Server declarations are hints. Without a records policy, grant only tools whose entire argument space you trust. No shell expansion, env injection, secrets in arguments, OAuth, HTTP transport, hosted GitHub/Slack accounts or global client edits. Child servers receive only a fixed PATH. Avoid relative commands and ambient credentials. Server IDs start with an ASCII letter; use letters, digits, hyphens or underscores, not dots. Tool aliases normalize punctuation to `_`; collisions are refused. Use `--unmarked server.tool` **alongside** `--allow` only for an audited read with no `readOnlyHint`. Explicit non-reads and destructive tools are refused.
- The relay captures ordered successful reads and their real arguments and results in memory until `finish`. A skip drops the session trace. Nomination persists the exact packet locally, without automatic redaction. Successful registration moves that packet out of the pending list; it remains on disk. State is private to the OS user, not encrypted. The actor already sees tool returns. The additional compiler export and any Jev call have separate reviews. Do not use customer data.
- The program can bind required string inputs, follow data paths, iterate bounded lists, and return structured fields. Local replay checks the original reads, arguments and exact result, not general correctness on unseen cases. No embedding a canned answer. Reuse fetches fresh data. Every read rechecks its grant and tool declarations. Changes to executable or file arguments can require a new grant. LanceDB stores approved tools per grant; three recent ones mount at startup. `search_tools` offers other candidates; `call_saved` accepts selected results. A search match never authorizes a read.

## Optional capabilities — off unless configured

Supply a trusted JSON file with `tracefold init --allow ... --options /absolute/path/to/options.json`. Use names from the relay's granted tool list, e.g. `books__copies`. These are examples of separate options; do not enable capabilities you do not need.

- **Local search**: the CLI includes LanceDB and the embedding runtime. `tracefold setup-search` downloads a pinned, checked BGE encoder once and enables hybrid search. For offline setup, specify `{"bge":"/absolute/path/to/bge-small-en-v1.5"}` in options with trusted `onnx/model.onnx` and `tokenizer.json` files. Set options before granting access; changing a grant creates a separate registry. Without a model, search uses full text. No session downloads a model.
- **Upgrade**: stop older clients first. The first open of an existing grant copies its approved JSON programs into LanceDB, leaving the old file untouched. Older clients will not see new registrations. The first semantic query embeds missing descriptions locally. Use [search and share](../../README.md#search-and-share) to move a reviewed procedure to a different grant.
- **Isolated arithmetic**: `{"numeric":{"books__copies":["quantity","size"]}}` allows only that exact flat unsigned integer projection. A bounded expression such as `x => Math.ceil(x.quantity/x.size)` runs inside the pinned, networkless Node container specified in `tracefold/workflows/_pure.py`. Requires a trusted Docker setup, matching local image and AppArmor. No arbitrary Python or shell. An isolated expression can still be mathematically wrong; review it.
- **One typed choice**: `{"choice":{"source":"books__ask","field":"request","sink":"books__shelf","argument":"category","labels":["art","travel","defer"],"revision":"jev-1.14.0"}}`. Specify the actual expected revision. The source and sink must both be granted reads. The first unapproved request stops before provider dispatch and records the exact request privately. Only if you want to use TypeSafe Jev, provision the owner-only `jev.key` file at the path printed by init, mode 0600, outside the project. Never pass a key on the command line or to the agent. Review via `tracefold approve-jev` before retrying. Approval is single use for the exact request and expires within five minutes. The provider receives `jev-latest`; the reported revision is verified **after** disclosure. A validated defer stops the session for clarification. Replaying a witnessed branch does not establish classifier accuracy.
