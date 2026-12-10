# V coverage: which writes are gated

The upstream policy (`data/tau2/domains/retail/policy.md`, line 16) says: *before
taking any action that updates the database (cancel, modify, return, exchange),
you must list the action details and obtain explicit user confirmation (yes)*.
Line 6 adds: *authenticate the user identity … even when the user already
provides the user id*.

V turns both into a gate. Coverage is listed honestly: the first row is tested
end to end against the real environment; the rest are mapped and gated by the
same code, but only the cancel path has scenario evidence.

| Tool | Entity | Required visible state | Identity | Confirmation | Evidence |
| --- | --- | --- | --- | --- | --- |
| `cancel_pending_order` | `order_id` | `pending` | yes | yes | six-scenario matrix, `evidence/m3.3-v.md` |
| `modify_pending_order_items` | `order_id` | `pending` | yes | yes | mapped only |
| `modify_pending_order_payment` | `order_id` | `pending` | yes | yes | mapped only |
| `modify_pending_order_address` | `order_id` | `pending` | yes | yes | mapped only |
| `return_delivered_order_items` | `order_id` | `delivered` | yes | yes | mapped only |
| `exchange_delivered_order_items` | `order_id` | `delivered` | yes | yes | mapped only |
| `modify_user_address` | `user_id` | — | yes | yes | mapped only |

Not gated: `transfer_to_human_agents` (no database write), and every read tool.

## What "confirmation" means here

A confirmation is a user message that

1. contains an affirmative token (`yes`, `confirm`, `go ahead`, `please do`, …),
2. does not also contain a retraction token (`no`, `actually`, `instead`, …),
3. names the entity, either directly or by replying to the agent's last proposal
   that named exactly one entity.

It is bound to `(action, entity)`. A confirmation for order A cannot authorise
order B, and a confirmation to *cancel* cannot authorise a *return* of the same
order.

## Known failure modes

| Mode | Effect | Why it is acceptable for now |
| --- | --- | --- |
| Unrecognised phrasing | false block: a real confirmation is not seen | counted as a regression; the block names `confirmation` so the agent can ask again |
| Ambiguous proposal | `confirmation_action` block | V refuses to guess which action the user agreed to |
| Never reading the order | `order_state_unknown` block | V will not assume `pending`; the policy requires checking the state anyway |

## Why the gate sits at the environment boundary

The orchestrator executes whatever the agent emits. Intercepting inside the agent
would mean silently dropping a call, and the model would never learn why. At the
environment boundary the refusal is a normal tool message with `error=True`, so
the model sees the named missing item and can fix it — the behaviour the plan
asks for ("条件不足时返回具体缺项，交回 Agent 继续").

## Side effect on the official DB check

The upstream DB check rebuilds the predicted database by replaying the
trajectory and asserting identical tool responses. A refused call cannot be
replayed, so `eval/guarded_eval.py` scores from the live database instead,
keeping the upstream action and communicate checks and the same reward-basis
multiplication. It is used only when the replay raises, and
`test_fallback_matches_the_official_db_check_when_nothing_is_blocked` pins it to
the official result on a run where nothing was blocked.
