"""On-disk store for trial records.

The rule that makes resume safe: a trial directory exists only after its record
file was written atomically (temp file + rename). A crash can therefore leave a
partial temp file, never a half-written record that later looks complete.

The index (``index.jsonl``) is **derived** from the per-trial records. Reports
read the records, not the index, so deleting or corrupting the index cannot
change a number.
"""

from __future__ import annotations

import json
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable

REQUIRED_FIELDS = (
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
    "latency_ms",
    "trace_path",
)

STATUSES = ("completed", "missing")


class RecordError(ValueError):
    pass


@dataclass(frozen=True)
class TrialKey:
    task_id: str
    trial: int
    attempt: int = 1


def atomic_write_json(path: str | Path, payload: dict[str, Any]) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    handle, temp_name = tempfile.mkstemp(
        dir=str(target.parent), prefix=".tmp-", suffix=".json"
    )
    try:
        with os.fdopen(handle, "w", encoding="utf-8", newline="\n") as stream:
            json.dump(payload, stream, indent=2, ensure_ascii=False, default=str)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp_name, target)
    except BaseException:
        Path(temp_name).unlink(missing_ok=True)
        raise


def atomic_write_text(path: str | Path, text: str) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    handle, temp_name = tempfile.mkstemp(dir=str(target.parent), prefix=".tmp-", suffix=".txt")
    try:
        with os.fdopen(handle, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(text)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp_name, target)
    except BaseException:
        Path(temp_name).unlink(missing_ok=True)
        raise


class RunStore:
    def __init__(self, run_dir: str | Path) -> None:
        self.run_dir = Path(run_dir)

    # -- layout ---------------------------------------------------------------

    def trial_dir(self, key: TrialKey) -> Path:
        return (
            self.run_dir
            / "trials"
            / key.task_id
            / f"trial-{key.trial}"
            / f"attempt-{key.attempt}"
        )

    def record_path(self, key: TrialKey) -> Path:
        return self.trial_dir(key) / "record.json"

    def trace_path(self, key: TrialKey) -> Path:
        return self.trial_dir(key) / "trace.jsonl"

    @property
    def index_path(self) -> Path:
        return self.run_dir / "index.jsonl"

    @property
    def plan_path(self) -> Path:
        return self.run_dir / "plan.json"

    # -- plan -----------------------------------------------------------------

    def save_plan(self, plan: dict[str, Any]) -> None:
        atomic_write_json(self.plan_path, plan)

    def load_plan(self) -> dict[str, Any]:
        if not self.plan_path.exists():
            raise RecordError(f"{self.plan_path} is missing; this run was not planned here")
        return json.loads(self.plan_path.read_text(encoding="utf-8"))

    # -- records --------------------------------------------------------------

    def write_record(self, record: dict[str, Any]) -> Path:
        key = TrialKey(
            task_id=str(record["task_id"]),
            trial=int(record["trial"]),
            attempt=int(record.get("attempt", 1)),
        )
        path = self.record_path(key)
        atomic_write_json(path, record)
        return path

    def has_record(self, key: TrialKey) -> bool:
        return self.record_path(key).exists()

    def read_attempts(self) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """Every attempt record, sorted by task, trial and attempt number."""
        records: list[dict[str, Any]] = []
        problems: list[dict[str, Any]] = []
        root = self.run_dir / "trials"
        if not root.exists():
            return records, problems
        for record_path in sorted(root.glob("*/trial-*/attempt-*/record.json")):
            try:
                record = json.loads(record_path.read_text(encoding="utf-8"))
            except (OSError, json.JSONDecodeError) as exc:
                problems.append(
                    {"path": str(record_path), "reason": f"unreadable: {exc}"}
                )
                continue
            missing = [field for field in REQUIRED_FIELDS if field not in record]
            if missing:
                problems.append(
                    {"path": str(record_path), "reason": f"missing fields: {missing}"}
                )
                continue
            if record.get("status") not in STATUSES:
                problems.append(
                    {
                        "path": str(record_path),
                        "reason": f"unknown status {record.get('status')!r}",
                    }
                )
                continue
            records.append(record)
        records.sort(
            key=lambda item: (
                str(item["task_id"]),
                int(item["trial"]),
                int(item.get("attempt", 1)),
            )
        )
        return records, problems

    def read_records(self) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """Return (records, problems) with one record per (task, trial): the latest attempt.

        A retried trial is one trial, so statistics count it once. The superseded
        attempts stay on disk and are reachable through :meth:`read_attempts`.
        """
        attempts, problems = self.read_attempts()
        latest: dict[tuple[str, int], dict[str, Any]] = {}
        for record in attempts:
            key = (str(record["task_id"]), int(record["trial"]))
            current = latest.get(key)
            if current is None or int(record.get("attempt", 1)) >= int(
                current.get("attempt", 1)
            ):
                latest[key] = record
        return list(latest.values()), problems

    def latest_by_key(self) -> dict[tuple[str, int], dict[str, Any]]:
        records, _ = self.read_records()
        return {(str(record["task_id"]), int(record["trial"])): record for record in records}

    def completed_keys(self) -> set[tuple[str, int]]:
        """(task_id, trial) pairs whose latest attempt finished."""
        return {
            key
            for key, record in self.latest_by_key().items()
            if record.get("status") in STATUSES
        }

    def rebuild_index(self) -> tuple[int, list[dict[str, Any]]]:
        """Regenerate index.jsonl from the records; returns (count, problems)."""
        records, problems = self.read_records()
        lines = [json.dumps(record, ensure_ascii=False, sort_keys=True) for record in records]
        atomic_write_text(self.index_path, "\n".join(lines) + ("\n" if lines else ""))
        return len(records), problems


def iter_keys(task_ids: Iterable[str], trials: int) -> list[tuple[str, int]]:
    return [(str(task_id), trial) for task_id in task_ids for trial in range(1, trials + 1)]
