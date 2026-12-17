"""Offline report built from raw trial records.

Nothing here reads ``index.jsonl``. Every number is recomputed from the
per-trial records, so the report can be rebuilt after the index is deleted and
still match, which is the check M2.1 asks for.

Missing trials are counted against the *planned* total, not against what
happened to finish: a run that dies halfway must not look better than it is.
"""

from __future__ import annotations

from typing import Any

from .store import RunStore
from .runner import RunPlan


def _numeric(task_id: str) -> tuple[int, str]:
    try:
        return (int(task_id), task_id)
    except (TypeError, ValueError):
        return (10**9, str(task_id))


def build_report(store: RunStore, plan: RunPlan) -> dict[str, Any]:
    records, problems = store.read_records()
    planned = {(task_id, trial) for task_id, trial in plan.keys()}
    by_key = {(record["task_id"], int(record["trial"])): record for record in records}

    unexpected = sorted(set(by_key) - planned)
    absent = sorted(planned - set(by_key))

    completed = [record for key, record in by_key.items() if key in planned and record["status"] == "completed"]
    missing_records = [
        record for key, record in by_key.items() if key in planned and record["status"] == "missing"
    ]

    success = sum(1 for record in completed if record.get("success") == 1)
    rewards = [record["reward"] for record in completed if record.get("reward") is not None]

    def _token_total(field: str) -> tuple[int, int]:
        known = [record[field] for record in completed if record.get(field) is not None]
        return sum(known), len(known)

    input_total, input_known = _token_total("input_tokens")
    output_total, output_known = _token_total("output_tokens")
    costs = [record["cost"] for record in completed if record.get("cost") is not None]

    rows = []
    for task_id, trial in sorted(planned, key=lambda key: (_numeric(key[0]), key[1])):
        record = by_key.get((task_id, trial))
        if record is None:
            rows.append(
                {
                    "task_id": task_id,
                    "trial": trial,
                    "status": "absent",
                    "reward": None,
                    "termination": None,
                    "tool_calls": None,
                    "error": "no record",
                }
            )
            continue
        rows.append(
            {
                "task_id": task_id,
                "trial": trial,
                "status": record["status"],
                "reward": record.get("reward"),
                "termination": record.get("termination"),
                "tool_calls": record.get("tool_calls"),
                "error": record.get("error"),
            }
        )

    missing_by_kind: dict[str, int] = {}
    for record in missing_records:
        kind = record.get("failure_kind") or "unknown"
        missing_by_kind[kind] = missing_by_kind.get(kind, 0) + 1

    total_planned = len(planned)
    return {
        "missing_by_kind": missing_by_kind,
        "run_id": plan.run_id,
        "arm": plan.arm,
        "mode": plan.mode,
        "trials_per_task": plan.trials,
        "planned": total_planned,
        "completed": len(completed),
        "missing": len(absent) + len(missing_records),
        "missing_absent": len(absent),
        "missing_recorded": len(missing_records),
        "unexpected": len(unexpected),
        "success": success,
        "success_over_planned": success / total_planned if total_planned else 0.0,
        "success_over_completed": success / len(completed) if completed else 0.0,
        "mean_reward": sum(rewards) / len(rewards) if rewards else None,
        "input_tokens_known": input_total,
        "input_tokens_coverage": f"{input_known}/{len(completed)}",
        "output_tokens_known": output_total,
        "output_tokens_coverage": f"{output_known}/{len(completed)}",
        "cost_known": sum(costs) if costs else None,
        "cost_coverage": f"{len(costs)}/{len(completed)}",
        "currency": plan.currency,
        "online_verified": all(record.get("online_verified", False) for record in completed) if completed else False,
        "problems": problems,
        "rows": rows,
    }


def render_markdown(report: dict[str, Any]) -> str:
    lines = [
        f"# Run report: {report['run_id']}",
        "",
        f"Arm **{report['arm']}**, mode **{report['mode']}**, "
        f"{report['trials_per_task']} trial(s) per task, "
        f"online verified: **{'yes' if report['online_verified'] else 'no'}**",
        "",
        "| Metric | Value |",
        "| --- | --- |",
        f"| Planned trials | {report['planned']} |",
        f"| Completed | {report['completed']} |",
        f"| Missing | {report['missing']} (absent {report['missing_absent']}, recorded {report['missing_recorded']}) |",
        f"| Missing by cause | "
        + (", ".join(f"{k}={v}" for k, v in sorted(report.get("missing_by_kind", {}).items())) or "none")
        + " |",
        f"| Unexpected records | {report['unexpected']} |",
        f"| Success (reward = 1.0) | {report['success']} / {report['planned']} "
        f"= {report['success_over_planned']:.1%} |",
        f"| Success over completed | {report['success']} / {report['completed']} "
        f"= {report['success_over_completed']:.1%} |",
        f"| Input tokens (known) | {report['input_tokens_known']} "
        f"(coverage {report['input_tokens_coverage']}) |",
        f"| Output tokens (known) | {report['output_tokens_known']} "
        f"(coverage {report['output_tokens_coverage']}) |",
        f"| Cost (known) | {report['cost_known'] if report['cost_known'] is not None else 'unknown'} "
        f"{report['currency']} (coverage {report['cost_coverage']}) |",
        "",
        "## Trials",
        "",
        "| Task | Trial | Status | Reward | Termination | Tool calls | Error |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    for row in report["rows"]:
        reward = "" if row["reward"] is None else f"{row['reward']:.2f}"
        lines.append(
            f"| {row['task_id']} | {row['trial']} | {row['status']} | {reward} | "
            f"{row['termination'] or ''} | {row['tool_calls'] if row['tool_calls'] is not None else ''} | "
            f"{row['error'] or ''} |"
        )

    if report["problems"]:
        lines.extend(["", "## Damaged records", "", "| File | Reason |", "| --- | --- |"])
        for problem in report["problems"]:
            lines.append(f"| `{problem['path']}` | {problem['reason']} |")
    return "\n".join(lines) + "\n"
