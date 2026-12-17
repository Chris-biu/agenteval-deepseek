# Comparison inputs

The neutral artefacts both implementations must share before results can be
compared. Nothing here contains an answer: only ids, configuration and settings.

| Item | Value |
| --- | --- |
| Upstream | `sierra-research/tau2-bench`, tag `v0.2.0`, commit `f8de30c298689cbe0117d76a378e7315a17e5bd8` |
| Domain | `retail`, English, text only |
| Split | `project-self-split`, selection by task id only (no task content, no evaluation criteria) |
| Seed | 42 |
| Status of the lists | **frozen** (2026-12-17): they are the shared contract and will not change |
| Trials | 1 per task (extension to 3 is a separate, pre-registered step) |
| Grader | `tau2.evaluator.evaluator.evaluate_simulation`, `EvaluationType.ALL`, `solo_mode=False` |
| Run limits | `max_steps=100`, `max_errors=10` |
| Reward | official `reward == 1.0` counts as success; a missing trial never counts |
| Model roles | agent / user simulator / grader — **not yet registered**, see `docs/LIVE-STATUS.md` |
| Budget | not registered; no paid call has been made |

## Task lists

`dev.json` (12), `smoke.json` (3, a subset of dev), `heldout.json` (20). The
held-out list is sealed: its content is not read and no held-out trial exists.
Copy them verbatim; do not regenerate them, so both sides run the same tasks.

| File | Count | SHA-256 |
| --- | --- | --- |
| `dev.json` | 12 | `01d90305049a3863f7be0163bde894913ea8fa1d3da9e0e652bf45d9e82ff810` |
| `smoke.json` | 3 | `1913d572a46e7abcec535f1c1084a67fc55f97cdb40302676dd969a2996750f6` |
| `heldout.json` | 20 | `0d3fc4bfe0c463098b4250d54872df3570f30320759193cb4a99ae6962ca15f6` |

Selection is `Random("42:dev").sample(ids, 12)` then `Random("42:heldout")` from
the rest, over ids sorted numerically. **Disclosure:** because no grouping is
used, 7 of the 20 held-out tasks share a template signature with a dev task
(`6, 17, 76, 82, 83, 89, 92`). The overlap is computed from
`evaluation_criteria.actions` for reporting only and never feeds the selection.

## Base prompt

Both sides must send the upstream policy verbatim as the system prompt, then the
tool catalogue, then the conversation. No extra system instructions, no few-shot
examples, no per-task hints. `base-prompt.md` records the exact template used
here; if the other implementation differs, the difference must be listed next to
the results rather than averaged away.

## What each side may do differently

The strategies are the point of the comparison, so R/C/V implementations are
free. What must match: task ids, model, temperature, seed, step limits, grader
configuration and the budget rule. Each side keeps its own code snapshot and
config hash.

## Export contract

`reports/comparison/trials.csv`, one row per planned trial, columns:

```
implementation,run_id,arm,task_id,trial,status,reward,success,termination,tool_calls,input_tokens,output_tokens,cost,currency,latency_ms,trace_path
```

Empty cells mean unknown, never zero. `status` is `completed` or `missing`; a
business failure is `completed, success=0`. Token and cost totals are comparable
only when coverage matches.
