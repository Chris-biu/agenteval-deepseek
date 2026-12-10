# Upstream pin and install record

The benchmark is used as a fixed dependency, not as a moving target. Tools,
policy text, task data and graders are all versioned together, so every result
in this repository is tied to one commit.

| Field | Value |
| --- | --- |
| Repository | `https://github.com/sierra-research/tau2-bench.git` |
| Tag | `v0.2.0` |
| Commit | `f8de30c298689cbe0117d76a378e7315a17e5bd8` |
| Local path | `vendor/tau2-bench` (git-ignored, re-cloneable) |
| Package | `tau2` 0.2.1.dev0 (editable) |
| Declared Python | `>=3.10` (`pyproject.toml`) |
| Python used here | 3.13.14 in `.venv` |

## Reproduce the checkout

```powershell
git clone --branch v0.2.0 --single-branch https://github.com/sierra-research/tau2-bench.git vendor/tau2-bench
git -C vendor/tau2-bench rev-parse HEAD
# f8de30c298689cbe0117d76a378e7315a17e5bd8
```

`python -m agenteval doctor` compares the checkout against the pin on every run
and fails if they diverge. It reads `.git/HEAD` directly, so it also works
offline.

## Install as the upstream README instructs

Upstream `README.md` (same commit) says: create an environment with Python 3.10+,
then `pip install -e .`. That enables the `tau2` command. Data is read from
`vendor/tau2-bench/data` because the install is editable, so `TAU2_DATA_DIR` is
not needed.

```powershell
.venv/Scripts/python.exe -m pip install -e vendor/tau2-bench
.venv/Scripts/tau2.exe check-data
# tau2 Data Directory Checker
# Data directory: ...\by deepseek\vendor\tau2-bench\data
# Data directory exists
```

## Facts recorded at M0.1

These were confirmed while choosing the interpreter. The full five-entry-point
map with paths, symbols and call examples is `evidence/upstream.md` (M1.1).

- `tau2.registry.registry.get_domains()` returns `airline, mock, retail, telecom, telecom-workflow`.
- Retail task file `data/tau2/domains/retail/tasks.json` holds 114 tasks with keys
  `id, description, user_scenario, initial_state, evaluation_criteria`.
- Retail assets live beside it: `policy.md`, `db.json`.
- Task content includes `evaluation_criteria` (expected actions and reward basis).
  It must never reach the agent; M1.1/M1.2 add the leak test.
- There is **no official dev/test split** in v0.2.0, and every retail task has an
  empty `initial_state`. The project therefore self-splits and labels results
  `project-self-split`; see `evidence/upstream.md` §"Task split".

## Version drift policy

Changing the pin requires a written change record (old value, new value, reason,
affected runs) and a re-run of any group whose numbers are reported. Do not
`git pull` inside `vendor/tau2-bench`.
