"""M4.2: the comparison contract, including the four-task teaching case."""

from __future__ import annotations

import csv
import json
from pathlib import Path

import pytest

from agenteval.eval.comparison import (
    COLUMNS,
    ComparisonError,
    compare_tables,
    export_trials,
    load_trials,
    render_comparison,
)


def _row(implementation: str, arm: str, task: str, trial: int, status: str, success):
    return {
        "implementation": implementation,
        "run_id": f"{implementation}-{arm}",
        "arm": arm,
        "task_id": task,
        "trial": trial,
        "status": status,
        "reward": 1.0 if success == 1 else (0.0 if success == 0 else None),
        "success": success,
        "termination": "user_stop" if status == "completed" else None,
        "tool_calls": 3 if status == "completed" else None,
        "input_tokens": None,
        "output_tokens": None,
        "cost": None,
        "currency": "CNY",
        "latency_ms": 100,
        "trace_path": f"traces/{task}.jsonl",
    }


def test_the_four_task_teaching_case():
    """T1 both pass, T2 only deepseek, T3 only owner, T4 deepseek missing.

    Expected: conservative success 2/4 on both sides, common completed 3,
    cells 1/1/1/0, and one single-side missing.
    """
    left = [
        _row("deepseek", "B", "T1", 1, "completed", 1),
        _row("deepseek", "B", "T2", 1, "completed", 1),
        _row("deepseek", "B", "T3", 1, "completed", 0),
        _row("deepseek", "B", "T4", 1, "missing", None),
    ]
    right = [
        _row("owner", "B", "T1", 1, "completed", 1),
        _row("owner", "B", "T2", 1, "completed", 0),
        _row("owner", "B", "T3", 1, "completed", 1),
        _row("owner", "B", "T4", 1, "completed", 0),
    ]

    result = compare_tables(left, right)

    assert result["keys"] == 4
    assert result["left"]["conservative_success"] == pytest.approx(0.5)
    assert result["right"]["conservative_success"] == pytest.approx(0.5)
    assert result["common_completed"] == 3
    cells = result["cells"]
    assert cells["both"] == 1
    assert cells["only_left"] == 1
    assert cells["only_right"] == 1
    assert cells["neither"] == 0
    assert cells["left_missing"] == 1
    assert cells["right_missing"] == 0


def test_a_missing_trial_never_counts_as_a_success():
    left = [_row("deepseek", "B", "T1", 1, "missing", None)]
    right = [_row("owner", "B", "T1", 1, "completed", 1)]
    result = compare_tables(left, right)
    assert result["left"]["success"] == 0
    assert result["left"]["conservative_success"] == 0.0
    assert result["cells"]["left_missing"] == 1


def test_duplicate_keys_are_rejected():
    left = [
        _row("deepseek", "B", "T1", 1, "completed", 1),
        _row("deepseek", "B", "T1", 1, "completed", 1),
    ]
    with pytest.raises(ComparisonError, match="duplicate key"):
        compare_tables(left, [])


def test_outer_join_reports_keys_only_one_side_has():
    left = [_row("deepseek", "B", "T1", 1, "completed", 1)]
    right = [_row("owner", "B", "T2", 1, "completed", 1)]
    result = compare_tables(left, right)
    assert result["keys"] == 2
    assert result["cells"]["left_missing"] == 1
    assert result["cells"]["right_missing"] == 1
    assert result["common_completed"] == 0


def test_the_rendered_report_contains_the_numbers():
    left = [_row("deepseek", "B", "T1", 1, "completed", 1)]
    right = [_row("owner", "B", "T1", 1, "completed", 0)]
    markdown = render_comparison(compare_tables(left, right), "deepseek", "owner")
    assert "both pass | 0" in markdown
    assert "only left | 1" in markdown
    assert "100.0%" in markdown


# -- the real export ----------------------------------------------------------


def test_export_writes_the_contract_columns(tmp_path):
    run_ids = {"B": "m4.1-dev-b", "V": "m4.1-dev-v"}
    path = export_trials(run_ids, tmp_path / "comparison")
    rows = list(csv.DictReader(path.open(encoding="utf-8", newline="")))
    assert len(rows) == 24
    assert tuple(rows[0].keys()) == COLUMNS
    assert {row["arm"] for row in rows} == {"B", "V"}

    summary = json.loads((tmp_path / "comparison" / "summary.json").read_text(encoding="utf-8"))
    assert summary["rows"] == 24
    assert summary["conditions"]["online_verified"] is False
    assert summary["conditions"]["manifest_shas"]

    loaded = load_trials(tmp_path / "comparison")
    assert len(loaded) == 24
    assert all(row["status"] in ("completed", "missing") for row in loaded)


def test_export_marks_absent_trials_as_missing(tmp_path):
    # m2.1-partial planned 12 and recorded 3
    path = export_trials({"B": "m2.1-partial"}, tmp_path / "partial")
    rows = list(csv.DictReader(path.open(encoding="utf-8", newline="")))
    assert len(rows) == 12
    missing = [row for row in rows if row["status"] == "missing"]
    assert len(missing) == 9
    assert all(row["reward"] == "" for row in missing)


def test_a_missing_column_is_rejected(tmp_path):
    path = tmp_path / "trials.csv"
    path.write_text("implementation,run_id\nx,y\n", encoding="utf-8")
    with pytest.raises(ComparisonError, match="missing columns"):
        load_trials(path)
