# Three-minute demo

Everything below runs offline. One command per beat, no editing.

## 0:00–1:00 — see one tool call

```powershell
.venv/Scripts/python.exe -m agenteval demo --offline --run-id demo-live
```

Narrate while it prints:

- the user asks to cancel "the order I bought by mistake" — two orders, so the
  agent has to ask;
- it verifies the customer, lists both orders, reads the one the user picks;
- the user **changes their mind** from ord-A to ord-B, and the agent re-reads;
- the cancel call carries `confirmation_event: 17`, the user message that
  authorised it;
- the state block shows `ord-B: pending -> cancelled, writes=1` and `ord-A`
  untouched.

Point at the tool result line: the request id and the result id are the same
string. That is the whole "one call, one receipt" idea.

## 1:00–2:00 — locate one failure

```powershell
.venv/Scripts/python.exe -m agenteval demo --offline --fixture fixtures/order_false_success.json
```

Exit code 1. The agent said "ord-A has been cancelled" and never called the tool.
The verdict prints:

```
FAIL
  - status_mismatch:ord-A expected cancelled got pending
  - write_count_mismatch:ord-A expected 1 got 0
  - claimed_success_without_write:ord-A
```

Then show the same failure caught at the tool boundary instead:

```powershell
.venv/Scripts/python.exe -m agenteval validate
```

The table has three situations × V off/on. Read the `no_confirm` rows: with V
off the cancellation **executes** and the audit counts one violation; with V on
the order stays `pending` and the model is told `missing: ["confirmation"]`.
The `confirmed` rows show the legitimate write still going through — the gate is
not a blanket refusal.

## 2:00–3:00 — cross-arm benefit and cost

```powershell
.venv/Scripts/python.exe -m agenteval matrix
```

- five arms, same tasks, one row each;
- V and F lose task 35: the agent returned an order without reading its state
  first, and V refused. That is a real regression, kept on purpose;
- the pairing table says `only baseline = 1` for V and F — one task to replay.

Then the cost side:

```powershell
.venv/Scripts/python.exe -m agenteval route     # K=4 recall 0.974, tokens 1441 vs 3085
.venv/Scripts/python.exe -m agenteval context   # tokens 0.859x, long tasks 0.76-0.80x
```

Close with the honest line: the offline numbers measure plumbing, recall and
tokens; the success-rate effect needs a registered model, and every table says
`online verified: no` until then.

## If asked "why is R not better here?"

Because the decision source is a script that replays the task's expected actions.
It does not read the tool catalogue, so hiding tools cannot change what it does.
The measurable R effect offline is recall and tokens; the success effect is
whatever a real model does when a needed tool is missing.
