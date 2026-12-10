# Live model status

**Blocked.** No agent model, no user-simulator model, no credential and no spend
cap are registered. Every live acceptance item therefore stays "online not
verified"; nothing in this repository claims a real-model result.

## What is missing, exactly

| Item | Needed for | Current value |
| --- | --- | --- |
| `models.agent.model` | the agent under test | unset |
| `models.user.model` | the user simulator | unset |
| credential variable, exported | either role | unset (only the name is configured) |
| `budget.max_total` + `budget.price_source` | any paid call | unset |
| model version / date stamp | the report | unset |

`configs/live.example.json` shows the shape; `python -m agenteval doctor --config
configs/live.example.json` prints every missing field in one message and exits 1.

## What is already built and proven offline

- `adapters/tau2.py` presents any decision model as an upstream `BaseAgent`, and
  a fixed script as an upstream `BaseUser`.
- `eval/official.py` runs one task through the real `Orchestrator` and the real
  `evaluate_simulation`, and returns the official reward, the reward breakdown
  and the termination reason.
- Proven with an oracle replay (reward 1.00 on the three smoke tasks) and a
  silent agent (reward 0.00 on the same tasks), see
  `evidence/m1.2-adapter-smoke.md`.
- `agent/live.py` implements the same single-step interface over litellm. It has
  **not been executed** against a provider.

## The exact commands, once credentials exist

```powershell
# 1. fill in models, key variable names and a spend cap
Copy-Item configs/live.example.json configs/live.json
# 2. export the key (the value is never read by the config, only by litellm)
$env:DEEPSEEK_API_KEY = "..."
# 3. confirm readiness before spending anything
.venv/Scripts/python.exe -m agenteval doctor --config configs/live.json
# 4. three smoke tasks, one trial each
.venv/Scripts/python.exe -m agenteval smoke --mode live --config configs/live.json --run-id m1.2-live
```

`smoke --mode live` currently raises `smoke_blocked` after checking readiness:
the user-simulator wiring (`tau2.user.user_simulator.UserSimulator` with the user
model) and the paid run are the two remaining steps, both of which need the
credentials above. This is deliberate — a half-wired simulator would produce
numbers that look real but are not.

## What the live run must record

Per the plan: model id and version, call date, parameters, initial-state digest,
event sequence, official raw reward, termination reason, per-role token usage and
cost, and one captured public input checked for leakage. `OfficialRun` already
carries all of it except token usage and cost, which `LiteLLMModel.usage`
accumulates per call and which the batch runner (M2.1) will attach per trial.
