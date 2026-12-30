# Did that PR ship in uv? Codex → Qwen3-1.7B

Codex checked [#24005](https://github.com/astral-sh/uv/pull/24005). Local Qwen got a different PR, [#24198](https://github.com/astral-sh/uv/pull/24198). Qwen saw the tool in its menu, but the prompt did not name it or include the first conversation. [Watch the recorded calls](../../docs/did-it-ship.mp4).

From the repository root on Linux with [uv](https://docs.astral.sh/uv/getting-started/installation/):

```sh
sh demo.sh                    # replay, no API key or model
sh demo.sh shipped --refresh  # replay, then fetch current public evidence for #24198
```

The launcher installs this checkout and the MCP SDK in an isolated Python 3.12 environment. The first install may need network access. With dependencies cached, `UV_OFFLINE=1 sh demo.sh` runs offline. The project, grants, audit log and saved tool live in a temporary home.

## What to look for

The latest stable PyPI version at recording time was [uv 0.14.0](https://pypi.org/project/uv/0.14.0/). GitHub compares **base = PR merge** with **head = [release tag commit](https://github.com/astral-sh/uv/commit/5fa93ac02c84eea0a6dd6eb672562b94d79a75a6)**.

| PR | Release relative to merge | Contains the merge? |
| --- | --- | --- |
| [#24005: wheel archive check](https://github.com/astral-sh/uv/compare/dbf288d05b5632ef5847edd014f97205df5b6309...5fa93ac02c84eea0a6dd6eb672562b94d79a75a6) | 17 ahead, 0 behind | Yes |
| [#24198: CI cache pruning](https://github.com/astral-sh/uv/compare/785927d651811c3a33d844acb392734cd533593a...5fa93ac02c84eea0a6dd6eb672562b94d79a75a6) | 0 ahead, 98 behind | No |

This checks Git ancestry, not backports, reverts or the contents of a wheel. A new release may change the live answer.

## What runs again

1. [The replay](run.py) starts the installed Tracefold relay, makes the four original MCP reads and submits Codex's recorded `finish` nomination for #24005. It checks the resulting trace, including arguments and responses.
2. Before registration the replay submits Qwen’s first call without the saved check. The adapter rejects `24198` as a release tag. Tracefold then validates the [unchanged compiler output](approved.json) against the Codex trace and its six-field answer, registers the tool and checks the stored definition. The tag comes from `release.version`; the comparison uses `pull.merge_sha` and `tag.sha`.
3. In a new process the replay checks the model-visible schemas and uses the name and arguments from [Qwen’s actual call](qwen.json). It matches the recorded tool-call ID, the four underlying reads in the [adapter](sources.py) log, their bindings and the six fields given back to Qwen. The same saved tool stays visible for the version-only control. Qwen used one PyPI read instead.

## Why code prints the verdict

With the PR merge as base and the release as head, `behind_by == 0` means the release contains the merge. The demo checks the comparison status agrees. This is demo code, not a new field added to the [Codex program](approved.json).

Qwen chose the right tool but got the interpretation wrong. [Inspect all three development variants](qwen.json), including the exact prompts, menus, tool calls, results and model replies:

- **Original:** Qwen used the PR number as a tag without the saved check. With the check it received the correct six fields and said “yes” despite `behind_by: 98`.
- **Git rule added to both prompts:** without the check it used a SHA as the tag. With the check it said “NO” but reversed which commit was behind and left out the version.
- **Rule plus JSON output request:** it still used a SHA as the tag without the check. With it, Qwen swapped the counts in its final answer. On a separate positive control it returned the correct three fields for #24005, the example Codex learned on. The positive control used a capture adapter that also allowed live reads for #24005.

The comparison is about tool choice, not end-to-end free-text accuracy or speed. The capture stopped at the first rejected call. These are development trials on the same inputs, not a benchmark. The GIF and MP4 condense the original trial and shorten the prompts for readability.

## Run local Qwen

Use a trusted local llama.cpp server. The recording used `llama-server` build b12987, Qwen3-1.7B Q8_0 on CPU (GGUF SHA-256 `061b54daade076b5d3362dac252678d17da8c68f07560be70818cace6590cb1a`). The demo does not download the model. In one terminal:

```sh
llama-server -m /path/to/Qwen3-1.7B-Q8_0.gguf --alias Qwen3-1.7B-Q8_0 \
  --host 127.0.0.1 --port 18849 -c 8192 -t 6 -np 1 --jinja \
  --reasoning off --cache-ram 0 --no-webui --no-warmup
```

In another, from the checkout:

```sh
sh demo.sh shipped --qwen             # fresh choices, recorded source data
sh demo.sh shipped --qwen --refresh   # fresh choices and public reads for the receiver
```

`--qwen` sends the original prompts and available tool schemas to the local chat completions endpoint. This Python MCP client asks for one first choice per condition (original menu, expanded menu, version only). It dispatches the model's actual choice, not a fallback. It does not ask the model to rewrite the result. A different choice can fail the demonstration. The four source tools, search and generic caller stay available; the host handles `finish`. No Jev filtering or Codex inference runs during playback or the local test.

`--refresh` allows unauthenticated HTTPS reads to PyPI and GitHub for uv, #24198, the returned numeric tag and the resolved commits. It never updates the bundled evidence. Rate limits or a nonstandard tag can stop the run. `UV_OFFLINE` controls installation, not explicit API reads.

## Provenance

On 28 December 2026 Codex CLI (`gpt-6.3-astra`, low effort) used a dedicated MCP harness. A separate text-only Codex compiler saw the #24005 trace. [The earlier recording](recording.json) also contains a Codex-only baseline and reuse pair; its times are not Qwen’s. On 30 December, a local Qwen client used the v0.1.0 wheel and the unchanged program against public data. The [Qwen recording](qwen.json) stores the common tool list once: omit only its last entry for `raw`. The replay does not rerun nomination, compilation, human review or any model by default.

Run `python3 examples/shipped/test_shipped.py` for the demo tests. The original `sh demo.sh --live` still selects the separate [store example](../decline/README.md).
