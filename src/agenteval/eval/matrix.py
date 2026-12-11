"""Arm matrix: one row per arm, plus a paired comparison against B.

Pairing is by ``(task_id, trial)``. For every planned key the cell is one of
``both``, ``only_b``, ``only_arm``, ``neither``, or a missing marker on either
side. Success is always reported over the **planned** count, so a missing trial
cannot look like a success.
"""

from __future__ import annotations

from typing import Any, Iterable

from ..version import PROJECT_ROOT
from .report import build_report
from .runner import RunPlan
from .store import RunStore


def _load(run_id: str) -> tuple[RunStore, RunPlan, dict[str, Any]]:
    store = RunStore(PROJECT_ROOT / "runs" / run_id)
    plan = RunPlan.from_dict(store.load_plan())
    return store, plan, build_report(store, plan)


def _outcomes(store: RunStore) -> dict[tuple[str, int], str]:
    records, _ = store.read_records()
    return {
        (record["task_id"], int(record["trial"])): record["status"] for record in records
    }


def _success(store: RunStore) -> dict[tuple[str, int], int | None]:
    records, _ = store.read_records()
    return {
        (record["task_id"], int(record["trial"])): (
            record["success"] if record["status"] == "completed" else None
        )
        for record in records
    }


def build_matrix(run_ids: dict[str, str], baseline: str = "B") -> dict[str, Any]:
    rows = []
    loaded: dict[str, tuple[RunStore, RunPlan, dict[str, Any]]] = {}
    for arm, run_id in run_ids.items():
        store, plan, report = _load(run_id)
        loaded[arm] = (store, plan, report)
        rows.append(
            {
                "arm": arm,
                "run_id": run_id,
                "planned": report["planned"],
                "completed": report["completed"],
                "missing": report["missing"],
                "success": report["success"],
                "success_over_planned": round(report["success_over_planned"], 4),
                "success_over_completed": round(report["success_over_completed"], 4),
                "online_verified": report["online_verified"],
                "input_tokens_known": report["input_tokens_known"],
                "input_tokens_coverage": report["input_tokens_coverage"],
            }
        )

    pairings: dict[str, dict[str, int]] = {}
    if baseline in loaded:
        base_store = loaded[baseline][0]
        base_success = _success(base_store)
        base_status = _outcomes(base_store)
        for arm, (store, plan, _) in loaded.items():
            if arm == baseline:
                continue
            arm_success = _success(store)
            arm_status = _outcomes(store)
            cells = {"both": 0, "only_baseline": 0, "only_arm": 0, "neither": 0,
                     "baseline_missing": 0, "arm_missing": 0, "both_missing": 0}
            for key in plan.keys():
                b = base_success.get(key)
                a = arm_success.get(key)
                if b is None and a is None:
                    cells["both_missing"] += 1
                elif b is None:
                    cells["baseline_missing"] += 1
                elif a is None:
                    cells["arm_missing"] += 1
                elif b == 1 and a == 1:
                    cells["both"] += 1
                elif b == 1:
                    cells["only_baseline"] += 1
                elif a == 1:
                    cells["only_arm"] += 1
                else:
                    cells["neither"] += 1
            pairings[arm] = cells

    return {
        "baseline": baseline,
        "rows": rows,
        "pairings": pairings,
        "all_online_verified": all(row["online_verified"] for row in rows) if rows else False,
    }


def render_matrix(matrix: dict[str, Any]) -> str:
    lines = [
        "# Arm matrix",
        "",
        "> Offline plumbing run unless `online verified` is yes for every row.",
        "",
        "| Arm | Run | Planned | Completed | Missing | Success | Success/planned | Online verified |",
        "| --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for row in matrix["rows"]:
        lines.append(
            f"| {row['arm']} | `{row['run_id']}` | {row['planned']} | {row['completed']} | "
            f"{row['missing']} | {row['success']}/{row['planned']} | "
            f"{row['success_over_planned']:.1%} | {'yes' if row['online_verified'] else 'no'} |"
        )

    if matrix["pairings"]:
        lines.extend(
            [
                "",
                f"## Paired against {matrix['baseline']} (by task and trial)",
                "",
                "| Arm | both | only baseline | only arm | neither | baseline missing | arm missing |",
                "| --- | --- | --- | --- | --- | --- | --- |",
            ]
        )
        for arm, cells in matrix["pairings"].items():
            lines.append(
                f"| {arm} | {cells['both']} | {cells['only_baseline']} | {cells['only_arm']} | "
                f"{cells['neither']} | {cells['baseline_missing']} | {cells['arm_missing']} |"
            )
        lines.extend(
            [
                "",
                "`only arm` rows are the ones to replay first: they are where the module "
                "changed the outcome. `only baseline` rows are the regressions.",
            ]
        )
    return "\n".join(lines) + "\n"
