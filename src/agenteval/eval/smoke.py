"""Smoke runs on the official orchestrator, with and without a model.

Modes:

``oracle``
    Replays the task's expected actions. Proves the adapter, environment and
    grader are wired correctly: the official reward should be 1.0. This is a
    plumbing check, never an agent result.

``silent``
    Never calls a tool. Proves the grader discriminates: reward should be 0.0.

``live``
    A real model. Blocked until a model id, credential and spend cap are
    registered; see ``docs/LIVE-STATUS.md``.

Every mode writes one JSON record per task plus a run summary, and marks whether
the run counts as online verification.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Sequence

from ..agent.oracle import OracleModel, SilentModel
from ..config import Config
from ..errors import AgentEvalError
from ..version import PROJECT_ROOT, __version__, source_hash
from .official import OfficialRun, leak_check, run_official_episode

MODES = ("oracle", "silent", "live")


class SmokeBlocked(AgentEvalError):
    code = "smoke_blocked"


@dataclass
class SmokeOutcome:
    run_id: str
    run_dir: Path
    mode: str
    records: list[dict[str, Any]]
    online_verified: bool

    def summary(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "mode": self.mode,
            "online_verified": self.online_verified,
            "tasks": [
                {
                    "task_id": record["task_id"],
                    "reward": record["reward"],
                    "termination": record["termination"],
                    "tool_calls": record["tool_calls"],
                    "leak_problems": record["leak_problems"],
                }
                for record in self.records
            ],
        }


def _oracle_for(task_id: str) -> OracleModel:
    from ..upstream.probe import get_task

    task = get_task(task_id)
    criteria = task.evaluation_criteria
    actions = list(criteria.actions or []) if criteria else []
    communicated = ", ".join(criteria.communicate_info or []) if criteria else ""
    final = f"All done. {communicated}".strip() if communicated else "All done."
    return OracleModel(actions, final_message=final)


def run_smoke(
    config: Config,
    task_ids: Sequence[str],
    mode: str = "oracle",
    run_id: str | None = None,
    out_dir: str | Path | None = None,
) -> SmokeOutcome:
    if mode not in MODES:
        raise SmokeBlocked(f"mode must be one of {MODES}")
    if mode == "live":
        from .executors import make_executor

        try:
            make_executor(config, "live")
        except Exception as exc:
            raise SmokeBlocked(str(exc)) from exc

    run = run_id or f"smoke-{mode}-{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')}"
    run_dir = Path(out_dir) if out_dir else PROJECT_ROOT / "runs" / run
    if not run_dir.is_absolute():
        run_dir = PROJECT_ROOT / run_dir
    run_dir.mkdir(parents=True, exist_ok=True)

    records: list[dict[str, Any]] = []
    executor = None
    if mode == "live":
        from .executors import make_executor

        executor = make_executor(config, "live")

    for task_id in task_ids:
        if executor is not None:
            outcome = executor(task_id, 1)
            record = {
                "task_id": task_id,
                "reward": outcome.reward,
                "termination": outcome.termination,
                "tool_calls": outcome.tool_calls,
                "tool_errors": outcome.tool_errors,
                "status": outcome.status,
                "error": outcome.error,
                "input_tokens": outcome.input_tokens,
                "output_tokens": outcome.output_tokens,
                "cost": outcome.cost,
                "latency_ms": outcome.latency_ms,
                "reward_info": outcome.extra.get("reward_breakdown") or {},
                "leak_problems": outcome.extra.get("leak_problems", []),
                "visible_inputs": outcome.extra.get("visible_inputs", []),
                "messages": outcome.events,
                "mode": mode,
                "online_verified": True,
            }
        else:
            model = _oracle_for(task_id) if mode == "oracle" else SilentModel()
            script = ["I need some help with my orders, please.", "Thanks, that is all."]
            result: OfficialRun = run_official_episode(task_id, model, script, seed=config.seed)
            problems = leak_check(result, task_id)
            record = {
                **result.summary(),
                "mode": mode,
                "online_verified": False,
                "leak_problems": problems,
                "visible_inputs": result.visible_inputs,
                "messages": result.messages,
            }
        (run_dir / f"task-{task_id}.json").write_text(
            json.dumps(record, indent=2, ensure_ascii=False, default=str),
            encoding="utf-8",
        )
        records.append(record)

    summary = {
        "run_id": run,
        "mode": mode,
        "online_verified": mode == "live",
        "profile": config.profile,
        "arm": config.arm,
        "seed": config.seed,
        "agenteval_version": __version__,
        "source_hash": source_hash(),
        "created_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "tasks": [
            {
                "task_id": record["task_id"],
                "reward": record["reward"],
                "termination": record["termination"],
                "tool_calls": record["tool_calls"],
                "tool_errors": record["tool_errors"],
                "leak_problems": record["leak_problems"],
                "reward_breakdown": record["reward_info"].get("reward_breakdown"),
            }
            for record in records
        ],
    }
    (run_dir / "summary.json").write_text(
        json.dumps(summary, indent=2, ensure_ascii=False, default=str), encoding="utf-8"
    )
    return SmokeOutcome(
        run_id=run,
        run_dir=run_dir,
        mode=mode,
        records=records,
        online_verified=mode == "live",
    )
