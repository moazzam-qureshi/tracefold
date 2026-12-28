# Use Tracefold with Codex CLI

`tracefold codex` runs **one request** through Codex's native MCP client. It doesn't inspect prior chats or install a global server. `tracefold compile KEY --provider codex` is a separate, optional text-only request. You can use either command without the other.

For **no inference**, run the [recorded example](../examples/shipped/README.md) instead. The instructions below use real Codex quota, even with local sample data.

## Before you start

Use Linux, Git and a trusted Codex CLI on your `PATH` (CLI interface: 0.180.0). Run `codex login status` yourself. You need `Logged in using ChatGPT` from a subscription you are authorized to use. Check your account, usage limits and paid overage settings **before** proceeding. No API key, access-token login, custom provider or fallback billing route is supported. A login check cannot verify a spending cap.

If you already [initialized a project](../examples/relay/README.md#use-a-project-with-an-existing-server) with trusted read-only tools, run `tracefold codex` there. Otherwise, try the public example below.

## Live Codex, recorded public sources

From the checkout root, read [the sample server](../examples/shipped/sources.py) first. These commands create a virtual environment and a disposable project. Installation may download packages. The server reads recorded GitHub and PyPI data, not today's public APIs.

```sh
uv venv --python 3.12 .venv-codex
uv pip install --python .venv-codex/bin/python . 'mcp==1.30.0'
export PATH="$PWD/.venv-codex/bin:$PATH"
export SAMPLE="$PWD/examples/shipped"
cd "$(mktemp -d)"
python - <<'PY'
import json, os, sys
from pathlib import Path
sample = Path(os.environ['SAMPLE'])
server = {'command': sys.executable, 'args': ['-IB', str(sample / 'sources.py')]}
Path('.mcp.json').write_text(json.dumps({'mcpServers': {'web': server}}))
record = json.loads((sample / 'recording.json').read_text())
Path('reads.json').write_text(json.dumps(record['capture']))
PY
tracefold init --allow web.pull_request --allow web.pypi_latest \
  --allow web.tag_commit --allow web.compare
tracefold codex
```

Enter one line at the terminal, for example:

> Before upgrading CI, I regularly need to check whether a PR shipped. In this snapshot did astral-sh/uv PR #24005 make the latest stable uv release on PyPI? Check Git ancestry, not dates. Return version, merge_sha, release_sha, status, ahead_by and behind_by as JSON (base = PR merge, head = release tag), then a brief verdict. Don't infer backports.

Review the disclosure. Type `yes` only if you authorize Codex to use the **whole displayed grant** for this request, including approved saved tools, discovery and `finish`, without individual prompts. By default a grant covers **all valid arguments**; see [record limits](../examples/relay/README.md#limit-a-read-to-particular-records). OpenAI receives the request, instructions, tool metadata, arguments and results. The local servers receive their calls. Don't enter secrets. Nominations can retain full observations under `~/.tracefold/`.

The command prints completed tool names and the answer. Check `audit.jsonl` for the actual source reads. A correct answer for this snapshot is **yes**. A nomination is optional; `finish` never triggers compilation.

## Review, compile and try a second PR

```sh
tracefold pending
tracefold review KEY
tracefold compile KEY --provider codex
```

Replace `KEY` with a pending ID. If there is none, stop: there is nothing to compile. Read the entire packet before allowing the extra export. Codex receives those values over stdin with no relay attached. It may decline. If it proposes a program, check its inputs, scope, exclusions, data flow and return fields before approving local validation and registration. A successful replay of one trace does not prove correctness on other inputs. Omitting `--provider codex` selects the default Claude compiler instead.

For the sample, replace the local observations and start **another** session:

```sh
python - <<'PY'
import json, os
from pathlib import Path
record = json.loads((Path(os.environ['SAMPLE']) / 'recording.json').read_text())
Path('reads.json').write_text(json.dumps(record['inside']))
PY
tracefold codex
```

Ask the same question with **#24198**. The snapshot answer changes to **no**. Look for the registered name in the calls and four new reads in the audit log. Ordinary reads remain available; the model may choose them. `tracefold revoke` invalidates the grant, not in-flight work or retained files.

## Optional menu filtering

`tracefold codex --jev` adds a separately reviewed TypeSafe Jev request that may incur charges. It shows the request and candidate metadata before asking for a key at a hidden terminal prompt. Never put the key in the task, command line or environment. Filtering changes the initial menu, not permissions. `search_tools` can reveal hidden source reads as well as saved tools; `call_saved` can run either kind of returned match. Without a selection the standard menu includes ordinary reads and recent saved tools. This is separate from a Jev decision inside an approved tool.

## Isolation and limits

Each invocation checks the local login and forces ChatGPT authentication for an ephemeral `codex exec` in a fresh empty Git workspace. It ignores user configuration for that turn, disables shell, web search, hooks, plugins, apps, browser, computer use, subagents and memory reads, and requests a read-only sandbox. Runtime guidance is supplied directly, not loaded from project files. Only the actor gets a single required Tracefold relay, with named per-tool approvals for this invocation. No permanent Codex trust or configuration change is requested.

The installed CLI still runs as you, with access to your signed-in home, and may maintain its own state. The MCP relay runs in the project; the read-only sandbox does **not** make an untrusted executable safe. Trust your `PATH`, project, account and server programs. A failed or unexpected event stream can cause refusal after requests have already been sent. Check `tracefold pending` and source logs before retrying. See [security and data handling](../SECURITY.md).
