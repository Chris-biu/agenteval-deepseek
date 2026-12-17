"""Batch runner: enumerate every planned trial, then run the missing ones.

Design commitments:

* the plan is written before the first trial, so a later report can always tell
  what *should* exist;
* each trial resets the environment and the conversation (the executor builds
  them fresh);
* a finished trial is recorded atomically, so ``resume`` can skip it without
  risking a double count;
* an infrastructure failure is recorded as ``missing`` with the reason, and is
  never retried automatically inside the same attempt number.
"""

from __future__ import annotations

import hashlib
import json
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from ..version import UPSTREAM_COMMIT
from .store import RunStore, TrialKey, atomic_write_text, iter_keys


@dataclass(frozen=True)
class RunPlan:
    run_id: str
    arm: str
    mode: str
    task_ids: list[str]
    trials: int
    seed: int
    config_digest: str
    manifest: str
    manifest_sha: str
    budget_max: float | None = None
    currency: str = "CNY"
    created_utc: str = ""
    model: str | None = None
    max_attempts: int = 1
    backoff_s: float = 0.0

    def keys(self) -> list[tuple[str, int]]:
        return iter_keys(self.task_ids, self.trials)

    def to_dict(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "arm": self.arm,
            "mode": self.mode,
            "task_ids": list(self.task_ids),
            "trials": self.trials,
            "seed": self.seed,
            "config_digest": self.config_digest,
            "manifest": self.manifest,
            "manifest_sha": self.manifest_sha,
            "budget_max": self.budget_max,
            "currency": self.currency,
            "created_utc": self.created_utc,
            "model": self.model,
            "max_attempts": self.max_attempts,
            "backoff_s": self.backoff_s,
            "planned": len(self.task_ids) * self.trials,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "RunPlan":
        return cls(
            run_id=data["run_id"],
            arm=data["arm"],
            mode=data["mode"],
            task_ids=list(data["task_ids"]),
            trials=int(data["trials"]),
            seed=int(data["seed"]),
            config_digest=data["config_digest"],
            manifest=data["manifest"],
            manifest_sha=data["manifest_sha"],
            budget_max=data.get("budget_max"),
            currency=data.get("currency", "CNY"),
            created_utc=data.get("created_utc", ""),
            model=data.get("model"),
            max_attempts=int(data.get("max_attempts", 1)),
            backoff_s=float(data.get("backoff_s", 0.0)),
        )


@dataclass
class TrialOutcome:
    status: str
    reward: float | None = None
    success: int | None = None
    termination: str | None = None
    tool_calls: int = 0
    tool_errors: int = 0
    input_tokens: int | None = None
    output_tokens: int | None = None
    cost: float | None = None
    latency_ms: int = 0
    error: str | None = None
    failure_kind: str | None = None  # infrastructure | protocol | business | None
    events: list[dict[str, Any]] = field(default_factory=list)
    extra: dict[str, Any] = field(default_factory=dict)


Executor = Callable[[str, int], TrialOutcome]


def config_digest(config_path: str | Path, arm: str, mode: str, manifest_sha: str) -> str:
    digest = hashlib.sha256()
    digest.update(Path(config_path).read_bytes())
    for part in (arm, mode, manifest_sha):
        digest.update(b"\0")
        digest.update(str(part).encode("utf-8"))
    return digest.hexdigest()


def now_utc() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def run_plan(
    plan: RunPlan,
    executor: Executor,
    store: RunStore,
    limit: int | None = None,
    skip_existing: bool = True,
) -> dict[str, Any]:
    """Run every planned trial that has no finished record yet."""
    store.run_dir.mkdir(parents=True, exist_ok=True)
    store.save_plan(plan.to_dict())

    latest = store.latest_by_key() if skip_existing else {}
    ran = 0
    attempts_run = 0
    skipped = 0
    spent = 0.0
    unknown_cost = False
    stopped: str | None = None

    for task_id, trial in plan.keys():
        if limit is not None and ran >= limit:
            stopped = "limit"
            break
        prior = latest.get((task_id, trial))
        if prior is not None:
            if prior["status"] == "completed" or int(prior.get("attempt", 1)) >= plan.max_attempts:
                skipped += 1
                continue
        if plan.budget_max is not None and (spent >= plan.budget_max or unknown_cost):
            stopped = "budget" if not unknown_cost else "unknown_cost"
            break

        attempt = int(prior.get("attempt", 1)) + 1 if prior is not None else 1
        while True:
            started = time.perf_counter()
            try:
                outcome = executor(task_id, trial)
            except Exception as exc:  # an infrastructure fault is a missing trial
                outcome = TrialOutcome(
                    status="missing",
                    error=f"{type(exc).__name__}: {exc}",
                    latency_ms=int((time.perf_counter() - started) * 1000),
                    failure_kind="infrastructure",
                )
            attempts_run += 1
            _write_attempt(store, plan, task_id, trial, attempt, outcome)
            if outcome.status == "completed":
                break
            if (outcome.failure_kind or "infrastructure") != "infrastructure":
                break  # a business or protocol failure is an answer, not a fault
            if attempt >= plan.max_attempts:
                break
            attempt += 1
            if plan.backoff_s:
                time.sleep(plan.backoff_s * attempt)

        ran += 1
        if outcome.cost is not None:
            spent += outcome.cost
        elif plan.budget_max is not None:
            # an unknown price must not be treated as free
            unknown_cost = True

    return {
        "run_id": plan.run_id,
        "planned": len(plan.task_ids) * plan.trials,
        "ran": ran,
        "attempts": attempts_run,
        "skipped": skipped,
        "spent": spent,
        "currency": plan.currency,
        "stopped": stopped,
    }


def _write_attempt(store: RunStore, plan: RunPlan, task_id: str, trial: int, attempt: int, outcome: TrialOutcome) -> None:
    key = TrialKey(task_id=task_id, trial=trial, attempt=attempt)
    record = {
        "implementation": "deepseek",
        "run_id": plan.run_id,
        "arm": plan.arm,
        "task_id": task_id,
        "trial": trial,
        "attempt": attempt,
        "mode": plan.mode,
        "status": outcome.status,
        "reward": outcome.reward,
        "success": outcome.success,
        "termination": outcome.termination,
        "tool_calls": outcome.tool_calls,
        "tool_errors": outcome.tool_errors,
        "input_tokens": outcome.input_tokens,
        "output_tokens": outcome.output_tokens,
        "cost": outcome.cost,
        "currency": plan.currency,
        "latency_ms": outcome.latency_ms,
        "error": outcome.error,
        "failure_kind": outcome.failure_kind,
        "trace_path": str(
            store.trace_path(key).relative_to(store.run_dir.parent.parent)
        ),
        "recorded_utc": now_utc(),
        # provenance: a record must be comparable without the run directory
        "upstream_commit": UPSTREAM_COMMIT,
        "manifest_sha": plan.manifest_sha,
        "config_digest": plan.config_digest,
        "seed": plan.seed,
        "model": plan.model,
        **outcome.extra,
    }

    if outcome.events:
        lines = [json.dumps(event, ensure_ascii=False, default=str) for event in outcome.events]
        atomic_write_text(store.trace_path(key), "\n".join(lines) + "\n")

    store.write_record(record)
