# Live model status

**Ready except for one thing: the API key.** Model, price table and spend cap are
decided and committed in `configs/live.json`; the chain is built and proven
against a local stub. Export `DEEPSEEK_API_KEY` (or put it in a project-root
`.env`) and `doctor` turns green. Nothing in this repository claims a real-model
result yet.

## What is missing, exactly

| Item | Decided value | Status |
| --- | --- | --- |
| `models.agent.model` | `deepseek-flash` (DeepSeek-V4.1-Flash-1214) | set |
| `models.user.model` | `deepseek-flash` | set |
| credential | `DEEPSEEK_API_KEY` in env, or a project-root `.env` | **not exported yet** |
| `budget.max_total` | 50 CNY | set |
| `budget.prices` | 0.002 / 0.008 CNY per 1k in/out (peak, cache-miss) | set |
| `budget.price_source` | DeepSeek API docs, 模型 & 价格, retrieved 2026-12-17 | set |
| `retry` | 2 attempts, 2 model retries, 1s backoff | set |

Why a 50 CNY cap: the measured prompt volume on the dev set is ~20k input
tokens per task (`reports/context.json`), so 100 held-out trials are ~2M input
and ~0.1M output tokens. At peak cache-miss prices that is about **5 CNY**; the
cap is ten times the estimate, and the runner stops the moment it is reached.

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

## The exact commands, once the key is exported

```powershell
# the only remaining step: the credential
$env:DEEPSEEK_API_KEY = "sk-..."     # or put DEEPSEEK_API_KEY=... in a root .env

.venv/Scripts/python.exe -m agenteval doctor --config configs/live.json
.venv/Scripts/python.exe -m agenteval smoke --mode live --config configs/live.json --run-id m1.2-live
.venv/Scripts/python.exe -m agenteval run --config configs/arms-live/b.json --manifest manifests/heldout.json --run-id m4.1-heldout-b --mode live
```

`configs/live.json` is the baseline arm; `configs/arms-live/{b,r,c,v,f}.json` are
the five live arms (same model, prices and cap; only the strategy switches
differ).

## What the live run must record

Per the plan: model id and version, call date, parameters, initial-state digest,
event sequence, official raw reward, termination reason, per-role token usage and
cost, and one captured public input checked for leakage. `LiveExecutor` records
all of it: tokens from the client's usage, cost from `budget.prices × tokens`,
model id in every record. The initial-state digest is constant for this domain
(all 114 tasks start from the same database, see `evidence/upstream.md`).
