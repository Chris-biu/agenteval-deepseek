# Upstream interface map (M1.1)

Pinned at `f8de30c298689cbe0117d76a378e7315a17e5bd8` (`v0.2.0`). Every path
below is relative to `vendor/tau2-bench`. Resolved and exercised by
`python -m agenteval probe`; raw output in `evidence/m1.1-probe-output.txt`.

## 1. Retail environment construction and reset

| | |
| --- | --- |
| Symbol | `tau2.domains.retail.environment.get_environment` |
| File | `src/tau2/domains/retail/environment.py:16` |
| Reset | `tau2.environment.environment.Environment.set_state` (`environment.py:263`) |
| Digest | `tau2.environment.environment.Environment.get_db_hash` (`environment.py:245`) |

```python
from tau2.registry import registry
env = registry.get_env_constructor("retail")()          # fresh DB from data/.../db.json
env.set_state(initialization_data=None, initialization_actions=None, message_history=[])
env.get_db_hash()   # b25c9cb2...  (pristine)
```

`get_environment(db=None)` loads `RetailDB` from `RETAIL_DB_PATH` when no db is
passed, so "reset" for this domain means "construct a new Environment". The
orchestrator does the same thing per trial via `Orchestrator._initialize_environment`
(`orchestrator/orchestrator.py:413`).

## 2. Policy text and tool catalogue

| | |
| --- | --- |
| Policy | `data/tau2/domains/retail/policy.md`, 6699 chars, via `RETAIL_POLICY_PATH` (`domains/retail/utils.py:5`) |
| Tools | `tau2.domains.retail.tools.RetailTools`, exposed by `Environment.get_tools` (`environment.py:77`) |
| User tools | none (`get_user_tools` raises `ValueError`; `run.py` catches it) |

15 tools: `calculate`, `cancel_pending_order`, `exchange_delivered_order_items`,
`find_user_id_by_name_zip`, `find_user_id_by_email`, `get_order_details`,
`get_product_details`, `get_user_details`, `list_all_product_types`,
`modify_pending_order_address`, `modify_pending_order_items`,
`modify_pending_order_payment`, `modify_user_address`,
`return_delivered_order_items`, `transfer_to_human_agents`.

```python
env.get_policy()          # full policy text, 6699 chars
[t.openai_schema["name"] for t in env.get_tools()]
```

## 3. Task set and its split

| | |
| --- | --- |
| Loader | `tau2.domains.retail.environment.get_tasks` (`domains/retail/environment.py:34`) |
| Model | `tau2.data_model.tasks.Task` (`data_model/tasks.py`) |
| Selection | `tau2.run.get_tasks` (`run.py:57`) |

114 tasks, ids `"0".."113"`, unique. **There is no official dev/test split in
this version**: `Task` has no split field, `tasks.json` has none (the only
occurrences of the word "split" are prose about splitting a payment), and
`get_tasks` simply slices `[:num_tasks]`. This project therefore builds its own
split and labels it `project-self-split` — see `manifests/` and §5 below.

## 4. Agent single-step interface

| | |
| --- | --- |
| Contract | `tau2.agent.base.BaseAgent.generate_next_message(message, state) -> (AssistantMessage, state)` (`agent/base.py:37`) |
| Init | `BaseAgent.get_init_state(message_history)` (`agent/base.py:55`) |
| Reference impl | `tau2.agent.llm_agent.LLMAgent` (`agent/llm_agent.py`) |

The contract takes **one** incoming user/tool message and returns **one**
assistant message. Tool execution and turn advancement belong to
`Orchestrator.step` (`orchestrator/orchestrator.py:284`), not to the agent. My
`agent/` layer implements the same shape (`step(visible_history, policy, tools)
-> AssistantTurn`); the adapter at M1.2 maps between them without adding a
second loop.

## 5. Official grading

| | |
| --- | --- |
| Entry | `tau2.evaluator.evaluator.evaluate_simulation(simulation, task, evaluation_type, solo_mode, domain)` (`evaluator/evaluator.py:26`) |
| Types | `EvaluationType`: `env, communicate, action, all, nl_assertions, all_with_nl_assertions` |
| Default | `EvaluationType.ALL` in `run_task` |

Short-circuits to `reward=0.0` when the simulation ended with `MAX_STEPS` or
`TOO_MANY_ERRORS`, before any comparison runs. That is the upstream counterpart
of this project's rule that a limit-terminated episode is a failed trial.

## Task split (project self-split)

No official split exists, so the rules were fixed before any baseline run:

1. group tasks sharing the same sorted set of expected action names (50 groups;
   sizes 25×1, 14×2, 3×3, 2×4, 2×5, 2×7, 1×9, 1×11);
2. order groups by signature, shuffle with `Random("42:groups")`;
3. assign whole groups to dev (12) then held-out (20); leftovers unused;
4. draw 3 smoke ids from dev with `Random("42:smoke")`;
5. store ids numerically sorted, UTF-8, LF, no timestamps.

Whole-group assignment keeps template variants out of both pools at once
(`test_group_variants_never_straddle_the_boundary`). Only ids and counts are
written; held-out content is not read before M4.1.

| File | Count | SHA-256 |
| --- | --- | --- |
| `manifests/dev.json` | 12 | `ed8a14196256125eb6a662624a7e01f5ab2703da902dceca44b140aab8b60e80` |
| `manifests/smoke.json` | 3 | `b0bee2b02250f7e4489d2e6d095c0da1c4ba365567978ae0be19f6b8166f6c28` |
| `manifests/heldout.json` | 20 | `bd45a305c4052dd6e8a853483298d2d5ec6ef0b988010e2cef9098c85b0c8ed5` |

dev `[2, 5, 19, 28, 31, 32, 33, 35, 39, 43, 45, 51]`, smoke `[28, 31, 51]`,
held-out `[10, 23, 44, 61, 64, 73, 76, 81, 82, 83, 84, 87, 88, 89, 90, 92, 108, 109, 110, 113]`.

`python -m agenteval manifests verify` asserts no duplicates, smoke ⊂ dev,
dev ∩ held-out = ∅, counts 12/3/20 and that every id exists in the task set.

## Reset evidence, and a caveat worth knowing

All 114 retail tasks have an **empty** `initial_state`
(`initialization_data`, `initialization_actions` and `message_history` are all
absent). Task differences live in `user_scenario` and `evaluation_criteria`, not
in a per-task database. Consequences:

- resetting any task twice returns the same digest — true, but trivially so,
  because every reset returns the pristine DB `b25c9cb2…`;
- the meaningful check is that a **write** moves the digest and a **reset
  restores** it. `reset_after_write` proves exactly that on task 28:

| Step | Digest |
| --- | --- |
| pristine | `b25c9cb211f5efcaee5dd646054a73c4a9f43f4f5acc32c10713cd9f9ac20e9c` |
| after `cancel_pending_order("#W5918442")` | `d10d0dcb1a28bc86b1cb44fe6d0012654ceb2fd2d28d1a1e528909d8393b9ec3` |
| after a fresh reset | `b25c9cb211f5efcaee5dd646054a73c4a9f43f4f5acc32c10713cd9f9ac20e9c` |

This must be stated in the final report: for this domain, "environment reset" is
"new Environment from db.json", and no trial inherits state from another.
