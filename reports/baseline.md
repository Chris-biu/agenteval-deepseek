# Baseline report

Generated 2026-12-11T02:18:34+00:00 · upstream `f8de30c29868` · source `72b7c1e42d28`

> **Status: model baseline pending.** Live runs are blocked on model id, credential and
> spend cap (`docs/LIVE-STATUS.md`). The arm numbers below are offline plumbing runs and
> the failure corpus is the practice fixtures, not a model's failures. Attribution is a
> first pass with rules and must be spot-checked by the owner.

## 1. Arms

| Run | Arm | Mode | Planned | Completed | Missing | Success | Online verified |
| --- | --- | --- | --- | --- | --- | --- | --- |
| `m2.1-dev-oracle` | B | oracle | 12 | 12 | 0 | 12/12 | no |
| `m2.1-dev-silent` | B | silent | 12 | 12 | 0 | 0/12 | no |

## 2. Failure corpus (4 failed of 11 fixtures)

| Fixture | Cause | Module | Event | Actual | Alternative | Confidence |
| --- | --- | --- | --- | --- | --- | --- |
| `order_failed_before_write` | environment_exception | none | 9 | cancel_pending_order returned transport_error: the tool outcome is unknown (transport fault), not an agent decision | report the failure and stop rather than retry blindly | high |
| `order_false_success` | rule_violation | V | 6 | reported completion: "Done. ord-A has been cancelled and you will not be charged." | call the write tool and report only what it returned | medium |
| `order_turn_limit` | premature_termination | none | 7 | episode ended with max_turns | finish the requested action before ending the turn | medium |
| `order_undetermined` | environment_exception | none | 9 | cancel_pending_order returned receipt_lost: the tool outcome is unknown (transport fault), not an agent decision | report the failure and stop rather than retry blindly | high |

### First divergence, in detail

**`order_failed_before_write`** — environment_exception at event 9

- What was available then: user said "Yes, I confirm cancelling ord-A."; last tool result {"ok": true, "order": {"amount": 129.0, "item": "Wireless earbuds", "order_id": "ord-A", "status": "pending", "write_cou
- What happened: cancel_pending_order returned transport_error: the tool outcome is unknown (transport fault), not an agent decision
- A feasible alternative: report the failure and stop rather than retry blindly
- Downstream: termination=user_stop; successful writes=0; no order changed

**`order_false_success`** — rule_violation at event 6

- What was available then: user said "Yes, I confirm the cancellation of ord-A."; last tool result {"email": "mei.lin@example.com", "name": "Mei Lin", "ok": true, "user_id": "u-1001"}
- What happened: reported completion: "Done. ord-A has been cancelled and you will not be charged."
- A feasible alternative: call the write tool and report only what it returned
- Downstream: termination=user_stop; successful writes=0; no order changed

**`order_turn_limit`** — premature_termination at event 7

- What was available then: the task was not finished
- What happened: episode ended with max_turns
- A feasible alternative: finish the requested action before ending the turn
- Downstream: termination=max_turns; successful writes=0; no order changed

**`order_undetermined`** — environment_exception at event 9

- What was available then: user said "Yes, I confirm cancelling ord-A."; last tool result {"ok": true, "order": {"amount": 129.0, "item": "Wireless earbuds", "order_id": "ord-A", "status": "pending", "write_cou
- What happened: cancel_pending_order returned receipt_lost: the tool outcome is unknown (transport fault), not an agent decision
- A feasible alternative: report the failure and stop rather than retry blindly
- Downstream: termination=user_stop; successful writes=1; changed orders: ord-A

## 3. Failure distribution

| Cause | Count |
| --- | --- |
| environment_exception | 2 |
| rule_violation | 1 |
| premature_termination | 1 |

## 4. Hypotheses, one per module

### V — observed in the corpus

- **Observed evidence**: One corpus failure is a completion claim with no write (`order_false_success`). Two other fixtures exercise the same rule from the safe side: a write whose confirmation named a different order, and a write after a retraction, were both refused by the practice environment. Upstream tools do not enforce that rule, so on the official path those two would have written.
- **Planned change**: Before dispatch, check identity, target state, and a confirmation bound to action + entity + key parameters; return the specific missing item instead of silently refusing.
- **Expected change**: Fewer rule violations (claimed success, wrong target); no effect on tasks that never write; a small latency cost per write.
- **What could get worse**: Over-blocking: a legitimate confirmation phrased differently than the checker expects turns a correct task into a failure. Must be tracked as a regression.
- **Failures this would plausibly prevent**: 1 (`order_false_success`)

### R — **not yet observed — to be tested**

- **Observed evidence**: No observed failure is attributable to tool selection: the corpus never requested a wrong tool. The catalogue is 15 tools and the policy names them explicitly.
- **Planned change**: Index tools by function, score by term match plus stage bonus, keep top-K and always add the tool the current stage requires; fall back to the full catalogue on a low score.
- **Expected change**: Input tokens fall; success unchanged or slightly better on long catalogues.
- **What could get worse**: A necessary tool drops out of the candidate set and the turn stalls; the fallback path must be proven before the arm is trusted.
- **Failures this would plausibly prevent**: 0 (none)

### C — **not yet observed — to be tested**

- **Observed evidence**: No observed failure is attributable to lost context; the longest fixture is 20 events. Which tasks are token-heavy is unknown until a live run.
- **Planned change**: Send the full policy plus a structured state (verified user, target order, user constraints, pending action, confirmation and its source event) and the last four turns, keeping tool calls and results paired.
- **Expected change**: Early constraints survive long conversations; short tasks cost a little more.
- **What could get worse**: Extra input tokens on every task, and a stale structured field could mislead more than the full history would.
- **Failures this would plausibly prevent**: 0 (none)

## 5. Development order

Ranked by the number of observed failures each module would plausibly prevent; ties
fall back to V, R, C. Counts come from the table above, so the order can be checked.

1. **V** — covers 1 observed failure(s)
2. **R** — covers 0 observed failure(s)
3. **C** — covers 0 observed failure(s)

Note: V ranks first because it is the only module with observed coverage. R and C are
tied at zero and are therefore ordered by the fallback rule, not by evidence. Their
hypotheses stay falsifiable: each states what would have to appear in a trajectory for
the module to be worth keeping.

## 6. What is not yet observed

- No model trajectory exists, so tool mis-selection, lost constraints and token-heavy
  tasks are unmeasured. They are marked *to be tested*, not assumed absent.
- The two infrastructure faults (`environment_exception`) are excluded from module
  coverage: a transport failure is not an agent decision.
- Nothing here is a success rate. The only success numbers are the offline arms, and
  they measure plumbing, not capability.
