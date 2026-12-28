# Where the time went

> Why was order ORD-482 declined? What should the customer do?

The model cannot call `bank_code` with an order number. It needs the attempt ID first. Here’s the path it actually took, with the `shop__` prefix omitted:

```text
payment_for_order(ORD-482)  → PAY-71
latest_attempt(PAY-71)      → ATT-03
bank_code(ATT-03)           → D54
explain_code(D54)           → Card expired / Use a new card
```

In the [recording](recording.json), look at `first.turns`, then `tool.program`, then `pairs[0].saved.turns`. `step2.attempt` replaces the literal `ATT-03`. The next session gets the original menu plus `explain_decline(order)`. The model picks the latter, gets the result in one call, then writes its answer. The server still sees every lookup.

| Local run | Original tools | With saved tool | Difference |
| --- | ---: | ---: | ---: |
| Same order, same data | 37.365s | 15.018s | 22.347s |
| Same order, new attempt | 36.506s | 14.857s | 21.649s |

- **First use:** the learning session took 36.532s through its answer. After nomination, loading the trace, binding inputs, validating and registering the workflow took 6.259s. Subtracting that one-time cost from the first repeat’s saving leaves 16.088s. This does not price human review or initial installation.
- **Repeat:** the direct path took five model turns, including the final answer. The saved path took two. The timed comparison uses two new sessions, not the original learning session. Both agents returned the same reason and fix and used the same four source reads in the same order.
- **Change:** only the current attempt pointer changed. Both paths followed `ATT-04` to `D51` and returned “Insufficient funds / Add funds”. With the same tool available but only the payment ID requested, the agent chose the original single read.

## Replay without a model

From the repository root on Linux with `uv`:

```sh
sh demo.sh decline
sh demo.sh --json
python3 examples/decline/test_demo.py
```

The script starts real MCP sessions in temporary projects. It replays recorded **model choices**, including the compiler bindings, against a local [synthetic store](shop.py). It checks every returned value, captures the actual calls, rebuilds and validates the tool, checks the registry and runs the comparisons. The printed times come from the recording, not the speed of this replay. Initial dependency installation may need internet. `sh demo.sh ci` retains the separate CI smoke test.

## Run live

Start a local llama.cpp server with a trusted Qwen3 1.7B Q8_0 GGUF. The recording used llama.cpp b12987, CPU, one slot and six threads:

```sh
llama-server -m /path/to/Qwen3-1.7B-Q8_0.gguf --alias local-qwen \
  --host 127.0.0.1 --port 18843 -c 8192 -t 6 -np 1 --jinja \
  --reasoning off --cache-ram 0 --no-webui --no-warmup
```

In a second terminal at the repo root, run `sh demo.sh --live` or `sh demo.sh --live --json`. The model is not bundled. Only the live option contacts the local inference endpoint. The script does not use Claude credentials or a paid API.

## What the recording proves

The [driver](run.py) used Tracefold 0.1.0a2 with the Python MCP SDK. The actor makes real tool choices with `tool_choice=auto`, one at a time, then returns JSON. It sees no previous session, preferred route or expected result. The host handles task closure. It nominates the checked four-read task and provides the name, purpose, input schema and straight-line shape. A separate local Qwen request selects data references from the trace under a constrained schema. Tracefold checks the resulting program by replay, stores it in LanceDB and exposes the recent tool. The separate search check does not tell the actor what to choose. This demonstrates reuse, not autonomous nomination, unrestricted synthesis or the production Opus path.

Each stopwatch runs from the first model request after tool discovery to the final model response. It includes local inference and tool calls, not processes starting, approval, validation of the final answer, or the separate compiler phase. The runs were sequential and aligned for the visual. Direct went first on the identical repeat, saved went first on the changed data. Same model, temperature zero, seed 49, prompt caching off on both sides. A cached or hosted model could show different savings. Step labels describe observable tool purposes, not private model thoughts. No retry or scripted fallback in live mode; an unexpected result fails the walkthrough.
