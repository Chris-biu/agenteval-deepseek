"""Measure R on the dev set without a model.

The oracle replay asks for the task's expected tools regardless of what the
router shows it, which makes it a clean recall probe: at every step we know
which tool was actually needed, and we can check whether the router would have
shown it. Success cannot move under a scripted replay, so it is not reported as
an R effect here - only recall, catalogue size, fallback rate and tokens.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Sequence

from ..agent.oracle import OracleModel
from ..config import Config
from .official import run_official_episode
from ..strategies.routing import ToolRouter, estimate_tool_tokens


@dataclass
class KResult:
    k: int
    tasks: int = 0
    steps: int = 0
    hidden_steps: int = 0
    fallbacks: int = 0
    selected_sizes: list[int] = field(default_factory=list)
    full_tool_tokens: int = 0
    selected_tool_tokens: int = 0
    tokenizer: str = ""
    per_task: list[dict[str, Any]] = field(default_factory=list)

    @property
    def recall(self) -> float:
        if not self.steps:
            return 0.0
        return (self.steps - self.hidden_steps) / self.steps

    @property
    def fallback_rate(self) -> float:
        if not self.steps:
            return 0.0
        return self.fallbacks / self.steps

    @property
    def mean_selected(self) -> float:
        return sum(self.selected_sizes) / len(self.selected_sizes) if self.selected_sizes else 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "k": self.k,
            "tasks": self.tasks,
            "steps": self.steps,
            "hidden_steps": self.hidden_steps,
            "recall": round(self.recall, 4),
            "fallbacks": self.fallbacks,
            "fallback_rate": round(self.fallback_rate, 4),
            "mean_selected": round(self.mean_selected, 2),
            "full_tool_tokens": self.full_tool_tokens,
            "mean_selected_tool_tokens": round(self.selected_tool_tokens / self.steps, 1)
            if self.steps
            else 0.0,
            "tokenizer": self.tokenizer,
            "per_task": self.per_task,
        }


def _request_line(task: Any) -> str:
    """The first thing a real user would say, taken from the dev task.

    Using a generic "I need help" line would starve the router of the signal a
    real conversation provides, and make recall look worse than it is.
    """
    instructions = getattr(task.user_scenario, "instructions", None)
    if instructions is None:
        return "I need help with my orders, please."
    reason = getattr(instructions, "reason_for_call", None)
    if reason is None and isinstance(instructions, str):
        reason = instructions
    if reason is None:
        return "I need help with my orders, please."
    text = " ".join(str(reason).split())
    return text[:400] or "I need help with my orders, please."


def measure_k(
    config: Config, task_ids: Sequence[str], k: int, seed: int | None = None
) -> KResult:
    result = KResult(k=k)
    from ..upstream.probe import get_task

    for task_id in task_ids:
        task = get_task(task_id)
        criteria = task.evaluation_criteria
        actions = list(criteria.actions or []) if criteria else []
        communicated = ", ".join(criteria.communicate_info or []) if criteria else ""
        final = f"All done. {communicated}".strip() if communicated else "All done."

        router = ToolRouter(k=k)
        model = OracleModel(actions, final_message=final)
        run = run_official_episode(
            task_id, model, [_request_line(task), "Thanks."],
            seed=seed if seed is not None else config.seed, router=router,
        )
        result.tasks += 1
        task_hidden = 0
        for entry in run.route_log:
            result.steps += 1
            result.selected_sizes.append(len(entry["selected"]))
            if entry.get("hidden"):
                result.hidden_steps += 1
                task_hidden += 1
            if entry.get("fallback"):
                result.fallbacks += 1
        result.per_task.append(
            {
                "task_id": task_id,
                "steps": len(run.route_log),
                "hidden_steps": task_hidden,
                "reward": run.reward,
            }
        )
        if not result.tokenizer:
            full = _full_specs()
            estimate = estimate_tool_tokens(full)
            result.full_tool_tokens = estimate["tokens"]
            result.tokenizer = estimate["tokenizer"]
        result.selected_tool_tokens += _mean_selected_tokens(run.route_log, k)
    return result


def _full_specs() -> list[Any]:
    from ..upstream.probe import make_environment
    from ..adapters.tau2 import specs_from_tools

    return specs_from_tools(make_environment().get_tools())


def _mean_selected_tokens(route_log: list[dict[str, Any]], k: int) -> int:
    from ..upstream.probe import make_environment
    from ..adapters.tau2 import specs_from_tools

    specs = {spec.name: spec for spec in specs_from_tools(make_environment().get_tools())}
    total = 0
    for entry in route_log:
        chosen = [specs[name] for name in entry["selected"] if name in specs]
        total += estimate_tool_tokens(chosen)["tokens"]
    return total


def measure(
    config: Config, task_ids: Sequence[str], ks: Sequence[int] = (4, 6)
) -> list[KResult]:
    return [measure_k(config, task_ids, k) for k in ks]
