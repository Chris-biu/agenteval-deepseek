# AgentEval (deepseek implementation)

An independent implementation of the AgentEval project: a tool-calling agent
evaluated on **tau2-bench Retail** (Sierra), plus the harness that runs it,
records it, scores it and reports it.

This directory is one of two parallel implementations of the same plan. It is
built and measured independently; the two are compared only through the neutral
artifacts described in the handover (task id lists, base prompt, model, grader,
budget).

## What is upstream and what is mine

| Upstream (`vendor/tau2-bench`, pinned) | This repository |
| --- | --- |
| Retail domain: initial database, tools, business policy, task set | Decision loop and step interface |
| User simulator and its private task brief | Adapter between upstream messages and project events |
| Official grader and reward configuration | Batch runner, resume, offline replay, report, comparison |
| | Three switchable strategies: R tool routing, C state-aware context, V write validation |

Status and evidence per milestone: `PROGRESS.md`. Upstream pin: `docs/UPSTREAM.md`.

## Environment

Verified values are in `evidence/m0.1-environment.md`.

| Item | Value |
| --- | --- |
| Python | 3.13.14 (`.venv`), upstream requires >= 3.10 |
| Upstream | `v0.2.0` = `f8de30c298689cbe0117d76a378e7315a17e5bd8` |
| Dependency lock | `requirements.lock` (121 pinned distributions, `pip freeze --exclude-editable`) |
| Offline profile | no network, no credentials, scripted model double |

### Install from scratch

```powershell
python scripts/bootstrap.py --dry-run   # show the plan
python scripts/bootstrap.py             # create .venv, install, clone, test
```

Or by hand:

```powershell
python -m venv .venv
.venv/Scripts/python.exe -m pip install -r requirements.lock
git clone --branch v0.2.0 --single-branch https://github.com/sierra-research/tau2-bench.git vendor/tau2-bench
.venv/Scripts/python.exe -m pip install -e vendor/tau2-bench
.venv/Scripts/python.exe -m pip install -e .
```

Always run commands with `.venv`'s interpreter, never the system one, so the
package cannot resolve to another checkout.

## Commands

Every command below has been run in this repository; the exit code and output are
recorded under `evidence/`.

```powershell
# checks and the offline episode loop
.venv/Scripts/python.exe -m pytest -q                      # 213 offline tests
.venv/Scripts/python.exe -m agenteval doctor               # interpreter, pin, config
.venv/Scripts/python.exe -m agenteval demo --offline       # replay a scripted episode, write a trace
.venv/Scripts/python.exe -m agenteval validate             # V gate: six runs, V off and on

# upstream and the frozen task lists
.venv/Scripts/python.exe -m agenteval probe --task-id 28   # five entry points + reset check
.venv/Scripts/python.exe -m agenteval manifests verify     # dev/smoke/heldout consistency

# batch runs and reports
.venv/Scripts/python.exe -m agenteval smoke --mode oracle  # official orchestrator + grader, no model
.venv/Scripts/python.exe -m agenteval run --config configs/arms/b.json --manifest manifests/dev.json --run-id dev-b --mode oracle
.venv/Scripts/python.exe -m agenteval resume --run-id dev-b
.venv/Scripts/python.exe -m agenteval report --run-id dev-b
.venv/Scripts/python.exe -m agenteval baseline             # failure attribution -> reports/baseline.md

# strategy measurements and the frozen matrix
.venv/Scripts/python.exe -m agenteval route                # R: recall and catalogue tokens
.venv/Scripts/python.exe -m agenteval context              # C: prompt tokens per task
.venv/Scripts/python.exe -m agenteval freeze               # write manifests/FREEZE.json
.venv/Scripts/python.exe -m agenteval matrix               # five arms + pairings vs B

# cross-implementation
.venv/Scripts/python.exe -m agenteval export               # reports/comparison/trials.csv
.venv/Scripts/python.exe -m agenteval compare --left reports/comparison --right imports/owner-comparison
```

Live model runs need a model id, an exported credential and a spend cap; the chain
itself is built and proven against a local stub (`tests/test_live_chain.py`) —
see `docs/LIVE-STATUS.md`. The three-minute walkthrough is `docs/DEMO.md`.

## Results, and what they do and do not measure

| Report | What it shows | Caveat |
| --- | --- | --- |
| `reports/baseline.md` | failure corpus, first divergence, module order `V > R > C` | offline fixtures, no model |
| `reports/routing.json` | R recall 0.955 (K=4 and K=6); tokens 1381/1551 vs 3085 | success unchanged by construction |
| `reports/context.json` | C prompt tokens 0.889× overall; long tasks −6,055 mean | benefit unproven without a model |
| `reports/m4.1-dev-matrix.md` | five arms on dev, pairings vs B, 4 regressions explained | every row `online verified: no` |
| `reports/comparison/trials.csv` | 60 rows in the shared column contract | other implementation's export missing |

Production hardening (exactly-once tool execution, cost accounting and hard cap,
bounded retries, failure taxonomy, credential hygiene) is recorded in
`evidence/production-hardening.md`; the operating procedure is `docs/RUNBOOK.md`.

Production hardening (exactly-once tool execution, cost accounting and hard cap,
bounded retries, failure taxonomy, credential hygiene) is recorded in
`evidence/production-hardening.md`; the operating procedure is `docs/RUNBOOK.md`.

Nothing here is a capability result. The oracle replay (12/12) proves the grader
is wired; the silent control (0/12) proves it discriminates. Both are labelled in
the evidence files.

## Cross-implementation comparison

`reports/comparison/` holds this side's export: `trials.csv` in the fixed column
contract, `summary.json` with manifest hashes and upstream commits, and
`columns.md`. To compare, drop the other implementation's export into
`imports/owner-comparison/` and run `compare`; it outer-joins on
`(arm, task_id, trial)`, rejects duplicate keys, and reports both, only-left,
only-right, neither, and one-side-missing counts. The contract is pinned by a
four-task teaching test that must produce 2/4, 2/4 and cells 1/1/1/0.

## Offline vs live

`configs/offline.json` is the default. It needs no credential and no network.
`configs/live.example.json` shows the live shape: model ids per role, the
*names* of credential variables, and a spend cap with its price source. A live
config is rejected before any call if a model id, a credential variable or the
cap is missing, and all problems are reported in one message.

`configs/arms/{b,r,c,v,f}.json` are the five offline arms; `configs/arms-live/`
the same five for a live run. `configs/live.json` is the live baseline:
`deepseek-flash` for both roles, prices 0.002/0.008 CNY per 1k, cap 50 CNY. Only
`DEEPSEEK_API_KEY` is missing; see `docs/RUNBOOK.md`.

Secret values are never loaded into the config object, never printed, and never
written to a trace — only the variable name and whether it is set.

## Layout

```
configs/          offline, live example, and the five arms
docs/             upstream pin, fixtures, V coverage, live status, runbook, demo, resume drafts
evidence/         per-milestone acceptance records (commands, exit codes, output)
fixtures/         offline scripted-model episodes, including the fault cases
manifests/        task id lists, their hashes, and the freeze record
reports/          generated analysis and the comparison export
runs/             raw traces and per-trial records
scripts/          bootstrap
src/agenteval/
  agent/          single-step interface, scripted double, oracle replay, live client
  adapters/       tau2 messages <-> project events
  strategies/     R routing, C context, V write validation
  eval/           runner, store, report, attribution, matrix, comparison, smoke
  loop/           practice driver, dispatcher, fault injection, recovery
tests/            213 offline tests
vendor/           pinned upstream checkout (git-ignored)
```

## Reproducing this from a clean environment

```powershell
python -m venv .venv-clean
.venv-clean/Scripts/python.exe -m pip install -r requirements.lock
.venv-clean/Scripts/python.exe -m pip install -e vendor/tau2-bench
.venv-clean/Scripts/python.exe -m pip install -e .
.venv-clean/Scripts/python.exe -m pytest
.venv-clean/Scripts/python.exe -m agenteval demo --offline --run-id clean-demo
.venv-clean/Scripts/python.exe -m agenteval report --run-id m4.1-dev-b
```

Verified on 2026-12-17: 213 passed, demo PASS, report `12 / 12`, no credentials
present. See `evidence/m4.2-clean-repro.md`.
