"""Executors: what actually runs one trial.

``offline`` runs the official orchestrator with a scripted decision model, so the
whole batch machinery can be exercised without a credential. The result is a
plumbing record and is marked ``online_verified: false`` - it is not a model
result and must never be reported as one.

``live`` is blocked until a model is registered; see ``docs/LIVE-STATUS.md``.
"""

from __future__ import annotations

import time
from typing import Any

from ..config import Config
from ..errors import AgentEvalError
from .official import OfficialRun, leak_check, run_official_episode
from .runner import TrialOutcome


class ExecutorBlocked(AgentEvalError):
    code = "executor_blocked"


class OfflineExecutor:
    """Runs one trial through the official path with a scripted model."""

    def __init__(self, config: Config, mode: str) -> None:
        self.config = config
        self.mode = mode
        self.calls: list[tuple[str, int]] = []

    def __call__(self, task_id: str, trial: int) -> TrialOutcome:
        from ..agent.oracle import OracleModel, SilentModel

        self.calls.append((task_id, trial))
        started = time.perf_counter()

        if self.mode == "oracle":
            model = _oracle_model(task_id)
        elif self.mode == "silent":
            model = SilentModel()
        else:
            raise ExecutorBlocked(f"offline executor cannot run mode={self.mode!r}")

        script = ["I need some help with my orders, please.", "Thanks, that is all."]
        run: OfficialRun = run_official_episode(
            task_id, model, script, seed=self.config.seed
        )
        problems = leak_check(run, task_id)
        latency_ms = int((time.perf_counter() - started) * 1000)

        if problems:
            return TrialOutcome(
                status="missing",
                error="leak check failed: " + "; ".join(problems),
                latency_ms=latency_ms,
                events=run.messages,
                extra={"online_verified": False, "leak_problems": problems},
            )

        return TrialOutcome(
            status="completed",
            reward=run.reward,
            success=1 if run.reward >= 1.0 else 0,
            termination=run.termination,
            tool_calls=run.tool_calls,
            tool_errors=run.tool_errors,
            latency_ms=latency_ms,
            events=run.messages,
            extra={
                "online_verified": False,
                "leak_problems": problems,
                "reward_breakdown": run.reward_info.get("reward_breakdown"),
            },
        )


def _oracle_model(task_id: str) -> Any:
    from ..agent.oracle import OracleModel
    from ..upstream.probe import get_task

    task = get_task(task_id)
    criteria = task.evaluation_criteria
    actions = list(criteria.actions or []) if criteria else []
    communicated = ", ".join(criteria.communicate_info or []) if criteria else ""
    final = f"All done. {communicated}".strip() if communicated else "All done."
    return OracleModel(actions, final_message=final)


def make_executor(config: Config, mode: str) -> Any:
    if mode in ("oracle", "silent"):
        return OfflineExecutor(config, mode)
    raise ExecutorBlocked(
        f"mode={mode!r} needs a registered model, an exported credential and a "
        "spend cap; see docs/LIVE-STATUS.md"
    )
