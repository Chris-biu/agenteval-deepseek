# Live run runbook

Operating procedure for a paid run. Everything here is decided; nothing waits for
a further approval. The only input still missing is the exported credential.

## 0. Pre-flight (2 minutes, no spend)

```powershell
# 1. config is committed: configs/live.json
#    model deepseek-flash for both roles, prices 0.002/0.008 per 1k,
#    cap 50 CNY, retry 2/2/1s - all already set

# 2. the one remaining step: the credential (or a root .env with the same line)
$env:DEEPSEEK_API_KEY = "..."

# 3. the gate: every missing item is listed at once, exit code 1 if anything is missing
.venv/Scripts/python.exe -m agenteval doctor --config configs/live.json
```

`doctor` must print `verdict ok`. If it does not, nothing below will run.

## 1. Smoke first (3 trials, ~1 minute of spend)

```powershell
.venv/Scripts/python.exe -m agenteval smoke --mode live --config configs/live.json --run-id m1.2-live
```

Read three things before continuing:

- `online_verified=True` in the summary;
- `reward` per task and `leak=clean`;
- `input_tokens` / `output_tokens` present.

Then estimate the matrix: `mean cost per smoke trial × 100 trials × 1.25`. If
that exceeds `budget.max_total`, lower the trial count or raise the cap — do not
start the matrix on a cap that cannot finish.

## 2. The five-arm matrix

```powershell
foreach ($arm in "b","r","c","v","f") {
  .venv/Scripts/python.exe -m agenteval run --config "configs/arms-live/$arm.json" `
    --manifest manifests/heldout.json --run-id "m4.1-heldout-$arm" --mode live
}
.venv/Scripts/python.exe -m agenteval matrix --prefix m4.1-heldout
```

Each arm is one config file; nothing else differs. The held-out list stays as
frozen in `manifests/FREEZE.json`.

## 3. What stops a run, and what to do

| Stop | Meaning | Action |
| --- | --- | --- |
| `stopped budget` | cumulative cost reached `budget.max_total` | raise the cap deliberately or stop; `resume` continues where it left off |
| `stopped unknown_cost` | a trial had no computable cost while a cap is set | fix `budget.prices`; the run refuses to spend blind |
| `stopped limit` | `--limit N` reached | `resume` |
| trial `missing`, `failure_kind=infrastructure` | provider 5xx / timeout after `retry.model_retries` | retried up to `retry.max_attempts`; `resume` retries what is left |
| trial `missing`, `failure_kind=protocol` | leak check failed | **do not resume blindly**; inspect `trace.jsonl` — something put grading data in the prompt |
| `ModelError: AuthenticationError` | bad or missing key | not retried by design; fix the credential |

Resume never re-executes a finished trial and never double-counts a retried one:
the latest attempt per `(task, trial)` is the record that counts.

## 4. Where things live

| Path | Contents |
| --- | --- |
| `runs/<run_id>/plan.json` | the plan written before the first trial: config digest, manifest hash, seed, model, attempts |
| `runs/<run_id>/trials/<task>/trial-N/attempt-M/record.json` | one record per attempt; the latest counts |
| `runs/<run_id>/trials/.../trace.jsonl` | the full message and tool-event trace |
| `runs/<run_id>/index.jsonl` | derived index; safe to delete and rebuild with `resume` or `report` |
| `reports/<run_id>.md` | rebuilt from raw records, never from the index |

Rebuild anything from records: `report --run-id <id>`. Nothing needs a database.

## 5. Before reporting a number

1. `online_verified` is true for every row you quote;
2. the row is in `reports/comparison/trials.csv` and the conditions match the
   other side (`compare` exits 0);
3. token and cost coverage is stated (`known/total`);
4. the held-out disclosure travels with the number: 7 of 20 held-out tasks share
   a template with dev (`evidence/upstream.md`).

## 6. Decisions already made (so a run does not need to re-litigate them)

- **Task lists are frozen.** `manifests/*.json` as hashed in `FREEZE.json`.
- **Selection is ids only.** No task content, no evaluation criteria.
- **Exactly-once is a platform guarantee.** Duplicate call ids replay the cached
  receipt (`adapters/at_most_once.py`), in every arm.
- **Retries are for infrastructure only.** A business failure is an answer.
- **Unknown cost is treated as budget exhausted**, never as free.
- **The cap is money, not tokens.** A live config without `budget.prices` is
  rejected at load time.
- **Model: `deepseek-flash` for both roles**, temperature 0.0. Prices are the
  published peak cache-miss rates (2 / 8 CNY per 1M), the conservative bound.
- **Cap: 50 CNY**, ten times the ~5 CNY estimate for 100 trials at the measured
  prompt volume.
- **Credential: `DEEPSEEK_API_KEY`**, exported or in a project-root `.env`
  (an exported variable wins over the file).
