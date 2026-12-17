# Production hardening

Date: 2026-12-17. Implementer: deepseek. Owner instruction: decide everything
here, with a production agent standard as the bar.

## What changed

Five things a production tool-calling agent needs that the prototype did not have.

### 1. Exactly-once tool execution

Upstream executes every tool call the agent emits and keeps no cache keyed by
call id (`evidence/m1.2-adapter-smoke.md`). A model that re-emits an id would
write twice. `adapters/at_most_once.py` now wraps the environment for **every**
arm: the first call executes and is cached, a later call with the same id returns
the cached receipt with a fresh timestamp and does not touch the database.

| Test | Asserts |
| --- | --- |
| `test_repeated_call_id_executes_once_and_replays_the_receipt` | two answers, identical content, `duplicate_calls == 1` |
| `test_distinct_call_ids_still_execute_independently` | different ids both execute |

The ledger sits outside the strategy switches, so it cannot confound the arms: it
is a platform property, not an experiment variable.

### 2. Cost accounting and a hard cap

- `budget.prices.input_per_1k` / `output_per_1k` are now part of the config; a
  live config without them is rejected at load time, because without a price the
  cap cannot be enforced.
- `cost` is computed per trial from the token usage the client recorded.
- The runner stops when `spent >= budget.max_total` (`stopped: budget`), and stops
  when a trial's cost is unknown while a cap is set (`stopped: unknown_cost`) —
  an unknown price is never treated as free.

| Test | Asserts |
| --- | --- |
| `test_the_budget_stops_the_run` | 0.6 + 0.6 ≥ 1.0 stops before the third trial |
| `test_an_unknown_cost_stops_further_spending` | one trial then stop, reason `unknown_cost` |
| `test_usage_and_the_online_flag_are_recorded` | cost equals prices × tokens, not `None` |

### 3. Retries, with a boundary

Two separate policies, both bounded:

- **trial retries** (`retry.max_attempts`): only for `failure_kind=infrastructure`.
  A business failure (`completed, success=0`) and a protocol failure (leak check)
  are never retried. Each attempt keeps its own record and trace; the latest
  attempt per `(task, trial)` is the one statistics count.
- **model call retries** (`retry.model_retries`, exponential backoff): only for
  transient provider errors (408/409/425/429/5xx, timeout, connection). An auth or
  bad-request error is not retried. litellm's own retry is disabled
  (`num_retries=0`) so there is one policy, in one place.

| Test | Asserts |
| --- | --- |
| `test_an_infrastructure_failure_is_retried_and_counted_once` | attempts 1 missing, 2 completed; report counts one trial |
| `test_a_business_failure_is_not_retried` | attempts == 1 |
| `test_attempts_are_bounded_and_resume_skips_an_exhausted_trial` | two attempts, then skipped |
| `test_a_transient_provider_error_is_retried` | one retry, then success |
| `test_retries_are_bounded_and_raise_model_error` | two retries, then `ModelError` |

### 4. Failure taxonomy in the records and the report

Every record carries `failure_kind` (`infrastructure` / `protocol` / `business` /
null). The report splits missing trials by cause, so an infrastructure outage is
never read as a model failure.

### 5. Credential hygiene

Secrets are read only from the environment, never stored on the config object,
never printed. Three tests pin it with a distinctive sentinel value:

- `test_the_secret_value_is_not_in_the_config_object`
- `test_doctor_prints_presence_not_the_value`
- `test_a_rejected_config_does_not_echo_the_secret`

## Decisions taken under this instruction

| Decision | Value | Why |
| --- | --- | --- |
| Public task lists | frozen as `manifests/*.json`, hashed in `FREEZE.json` | they are the shared contract; changing them invalidates every number |
| Selection basis | task ids only | answer data must not choose the list |
| Duplicate calls | platform-level receipt cache, all arms | exactly-once is not the model's job |
| Retry scope | infrastructure only | a business failure is an answer |
| Unknown cost | treated as cap reached | spending blind is worse than stopping |
| Live config without prices | rejected | a cap in money is unenforceable without a price |
| Concurrency | sequential | 100 trials is minutes; a parallel runner adds failure modes for no benefit yet |

## State

`pytest`: **210 passed**. Five-arm dev matrix unchanged (B/R/C 12/12, V/F 8/12) —
the ledger and retry logic do not touch legitimate trajectories. The live chain
is still exercised against the local stub only; the remaining inputs are model
ids, a credential and a price table (`docs/LIVE-STATUS.md`).
