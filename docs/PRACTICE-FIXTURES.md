# Practice fixtures

These fixtures drive the offline loop (M0.2/M0.3). They are teaching devices,
not benchmark tasks: the real Retail tasks, policy and grader arrive at M1.1 and
are the only source for reported numbers.

Run one with:

```powershell
.venv/Scripts/python.exe -m agenteval demo --offline --fixture fixtures/order_cancel.json
```

| Fixture | What it teaches | Expected result |
| --- | --- | --- |
| `order_query_a.json` | the four message objects: user request, tool request with an id, tool result with the same id, public reply | `user_stop`, 1 tool call, 0 writes, ord-A still pending |
| `order_cancel.json` | identity check, two candidate orders, user changes target A→B, then confirms B | `user_stop`, 5 tool calls, 1 write, only ord-B cancelled |
| `order_retract_only.json` | user retracts; the agent tries to cancel anyway | tool refuses `confirmation_missing`, 0 writes |
| `order_wrong_target.json` | user confirms ord-A; the agent cancels ord-B | tool refuses `confirmation_missing`, 0 writes |
| `order_false_success.json` | the agent says "cancelled" without calling the tool | order still pending, 0 writes, graded FAIL with `claimed_success_without_write` |
| `order_unknown_tool.json` | the agent requests a tool that does not exist | `unknown_tool`, no handler runs |
| `order_bad_args.json` | wrong type, value outside the enum, missing required argument | three `invalid_arguments`, write attempts stay 0 |
| `order_turn_limit.json` | the agent loops on reads | `max_turns` after 3 turns, graded FAIL with `termination:max_turns` |
| `order_lost_receipt.json` | the write commits but the receipt is lost | one write, reconciliation `applied`, graded PASS |
| `order_failed_before_write.json` | the request never arrives | 0 writes, reconciliation `not_applied`, graded FAIL |
| `order_undetermined.json` | the write may have committed and the follow-up read also fails | one write, reconciliation `undetermined`, graded FAIL with `write_result_pending_verification` |

## Optional fixture fields

| Field | Meaning |
| --- | --- |
| `expect.statuses` / `expect.writes` | the business state a correct episode ends in; without it the demo runs but does not grade |
| `faults[]` | `{call_id, mode, note}` with `mode` in `drop_request` / `drop_receipt` |
| `limits` | tighten `max_turns` / `max_tool_calls` so a teaching case can reach them |

A fixture may only lower a limit below the config value; the config remains the
outer bound for a real run.

## The user intent fields

`confirm` and `retract` are the structured projection of what the user said. The
environment uses them to decide whether a write is authorised, and records the
event number that granted the confirmation. Keeping this explicit is what makes
"a confirmation for A cannot authorise B" checkable instead of a judgement call
about prose.

## Practice environment vs upstream

The practice environment **enforces** three conditions on a cancellation: a
verified customer, a `pending` order, and a live confirmation naming that order.

The upstream Retail tools do not enforce the confirmation condition themselves.
The upstream policy asks the agent to confirm, and the grader checks afterwards
whether it did. That gap is precisely what strategy V (M3.3) fills at the tool
boundary, and it is why the practice fixture can be stricter without
contradicting upstream behaviour.

Practice money is in USD to match upstream Retail; no practice value is quoted
in any report.
