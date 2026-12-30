# Where the evidence stops

## This release

`sh demo.sh` replays the [uv PR check](../examples/shipped/) with Codex as the source agent and local Qwen3-1.7B as the receiver. Qwen selected the saved check but misinterpreted its result. The demo derives the verdict from verified comparison fields. `sh demo.sh shipped --qwen --refresh` makes new local tool choices and public reads using the recorded Codex program. This tests a Python MCP client, not native Qwen integration, Jev ranking or speed. The earlier Codex-only pair is separate.

`sh demo.sh decline` runs the [agent trace walkthrough](../examples/decline/). This replays model decisions and timings while executing fresh synthetic reads, trace validation, registration and tool dispatch. Use `--live` with a local model to collect new times. Its constrained binding step is specific to the example, not the stock Opus compiler.

`sh demo.sh ci` exercises the installed CLI, the Python MCP SDK and a synthetic CI server. A script makes the calls and supplies a fixed candidate at the compiler boundary. The validator checks the candidate against the actual recorded reads, their arguments and the resulting answer. Restarting and changing only the build pointer distinguishes a fresh lookup from a cached answer. Revocation is tested in the running session.

The `records` tests add a different failure: the parent returns an unapproved ID in a row the program would not use. Ordinary, saved and searched calls reject it before following a reference. That protection requires an explicit finite policy. The tests do not establish protection from a malicious server.

In a separate integration check, Claude Code 2.1.358 listed the skill and the saved time conversion tool against `mcp-server-time` 2026.12.25 with Internet sockets blocked. This tests visibility, not model selection. A separate local typed-decision test stopped before a provider call when permission was missing. The live Team compiler and a live Jev branch change on this release have not been verified together.

## Earlier experiments, different revisions

In a synthetic CI experiment a live agent used a saved operation twice, including after the selected build changed. An operator had to transfer the compiler output manually. That run does not count as an unattended installation or compilation test.

In a separate experiment on [AgentDojo](https://github.com/ethz-spylab/agentdojo) 1.2.0 Travel tasks 5 and 6, we repeated each task four times per arm. Neither task produced a saved operation: one compiler declined and the other trace did not pass grounding. These are historical observations, not results from the demo, a full benchmark, or an independently reproducible performance claim for this release.

| Earlier comparison | Ordinary tools | Reuse available |
| --- | ---: | ---: |
| Repeat cases | 8 | 8 |
| Native scorer passes | 8 | 8 |
| Stricter grounding passes | 4 | 4 |
| Repeat model calls | 48 | 48 |
| Repeat data reads | 40 | 40 |
| Model calls including acquisition | 60 | 61 |

A single tool on the agent’s menu does not imply fewer backend reads, lower cost or a faster answer. Whether the agent recognizes a reusable task often enough to repay compilation is still open.

## Tool transfer and retrieval

A separate installed-wheel check used the example MCP server, two isolated home directories and a fixed candidate at the compiler boundary. The source returned `r14 / passed`. The recipient first lacked a read grant and could not import. With matching reads, declining approval after the local test left no saved tool. The approved import returned `r15 / pending` on the recipient’s data.

With 25 synthetic distractors added, the tool was no longer on the startup menu. For “Did the latest deployment pass CI?”, full-text search returned no matches. Vector and hybrid search ranked `current_release` first with the managed quantized BGE model. After another data change, MCP `call_saved` returned `r16 / failed`. Revocation blocked a repeat. This is one controlled example, not a retrieval benchmark or a measured time saving.

`tests/test_lance.py` covers migration, selection beyond the old 24-tool cap, import refusals, destination record policy, tampering and an optional semantic search case with a local model.

## Reproducing the checks

Use Linux with Python 3.12 and `uv`. Run `sh demo.sh` first. For the source tests:

```sh
uv venv --python 3.12 .venv
uv pip install --python .venv/bin/python .
.venv/bin/python -B -m unittest discover -s tests -v
```

The optional embedding tests need `TRACEFOLD_TEST_BGE` pointing to an existing trusted local BGE model directory. The optional arithmetic test uses `RELAY_DOCKER_TEST=1` and needs the exact local image and version in `tracefold/workflows/_pure.py`. Inspect those requirements before opting in. Neither optional path is necessary for the demo. No model or container image ships in this repository.
