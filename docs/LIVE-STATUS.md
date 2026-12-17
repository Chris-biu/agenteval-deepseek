# Live model status

**Blocked on configuration, not on code.** No agent model, no user-simulator
model, no credential and no spend cap are registered. The live chain itself is
built and has been exercised end to end against a local OpenAI-compatible stub —
see `evidence/m1.2-adapter-smoke.md` §"The live chain". Nothing in this repository
claims a real-model result.

## What is missing, exactly

| Item | Needed for | Current value |
| --- | --- | --- |
| `models.agent.model` | the agent under test | unset |
| `models.user.model` | the user simulator | unset |
| credential variable, exported | either role | unset (only the name is configured) |
| `budget.max_total` | any paid call | unset |
| `budget.price_source` | reporting cost | unset |
| `budget.prices` (input/output per 1k) | computing cost, enforcing the cap | unset: a live config without it is rejected |

`configs/live.example.json` shows the shape; `python -m agenteval doctor --config
configs/live.example.json` prints every missing field in one message and exits 1.

## What is already built and proven

| Piece | Where | Proof |
| --- | --- | --- |
| Agent model client | `agent/live.py` (`LiteLLMModel`) | exercised against the stub |
| Upstream user simulator wiring | `eval/live_executor.py` (`UserSimulator`) | exercised against the stub |
| Batch executor for `--mode live` | `eval/executors.py` → `LiveExecutor` | `test_a_batch_run_in_live_mode_records_online_verified` |
| `smoke --mode live` | `eval/smoke.py` | `test_smoke_live_runs_through_the_cli` |
| Readiness gate | `LiveExecutor.__init__` | names the missing role/credential/cap |
| Leak check on the sent prompt | `eval/official.py` | `test_a_grading_field_in_assistant_history_is_caught` |
| Exactly-once tool execution | `adapters/at_most_once.py` | `test_repeated_call_id_executes_once_and_replays_the_receipt` |
| Cost accounting and hard cap | `eval/runner.py`, `config.py` | `test_the_budget_stops_the_run` |
| Bounded retries (infra only) | `eval/runner.py`, `agent/live.py` | 5 tests in `tests/test_batch.py`, `tests/test_live_chain.py` |

The stub answers two request shapes by inspecting the system prompt: the agent
(policy text) and the user simulator (its own instructions). The tests assert
that both endpoints were called, that the tool catalogue was sent, that tools
executed, that the official grader returned a score, and that the record carries
`online_verified: true` with token counts.

## The exact commands, once credentials exist

```powershell
Copy-Item configs/live.example.json configs/live.json
# fill in: both model ids, the credential variable names, budget.max_total,
#          budget.price_source, and budget.prices.input_per_1k / output_per_1k
$env:DEEPSEEK_API_KEY = "..."
.venv/Scripts/python.exe -m agenteval doctor --config configs/live.json
.venv/Scripts/python.exe -m agenteval smoke --mode live --config configs/live.json --run-id m1.2-live
.venv/Scripts/python.exe -m agenteval run --config configs/arms/b.json --manifest manifests/heldout.json --run-id m4.1-heldout-b --mode live
```

`run --mode live` accepts the same five arm configs; the only difference from the
offline runs is `--mode live` and the config profile.

## What the live run must record

Per the plan: model id and version, call date, parameters, initial-state digest,
event sequence, official raw reward, termination reason, per-role token usage and
cost, and one captured public input checked for leakage. `LiveExecutor` records
the first seven and the token counts; **cost is `None` until a price source is
wired**, and the report prints `unknown` rather than 0. The initial-state digest
is constant for this domain (all 114 tasks start from the same database, see
`evidence/upstream.md`).
