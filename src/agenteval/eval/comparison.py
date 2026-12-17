"""Export and compare per-trial tables across implementations.

The column contract is fixed by the handover, so the other implementation's
export can be dropped in without translation:

    implementation,run_id,arm,task_id,trial,status,reward,success,termination,
    tool_calls,input_tokens,output_tokens,cost,currency,latency_ms,trace_path

Comparison rules:

* keys are ``(arm, task_id, trial)`` and must be unique on each side;
* the join is an outer join, so a trial missing on one side is reported, not
  dropped;
* success is counted over the **union of planned keys**, so a missing trial can
  never look like a success on either side;
* public conditions (upstream commit, manifest hash, model, seed) are compared
  first, and any difference is listed rather than silently ignored.
"""

from __future__ import annotations

import csv
import io
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Iterable

from ..version import PROJECT_ROOT
from .report import build_report
from .runner import RunPlan
from .store import RunStore

COLUMNS = (
    "implementation",
    "run_id",
    "arm",
    "task_id",
    "trial",
    "status",
    "reward",
    "success",
    "termination",
    "tool_calls",
    "input_tokens",
    "output_tokens",
    "cost",
    "currency",
    "latency_ms",
    "trace_path",
)

STATUSES = ("completed", "missing")


class ComparisonError(ValueError):
    pass


def _cell(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, float):
        return f"{value:.6g}"
    return str(value)


def export_trials(run_ids: dict[str, str], out_dir: str | Path) -> Path:
    """Write trials.csv plus the conditions and column notes beside it."""
    target = Path(out_dir)
    target.mkdir(parents=True, exist_ok=True)
    rows: list[dict[str, Any]] = []
    arms_detail: dict[str, Any] = {}
    manifests: set[str] = set()
    digests: set[str] = set()
    seeds: set[str] = set()
    models: set[str] = set()
    upstream: set[str] = set()
    damaged: list[dict[str, Any]] = []

    for arm, run_id in run_ids.items():
        store = RunStore(PROJECT_ROOT / "runs" / run_id)
        plan = RunPlan.from_dict(store.load_plan())
        records, problems = store.read_records()
        by_key = {(record["task_id"], int(record["trial"])): record for record in records}

        for task_id, trial in plan.keys():
            record = by_key.get((task_id, trial))
            if record is None:
                rows.append(
                    {
                        "implementation": "deepseek",
                        "run_id": run_id,
                        "arm": arm,
                        "task_id": task_id,
                        "trial": trial,
                        "status": "missing",
                        "reward": None,
                        "success": None,
                        "termination": None,
                        "tool_calls": None,
                        "input_tokens": None,
                        "output_tokens": None,
                        "cost": None,
                        "currency": plan.currency,
                        "latency_ms": None,
                        "trace_path": "",
                    }
                )
                continue
            rows.append({column: record.get(column) for column in COLUMNS})

        arms_detail[arm] = {
            "run_id": run_id,
            "mode": plan.mode,
            "seed": plan.seed,
            "trials": plan.trials,
            "manifest": plan.manifest,
            "manifest_sha": plan.manifest_sha,
            "config_digest": plan.config_digest,
            "model": plan.model,
        }
        # the plan is the authority; records may add detail if they carry it
        manifests.add(plan.manifest_sha)
        digests.add(plan.config_digest)
        seeds.add(str(plan.seed))
        if plan.model:
            models.add(str(plan.model))
        for record in records:
            if record.get("upstream_commit"):
                upstream.add(str(record["upstream_commit"]))
            if record.get("model"):
                models.add(str(record["model"]))
        damaged.extend(problems)

    if not upstream:
        from ..version import UPSTREAM_COMMIT

        upstream.add(UPSTREAM_COMMIT)

    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=list(COLUMNS), lineterminator="\n")
    writer.writeheader()
    for row in rows:
        writer.writerow({key: _cell(value) for key, value in row.items()})
    path = target / "trials.csv"
    path.write_text(buffer.getvalue(), encoding="utf-8", newline="\n")

    summary = {
        "implementation": "deepseek",
        "rows": len(rows),
        "by_arm": {
            arm: {
                "planned": sum(1 for row in rows if row["arm"] == arm),
                "completed": sum(
                    1 for row in rows if row["arm"] == arm and row["status"] == "completed"
                ),
                "success": sum(
                    1 for row in rows if row["arm"] == arm and row.get("success") == 1
                ),
            }
            for arm in run_ids
        },
        "conditions": {
            "implementation": ["deepseek"],
            "arms": sorted(run_ids),
            "upstream_commits": sorted(upstream),
            "manifest_shas": sorted(manifests),
            "config_digests": sorted(digests),
            "seeds": sorted(seeds),
            "models": sorted(models),
            "arms_detail": arms_detail,
            "online_verified": False,
            "damaged_records": damaged,
        },
        "columns": list(COLUMNS),
    }
    (target / "summary.json").write_text(
        json.dumps(summary, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    (target / "columns.md").write_text(
        "# Column notes\n\n"
        + "\n".join(f"- `{column}`" for column in COLUMNS)
        + "\n\nEmpty cells mean unknown or not applicable, never zero.\n"
        + "Token and cost totals are only comparable when coverage matches.\n",
        encoding="utf-8",
    )
    return path


def load_trials(path: str | Path) -> list[dict[str, Any]]:
    file = Path(path)
    if file.is_dir():
        file = file / "trials.csv"
    with file.open(encoding="utf-8", newline="") as handle:
        reader = csv.DictReader(handle)
        missing = [column for column in COLUMNS if column not in (reader.fieldnames or [])]
        if missing:
            raise ComparisonError(f"{file}: missing columns {missing}")
        rows = []
        for raw in reader:
            row = dict(raw)
            row["trial"] = int(row["trial"]) if row.get("trial") else None
            for numeric in ("reward", "cost", "latency_ms"):
                row[numeric] = float(row[numeric]) if row.get(numeric) not in (None, "") else None
            for integer in ("success", "tool_calls", "input_tokens", "output_tokens"):
                row[integer] = int(row[integer]) if row.get(integer) not in (None, "") else None
            if row["status"] not in STATUSES:
                raise ComparisonError(f"{file}: unknown status {row['status']!r}")
            rows.append(row)
    return rows


def _key(row: dict[str, Any]) -> tuple[str, str, int]:
    return (str(row["arm"]), str(row["task_id"]), int(row["trial"]))


def check_conditions(left: dict[str, Any], right: dict[str, Any]) -> list[str]:
    """Return the public conditions that differ. Empty means comparable.

    These are the fields the handover says must match before any number is
    compared: the upstream commit, the task list, the model, the seed. A
    difference is reported, never averaged away.
    """
    problems: list[str] = []

    def compare(field: str, label: str, required: bool = True) -> None:
        left_value = left.get(field)
        right_value = right.get(field)
        if isinstance(left_value, list):
            left_value = sorted(str(item) for item in left_value)
        if isinstance(right_value, list):
            right_value = sorted(str(item) for item in right_value)
        if required and (not left_value or not right_value):
            problems.append(f"{label} is missing on at least one side")
            return
        if left_value != right_value:
            problems.append(f"{label} differs: {left_value} vs {right_value}")

    compare("upstream_commits", "upstream commit")
    compare("manifest_shas", "task list hash")
    compare("seeds", "seed")
    compare("models", "model", required=False)
    return problems


def _index(rows: Iterable[dict[str, Any]], side: str) -> dict[tuple[str, str, int], dict[str, Any]]:
    indexed: dict[tuple[str, str, int], dict[str, Any]] = {}
    for row in rows:
        key = _key(row)
        if key in indexed:
            raise ComparisonError(f"{side} has a duplicate key {key}")
        indexed[key] = row
    return indexed


def compare_tables(left: list[dict[str, Any]], right: list[dict[str, Any]]) -> dict[str, Any]:
    left_index = _index(left, "left")
    right_index = _index(right, "right")
    keys = sorted(set(left_index) | set(right_index))

    cells = {
        "both": 0,
        "only_left": 0,
        "only_right": 0,
        "neither": 0,
        "left_missing": 0,
        "right_missing": 0,
        "both_missing": 0,
    }
    paired_rows = []
    for key in keys:
        left_row = left_index.get(key)
        right_row = right_index.get(key)
        left_done = left_row is not None and left_row["status"] == "completed"
        right_done = right_row is not None and right_row["status"] == "completed"
        left_ok = left_done and left_row.get("success") == 1
        right_ok = right_done and right_row.get("success") == 1

        if left_row is None and right_row is None:  # pragma: no cover - impossible
            verdict = "both_missing"
        elif left_row is None:
            verdict = "left_missing"
        elif right_row is None:
            verdict = "right_missing"
        elif left_row["status"] == "missing" and right_row["status"] == "missing":
            verdict = "both_missing"
        elif left_row["status"] == "missing":
            verdict = "left_missing"
        elif right_row["status"] == "missing":
            verdict = "right_missing"
        elif left_ok and right_ok:
            verdict = "both"
        elif left_ok:
            verdict = "only_left"
        elif right_ok:
            verdict = "only_right"
        else:
            verdict = "neither"
        cells[verdict] += 1
        paired_rows.append(
            {
                "arm": key[0],
                "task_id": key[1],
                "trial": key[2],
                "verdict": verdict,
                "left_reward": left_row.get("reward") if left_row else None,
                "right_reward": right_row.get("reward") if right_row else None,
            }
        )

    total = len(keys)
    left_success = sum(1 for row in left_index.values() if row.get("success") == 1)
    right_success = sum(1 for row in right_index.values() if row.get("success") == 1)
    common_completed = sum(
        1
        for key in keys
        if left_index.get(key, {}).get("status") == "completed"
        and right_index.get(key, {}).get("status") == "completed"
    )
    return {
        "keys": total,
        "cells": cells,
        "left": {
            "rows": len(left_index),
            "success": left_success,
            "conservative_success": left_success / total if total else 0.0,
        },
        "right": {
            "rows": len(right_index),
            "success": right_success,
            "conservative_success": right_success / total if total else 0.0,
        },
        "common_completed": common_completed,
        "paired": paired_rows,
    }


def render_comparison(
    result: dict[str, Any],
    left_label: str,
    right_label: str,
    problems: list[str] | None = None,
) -> str:
    cells = result["cells"]
    lines = ["# Paired comparison", ""]
    if problems:
        lines.extend(
            [
                "> **NOT COMPARABLE.** The two sides differ on conditions that must match.",
                "> The numbers below are shown for diagnosis only and must not be reported.",
                "",
                "| Condition problem |",
                "| --- |",
                *[f"| {problem} |" for problem in problems],
                "",
            ]
        )
    else:
        lines.extend(
            [
                "> Public conditions match (upstream commit, task list, seed).",
                "",
            ]
        )
    lines.extend(
        [
            f"Left: **{left_label}** · Right: **{right_label}** · keys {result['keys']}",
            "",
            "| Metric | Left | Right |",
            "| --- | --- | --- |",
            f"| Rows | {result['left']['rows']} | {result['right']['rows']} |",
            f"| Success | {result['left']['success']} | {result['right']['success']} |",
            f"| Conservative success (over {result['keys']} keys) | "
            f"{result['left']['conservative_success']:.1%} | "
            f"{result['right']['conservative_success']:.1%} |",
            "",
            "## Paired cells",
            "",
            "| Cell | Count |",
            "| --- | --- |",
            f"| both pass | {cells['both']} |",
            f"| only left | {cells['only_left']} |",
            f"| only right | {cells['only_right']} |",
            f"| neither | {cells['neither']} |",
            f"| left missing | {cells['left_missing']} |",
            f"| right missing | {cells['right_missing']} |",
            f"| both missing | {cells['both_missing']} |",
            "",
            f"Common completed trials: {result['common_completed']}",
        ]
    )
    return "\n".join(lines) + "\n"
