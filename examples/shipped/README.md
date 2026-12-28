# Did that PR ship in uv?

Before upgrading CI, check whether the release tag contains a PR's merge commit. In the [recorded run](../../docs/did-it-ship.mp4), Codex worked this out for [#24005](https://github.com/astral-sh/uv/pull/24005). A new Codex session chose the saved tool for [#24198](https://github.com/astral-sh/uv/pull/24198). The answer changed.

From the repository root with [uv](https://docs.astral.sh/uv/getting-started/installation/) installed:

```sh
sh demo.sh                    # replay, no API key or model
sh demo.sh shipped --refresh  # replay, then check #24198 against public APIs now
```

The launcher installs this checkout and the MCP SDK in an isolated Python 3.12 environment. The first install may need network access. With Python and dependencies cached, use `UV_OFFLINE=1 sh demo.sh` for a fully offline run. The project, grants, audit log and saved tool live in a temporary home and are removed on exit.

## What to look for

The latest stable PyPI version at recording time was [uv 0.14.0](https://pypi.org/project/uv/0.14.0/). GitHub compares **base = PR merge** with **head = [release tag commit](https://github.com/astral-sh/uv/commit/5fa93ac02c84eea0a6dd6eb672562b94d79a75a6)**.

| PR | Release relative to merge | Contains the merge? |
| --- | --- | --- |
| [#24005: wheel archive check](https://github.com/astral-sh/uv/compare/dbf288d05b5632ef5847edd014f97205df5b6309...5fa93ac02c84eea0a6dd6eb672562b94d79a75a6) | 17 ahead, 0 behind | Yes |
| [#24198: CI cache pruning](https://github.com/astral-sh/uv/compare/785927d651811c3a33d844acb392734cd533593a...5fa93ac02c84eea0a6dd6eb672562b94d79a75a6) | 0 ahead, 98 behind | No |

This checks Git ancestry, not backports, reverts or the contents of a wheel. A new release may change the live answer.

## What runs again

1. [The replay](run.py) starts the installed Tracefold relay, makes the four original MCP reads and submits Codex's recorded `finish` nomination for #24005. It checks the resulting trace, including arguments and responses.
2. Tracefold validates the [unchanged compiler output](approved.json) against that trace and its six-field answer, registers the tool and checks the stored definition. The tag comes from `release.version`; the comparison uses `pull.merge_sha` and `tag.sha`.
3. A new relay process exposes the tool. The replay makes the recorded saved call for #24198. It checks all four underlying reads in the [adapter](sources.py) log, the six result fields and the changed verdict. One saved call still requires four reads.

[Recording data](recording.json) contains the source reads, nomination, saved call and timings extracted from the CLI and adapter logs. The recorded model choices are inputs, not new inference. The replay grants only the four reads used; it does not rerun discovery, the baseline agent, compilation or human review.

`--refresh` adds a third relay session with the same saved call. It makes unauthenticated HTTPS GETs to [PyPI](https://pypi.org/pypi/uv/json) and [GitHub](https://api.github.com/repos/astral-sh/uv/pulls/24198) for uv, #24198, the returned numeric tag and the two resolved commits. No redirects, arbitrary repositories or API keys. Rate limits, an unavailable API or a tag other than a lightweight `X.Y.Z` commit tag can stop the refresh. It never updates the bundled evidence. `UV_OFFLINE` controls installation, not these explicit reads.

## Where the times came from

On 28 December 2026, two fresh Codex CLI sessions (`gpt-6.3-astra`, low effort) answered the same #24198 prompt in **28.59 s** with ordinary reads and **19.18 s** with the saved tool. Both made four public requests. The clocks ran from CLI start through receipt of the final answer. A separate text-only Codex compiler used only the #24005 trace. Compilation (10.05 s), review and registration are outside both clocks. This is one pair on one host, not a speed or cost guarantee. The [GIF](../../docs/did-it-ship.gif) and MP4 visualize recorded events, not a screencast; the paired segment runs at 3×.

Run `python3 examples/shipped/test_shipped.py` to test the default command. The other demos are `sh demo.sh ci` ([relay smoke test](../relay/README.md)) and `sh demo.sh decline` ([synthetic store](../decline/README.md)). The original `--json` and `--live` flags still select the store demo; `--live` uses its local model, **not** public metadata.
