"""Live executor: a real model, the upstream user simulator, real tools, real grading.

This is the path that costs money, so it refuses to start unless the config is
complete: both model ids, both credentials present in the environment, a spend
cap and a price source. The refusal lists every missing item at once.

Nothing here is exercised against a paid provider in this repository. It is
exercised end to end against a local OpenAI-compatible stub, which is enough to
show that a ready config reaches the model, the simulated user, the tools and the
official grader (`tests/test_live_chain.py`).
"""

from __future__ import annotations

import os
from typing import Any

from ..agent.live import LiteLLMModel, ModelError
from ..config import Config
from ..errors import AgentEvalError
from .official import run_official_episode
from .runner import TrialOutcome


class LiveBlocked(AgentEvalError):
    code = "live_blocked"


class LiveExecutor:
    """One trial: agent model + upstream user simulator + official grading."""

    def __init__(self, config: Config) -> None:
        readiness = config.model_readiness()
        missing = [
            f"{role}: {'model id' if not info['model'] else ''}"
            f"{' credential' if not info['api_key_present'] else ''}".strip(": ")
            for role, info in readiness.items()
            if isinstance(info, dict) and not info.get("ready")
        ]
        if not config.is_live:
            raise LiveBlocked(
                f"live execution needs profile=live, config has profile={config.profile}"
            )
        if missing:
            raise LiveBlocked(
                "live execution is not ready: "
                + "; ".join(item for item in missing if item)
                + f" (checked environment variables {[config.agent.api_key_env, config.user.api_key_env]})"
            )
        if config.budget.max_total is None:
            raise LiveBlocked("budget.max_total is required before a paid run")

        self.config = config
        self.agent_model = self._model_for(config.agent)
        self.user_model_name = config.user.model
        self.user_args = self._llm_args(config.user)
        self.trials = 0
        self.input_tokens = 0
        self.output_tokens = 0

    # -- helpers --------------------------------------------------------------

    def _credential(self, spec: Any) -> str:
        value = os.environ.get(spec.api_key_env or "")
        if not value:
            raise LiveBlocked(
                f"environment variable {spec.api_key_env!r} is empty; its value is "
                "never read from the config file"
            )
        return value

    def _model_for(self, spec: Any) -> LiteLLMModel:
        return LiteLLMModel(
            model=spec.model,
            api_key=self._credential(spec),
            base_url=spec.base_url,
            temperature=spec.temperature,
            timeout_s=self.config.limits.timeout_s,
            seed=self.config.seed,
            max_retries=self.config.retry.model_retries,
            backoff_s=self.config.retry.backoff_s,
        )

    def _llm_args(self, spec: Any) -> dict[str, Any]:
        args: dict[str, Any] = {"temperature": spec.temperature}
        args["api_key"] = self._credential(spec)
        if spec.base_url:
            args["base_url"] = spec.base_url
        return args

    # -- one trial ------------------------------------------------------------

    def __call__(self, task_id: str, trial: int) -> TrialOutcome:
        from tau2.user.user_simulator import UserSimulator

        from ..strategies.base import StrategySwitches
        from ..strategies.context import ContextBuilder
        from ..strategies.routing import ToolRouter
        from ..strategies.validator import WriteValidator
        from ..upstream.probe import get_task

        task = get_task(task_id)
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

        user = UserSimulator(
            instructions=str(task.user_scenario),
            llm=self.user_model_name,
            llm_args=dict(self.user_args),
        )

        started = _now()
        try:
            run = run_official_episode(
                task_id,
                self.agent_model,
                user,
                max_steps=self.config.limits.max_tool_calls * 2,
                seed=self.config.seed,
                validator=validator,
                router=router,
                context=context,
                measure_tokens=True,
            )
        except ModelError as exc:  # a provider failure is not a business failure
            return TrialOutcome(
                status="missing",
                error=f"model_error: {exc}",
                failure_kind="infrastructure",
                latency_ms=_elapsed_ms(started),
                extra={"online_verified": True},
            )

        from .official import leak_check

        problems = leak_check(run, task_id)
        usage = self.agent_model.usage
        self.input_tokens += int(usage.get("prompt_tokens") or 0)
        self.output_tokens += int(usage.get("completion_tokens") or 0)
        self.trials += 1

        if problems:
            return TrialOutcome(
                status="missing",
                error="leak check failed: " + "; ".join(problems),
                failure_kind="protocol",
                latency_ms=_elapsed_ms(started),
                events=run.messages,
                extra={
                    "online_verified": True,
                    "leak_problems": problems,
                    "visible_inputs": run.visible_inputs,
                },
            )

        return TrialOutcome(
            status="completed",
            reward=run.reward,
            success=1 if run.reward >= 1.0 else 0,
            termination=run.termination,
            tool_calls=run.tool_calls,
            tool_errors=run.tool_errors,
            input_tokens=int(usage.get("prompt_tokens") or 0) or None,
            output_tokens=int(usage.get("completion_tokens") or 0) or None,
            cost=self.config.budget.prices.cost(
                int(usage.get("prompt_tokens") or 0), int(usage.get("completion_tokens") or 0)
            ),
            latency_ms=_elapsed_ms(started),
            events=run.messages,
            extra={
                "online_verified": True,
                "leak_problems": problems,
                "reward_breakdown": run.reward_info.get("reward_breakdown"),
                "visible_inputs": run.visible_inputs,
                "strategies": switches.as_dict(),
                "agent_model": self.config.agent.model,
                "user_model": self.config.user.model,
                "v_checked": (run.v_snapshot or {}).get("counters", {}).get("validator_checked"),
                "v_blocked": (run.v_snapshot or {}).get("counters", {}).get("validator_blocked"),
                "route_fallbacks": sum(1 for entry in run.route_log if entry.get("fallback")),
            },
        )


def _now() -> float:
    import time

    return time.perf_counter()


def _elapsed_ms(started: float) -> int:
    import time

    return int((time.perf_counter() - started) * 1000)
