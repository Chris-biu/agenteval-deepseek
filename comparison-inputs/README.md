# Comparison inputs

The neutral artefacts both implementations must share before results can be
compared. Nothing here contains an answer: only ids, configuration and settings.

| Item | Value |
| --- | --- |
| Upstream | `sierra-research/tau2-bench`, tag `v0.2.0`, commit `f8de30c298689cbe0117d76a378e7315a17e5bd8` |
| Domain | `retail`, English, text only |
| Split | `project-self-split` (the pinned version ships no official split) |
| Seed | 42 |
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
| `dev.json` | 12 | `ed8a14196256125eb6a662624a7e01f5ab2703da902dceca44b140aab8b60e80` |
| `smoke.json` | 3 | `b0bee2b02250f7e4489d2e6d095c0da1c4ba365567978ae0be19f6b8166f6c28` |
| `heldout.json` | 20 | `bd45a305c4052dd6e8a853483298d2d5ec6ef0b988010e2cef9098c85b0c8ed5` |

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
