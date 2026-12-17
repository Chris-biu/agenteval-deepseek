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
        from ..strategies.base import StrategySwitches
        from ..strategies.context import ContextBuilder
        from ..strategies.routing import ToolRouter
        from ..strategies.validator import WriteValidator

        self.calls.append((task_id, trial))
        started = time.perf_counter()

        if self.mode == "oracle":
            model = _oracle_model(task_id)
        elif self.mode == "silent":
            model = SilentModel()
        else:
            raise ExecutorBlocked(f"offline executor cannot run mode={self.mode!r}")

        switches = StrategySwitches.from_config(self.config)
        router = (
            ToolRouter(k=self.config.routing.k, threshold=self.config.routing.threshold)
            if switches.routing
            else None
        )
        context = (
            ContextBuilder(window=self.config.context.window) if switches.context else None
        )
        validator = WriteValidator() if switches.validator else None

        script = _user_script(task_id)
        run: OfficialRun = run_official_episode(
            task_id,
            model,
            script,
            seed=self.config.seed,
            validator=validator,
            router=router,
            context=context,
        )
        problems = leak_check(run, task_id)
        latency_ms = int((time.perf_counter() - started) * 1000)

        if problems:
            return TrialOutcome(
                status="missing",
                error="leak check failed: " + "; ".join(problems),
                failure_kind="protocol",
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
            cost=0.0 if self.config.budget.prices.known else None,
            latency_ms=latency_ms,
            events=run.messages,
            extra={
                "online_verified": False,
                "leak_problems": problems,
                "reward_breakdown": run.reward_info.get("reward_breakdown"),
                "strategies": switches.as_dict(),
                "route_steps": len(run.route_log),
                "route_fallbacks": sum(1 for entry in run.route_log if entry.get("fallback")),
                "context_steps": len(run.context_log),
                "v_checked": (run.v_snapshot or {}).get("counters", {}).get("validator_checked"),
                "v_blocked": (run.v_snapshot or {}).get("counters", {}).get("validator_blocked"),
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
    return OracleModel(actions, final_message=final, propose_before_write=True)


def _user_script(task_id: str) -> list[str]:
    """The request, then one confirmation per write the task performs.

    V binds a confirmation to one entity, so a task that writes twice needs two
    confirmations. The scripted user emits them in the same order as the agent's
    proposals, which is what a real customer would do.
    """
    from ..agent.oracle import OracleModel
    from ..upstream.probe import get_task

    task = get_task(task_id)
    criteria = task.evaluation_criteria
    entities: list[str] = []
    for action in criteria.actions or []:
        if action.name in OracleModel.WRITE_TOOLS:
            entity = action.arguments.get("order_id") or action.arguments.get("user_id")
            if entity and (not entities or entities[-1] != entity):
                entities.append(entity)

    from .routing_report import _request_line

    request = _request_line(task)
    if entities:
        return [request] + [f"Yes, please proceed with {entity}." for entity in entities]
    return [request, "Thanks, that is all."]


def make_executor(config: Config, mode: str) -> Any:
    if mode in ("oracle", "silent"):
        return OfflineExecutor(config, mode)
    if mode == "live":
        from .live_executor import LiveExecutor

        return LiveExecutor(config)
    raise ExecutorBlocked(
        f"mode={mode!r} needs a registered model, an exported credential and a "
        "spend cap; see docs/LIVE-STATUS.md"
    )
