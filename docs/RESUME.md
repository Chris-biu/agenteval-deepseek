# Project description drafts

Two hard rules for anything taken from this file:

1. every number has a run behind it, and the run is named;
2. anything not yet measured is written as a placeholder, not as a result.

Author: the deepseek implementation. The owner's own implementation and
experience are separate and must be signed separately.

## Verified statements

**Tool-calling agent and evaluation harness.** Built a multi-turn tool-calling
agent on τ²-bench Retail (pinned `v0.2.0`, commit `f8de30c`) with a single-step
decision interface, a tool dispatcher that executes at most once per call id, and
JSONL traces that pair every request with its result. Verified by 199 offline
tests and a clean-room install from a 121-package lock file, including a live chain
exercised end to end against a local stub endpoint.
`evidence/m4.2-clean-repro.md`, `evidence/m1.2-adapter-smoke.md`

**Write-path validation with an independent audit.** Added a pre-dispatch check
(identity, order state, confirmation bound to action and entity) that refused
two unauthorised cancellations that otherwise reached the database, while still
allowing the confirmed one. An independently written post-hoc audit agrees on all
six runs; one legitimate task regressed because the check is stricter than the
grader's expected actions, and it is kept as a documented case.
`evidence/m3.3-v.md`, `reports/m4.1-dev-matrix.md`

**Failure attribution with first-divergence analysis.** Implemented attribution
that reports the first visible event that could have changed the outcome — the
completion claim at event 6, not the final error — across an eight-cause
taxonomy, and used it to rank the three optimisation modules by observed
coverage instead of assumption. `reports/baseline.md`

**Cost measurement without a model.** Measured the two cost levers directly:
tool routing cut the catalogue to 6.6–7.4 of 15 tools (1441–1597 vs 3085
definition tokens, `cl100k_base`) at 97.4–99.1% candidate recall, and
state-aware context cut prompt tokens to 0.859× overall (0.76–0.80× on the
longest tasks, one short task +0.2%). `reports/routing.json`,
`reports/context.json`

**Reproducible evaluation plumbing.** Batch runner with atomic per-trial records,
resume that never re-executes a finished trial, and reports rebuilt from raw
records (byte-identical after deleting the index). Deliberately damaged records
are named with the parse error. `evidence/m2.1-batch.md`

## Placeholders — fill only from a real run

- "On ［N］ held-out tasks, success went from ［A/N］ to ［B/N］" — needs the live
  five-arm run (`docs/LIVE-STATUS.md`).
- "Average input tokens changed by ［X%］" — needs per-role usage from a live run;
  the offline figures above are prompt tokens only, not billed tokens.
- "Cost per task ［C］ ［currency］" — no paid call has been made.
- "pass^3 = ［P］/［N］" — needs three trials per task.

## What not to claim

- Do not claim the arms improved success. Offline, R and C are flat by
  construction and V loses one task.
- Do not claim V "prevents all rule violations". It covers seven write tools, and
  only `cancel_pending_order` has scenario evidence.
- Do not claim the split is official. It is `project-self-split`; the upstream
  version ships no dev/test split.
- Do not present the oracle replay (12/12) as an agent result. It replays the
  expected actions to prove the grader is wired.
