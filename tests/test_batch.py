"""M2.1: batch enumeration, resume without double counting, offline rebuild."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from agenteval.eval.report import build_report, render_markdown
from agenteval.eval.runner import RunPlan, TrialOutcome, run_plan
from agenteval.eval.store import RunStore, TrialKey, atomic_write_json


def make_plan(task_ids: list[str] | None = None, trials: int = 1) -> RunPlan:
    return RunPlan(
        run_id="t-run",
        arm="B",
        mode="silent",
        task_ids=task_ids or ["1", "2", "3"],
        trials=trials,
        seed=42,
        config_digest="digest",
        manifest="manifests/dev.json",
        manifest_sha="sha",
        created_utc="2026-12-10T00:00:00+00:00",
    )


class FakeExecutor:
    def __init__(self, fail_for: tuple[str, ...] = (), reward: float = 1.0) -> None:
        self.calls: list[tuple[str, int]] = []
        self.fail_for = set(fail_for)
        self.reward = reward

    def __call__(self, task_id: str, trial: int) -> TrialOutcome:
        self.calls.append((task_id, trial))
        if task_id in self.fail_for:
            raise RuntimeError("simulated service failure")
        return TrialOutcome(
            status="completed",
            reward=self.reward,
            success=1 if self.reward >= 1.0 else 0,
            termination="user_stop",
            tool_calls=3,
            latency_ms=7,
            input_tokens=None,
            output_tokens=None,
            events=[{"event": 1, "role": "user", "content": "hi"}],
        )


def test_plan_enumerates_every_trial(tmp_path):
    store = RunStore(tmp_path / "run")
    plan = make_plan(["1", "2"], trials=2)
    assert plan.keys() == [("1", 1), ("1", 2), ("2", 1), ("2", 2)]
    executor = FakeExecutor()
    result = run_plan(plan, executor, store)
    assert result["planned"] == 4
    assert result["ran"] == 4
    assert len(executor.calls) == 4


def test_resume_does_not_rerun_finished_trials(tmp_path):
    store = RunStore(tmp_path / "run")
    plan = make_plan(["1", "2", "3", "4"])
    executor = FakeExecutor()

    first = run_plan(plan, executor, store, limit=2)
    assert first["ran"] == 2
    assert len(executor.calls) == 2

    second = run_plan(plan, executor, store)
    assert second["skipped"] == 2
    assert second["ran"] == 2
    assert len(executor.calls) == 4

    third = run_plan(plan, executor, store)
    assert third["ran"] == 0
    assert third["skipped"] == 4
    assert len(executor.calls) == 4, "a finished trial must never be executed again"


def test_records_are_written_atomically(tmp_path):
    store = RunStore(tmp_path / "run")
    plan = make_plan(["1"])
    run_plan(plan, FakeExecutor(), store)

    record_path = store.record_path(TrialKey("1", 1))
    assert record_path.exists()
    leftovers = list(record_path.parent.glob(".tmp-*"))
    assert leftovers == []
    assert json.loads(record_path.read_text(encoding="utf-8"))["status"] == "completed"


def test_a_failed_write_leaves_no_record(tmp_path, monkeypatch):
    store = RunStore(tmp_path / "run")
    store.run_dir.mkdir(parents=True)

    def explode(*args, **kwargs):
        raise RuntimeError("disk full")

    monkeypatch.setattr("agenteval.eval.store.json.dump", explode)
    with pytest.raises(RuntimeError):
        atomic_write_json(store.record_path(TrialKey("1", 1)), {"task_id": "1"})
    assert not store.record_path(TrialKey("1", 1)).exists()
    assert list(store.record_path(TrialKey("1", 1)).parent.glob(".tmp-*")) == []


def test_infrastructure_failure_is_recorded_as_missing(tmp_path):
    store = RunStore(tmp_path / "run")
    plan = make_plan(["1", "2"])
    result = run_plan(plan, FakeExecutor(fail_for=("2",)), store)
    assert result["ran"] == 2

    report = build_report(store, plan)
    assert report["completed"] == 1
    assert report["missing"] == 1
    assert report["missing_recorded"] == 1
    assert report["success"] == 1
    assert report["success_over_planned"] == 0.5

    missing_row = next(row for row in report["rows"] if row["task_id"] == "2")
    assert missing_row["status"] == "missing"
    assert "simulated service failure" in missing_row["error"]


def test_report_counts_absent_trials_against_the_plan(tmp_path):
    store = RunStore(tmp_path / "run")
    plan = make_plan(["1", "2", "3"])
    run_plan(plan, FakeExecutor(), store, limit=1)

    report = build_report(store, plan)
    assert report["planned"] == 3
    assert report["completed"] == 1
    assert report["missing_absent"] == 2
    assert report["missing"] == 2
    assert report["success_over_planned"] == pytest.approx(1 / 3)
    statuses = {row["task_id"]: row["status"] for row in report["rows"]}
    assert statuses == {"1": "completed", "2": "absent", "3": "absent"}


def test_every_planned_key_appears_exactly_once_in_the_report(tmp_path):
    store = RunStore(tmp_path / "run")
    plan = make_plan(["1", "2", "3"], trials=2)
    run_plan(plan, FakeExecutor(), store, limit=3)
    report = build_report(store, plan)

    keys = [(row["task_id"], row["trial"]) for row in report["rows"]]
    assert sorted(keys) == sorted(plan.keys())
    assert len(keys) == len(set(keys))


def test_report_is_identical_after_deleting_the_index(tmp_path):
    store = RunStore(tmp_path / "run")
    plan = make_plan(["1", "2", "3"])
    run_plan(plan, FakeExecutor(), store)
    store.rebuild_index()
    assert store.index_path.exists()

    before = build_report(store, plan)
    store.index_path.unlink()
    after = build_report(store, plan)

    assert before == after
    assert render_markdown(before) == render_markdown(after)


def test_corrupt_record_is_named_in_the_report(tmp_path):
    store = RunStore(tmp_path / "run")
    plan = make_plan(["1", "2"])
    run_plan(plan, FakeExecutor(), store)

    victim = store.record_path(TrialKey("2", 1))
    victim.write_text('{"task_id": "2", "status": "comp', encoding="utf-8")

    report = build_report(store, plan)
    assert len(report["problems"]) == 1
    assert report["problems"][0]["path"] == str(victim)
    assert "unreadable" in report["problems"][0]["reason"]
    assert "Damaged records" in render_markdown(report)
    assert report["completed"] == 1
    assert report["missing_absent"] == 1


def test_record_missing_required_field_is_reported(tmp_path):
    store = RunStore(tmp_path / "run")
    plan = make_plan(["1"])
    run_plan(plan, FakeExecutor(), store)

    path = store.record_path(TrialKey("1", 1))
    record = json.loads(path.read_text(encoding="utf-8"))
    record.pop("reward")
    path.write_text(json.dumps(record), encoding="utf-8")

    report = build_report(store, plan)
    assert report["problems"]
    assert "missing fields" in report["problems"][0]["reason"]
    assert "reward" in report["problems"][0]["reason"]


def test_unexpected_record_is_reported(tmp_path):
    store = RunStore(tmp_path / "run")
    plan = make_plan(["1"])
    run_plan(plan, FakeExecutor(), store)

    other = make_plan(["2"])
    report = build_report(store, other)
    assert report["unexpected"] == 1
    assert report["missing_absent"] == 1


def test_plan_round_trips_through_disk(tmp_path):
    store = RunStore(tmp_path / "run")
    plan = make_plan(["1", "2"], trials=3)
    run_plan(plan, FakeExecutor(), store, limit=1)
    loaded = RunPlan.from_dict(store.load_plan())
    assert loaded.to_dict() == plan.to_dict()
