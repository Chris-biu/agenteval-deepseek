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

Implemented so far:

```powershell
.venv/Scripts/python.exe -m pytest -q                    # offline test suite
.venv/Scripts/python.exe -m agenteval doctor             # env, pin, config check
.venv/Scripts/python.exe -m agenteval doctor --json      # same, machine-readable
.venv/Scripts/python.exe -m agenteval demo --offline     # replay a scripted episode, write a trace
.venv/Scripts/python.exe -m agenteval manifests verify   # dev/smoke/heldout consistency
.venv/Scripts/python.exe -m agenteval probe --task-id 28 # five upstream entry points + reset check
.venv/Scripts/python.exe -m agenteval smoke --mode oracle # official orchestrator + grader, no model
.venv/Scripts/python.exe -m agenteval smoke --mode silent # same pipeline, no tool calls (control)
.venv/Scripts/python.exe -m agenteval run --manifest manifests/dev.json --run-id dev-b --mode silent
.venv/Scripts/python.exe -m agenteval resume --run-id dev-b
.venv/Scripts/python.exe -m agenteval report --run-id dev-b
```

Commands appear here only once they actually run; `replay` and `compare` are
added by their milestones. Live model runs are blocked on credentials — see
`docs/LIVE-STATUS.md`.

## Offline vs live

`configs/offline.json` is the default. It needs no credential and no network.
`configs/live.example.json` shows the live shape: model ids per role, the
*names* of credential variables, and a spend cap with its price source. A live
config is rejected before any call if a model id, a credential variable or the
cap is missing, and all problems are reported in one message.

Secret values are never loaded into the config object, never printed, and never
written to a trace — only the variable name and whether it is set.

## Layout

```
configs/    offline and live configuration
docs/       upstream pin, fixtures, notes
evidence/   per-milestone acceptance records (commands, exit codes, output)
fixtures/   offline scripted-model data
manifests/  task id lists and their hashes
reports/    generated analysis
runs/       raw traces and result indexes
scripts/    bootstrap and helper entry points
src/agenteval/  package: agent, adapters, strategies, eval
tests/      offline test suite
vendor/     pinned upstream checkout (git-ignored)
```
