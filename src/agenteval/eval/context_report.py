"""Measure what C costs and saves on the dev set.

Two runs per task: baseline (full history, full policy) and C (full policy plus
state, last four turns). The comparison is the tokens actually handed to the
model, counted with the same tokenizer named in the report, not an estimate from
character counts.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Sequence

from ..agent.oracle import OracleModel
from ..config import Config
from .official import run_official_episode
from .routing_report import _request_line


@dataclass
class TaskDelta:
    task_id: str
    messages: int
    baseline_tokens: int
    context_tokens: int

    @property
    def delta(self) -> int:
        return self.context_tokens - self.baseline_tokens

    @property
    def ratio(self) -> float:
        return self.context_tokens / self.baseline_tokens if self.baseline_tokens else 0.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "task_id": self.task_id,
            "messages": self.messages,
            "baseline_tokens": self.baseline_tokens,
            "context_tokens": self.context_tokens,
            "delta": self.delta,
            "ratio": round(self.ratio, 3),
        }


@dataclass
class ContextResult:
    window: int
    tasks: list[TaskDelta] = field(default_factory=list)

    def _split(self, long_threshold: int = 18) -> tuple[list[TaskDelta], list[TaskDelta]]:
        short = [task for task in self.tasks if task.messages <= long_threshold]
        long = [task for task in self.tasks if task.messages > long_threshold]
        return short, long

    def to_dict(self) -> dict[str, Any]:
        short, long = self._split()
        return {
            "window": self.window,
            "tasks": [task.to_dict() for task in self.tasks],
            "short": {
                "count": len(short),
                "mean_delta": round(sum(t.delta for t in short) / len(short), 1) if short else None,
            },
            "long": {
                "count": len(long),
                "mean_delta": round(sum(t.delta for t in long) / len(long), 1) if long else None,
            },
            "totals": {
                "baseline": sum(t.baseline_tokens for t in self.tasks),
                "context": sum(t.context_tokens for t in self.tasks),
            },
        }


def measure_context(
    config: Config, task_ids: Sequence[str], window: int = 4, seed: int | None = None
) -> ContextResult:
    from ..strategies.context import ContextBuilder
    from ..upstream.probe import get_task

    result = ContextResult(window=window)
    for task_id in task_ids:
        task = get_task(task_id)
        criteria = task.evaluation_criteria
        actions = list(criteria.actions or []) if criteria else []
        final = "All done."
        script = [_request_line(task), "Thanks."]

        baseline = run_official_episode(
            task_id,
            OracleModel(actions, final_message=final),
            script,
            seed=seed if seed is not None else config.seed,
            measure_tokens=True,
        )
        with_context = run_official_episode(
            task_id,
            OracleModel(actions, final_message=final),
            script,
            seed=seed if seed is not None else config.seed,
            context=ContextBuilder(window=window),
            measure_tokens=True,
        )
        result.tasks.append(
            TaskDelta(
                task_id=task_id,
                messages=len(baseline.messages),
                baseline_tokens=sum(baseline.prompt_tokens),
                context_tokens=sum(with_context.prompt_tokens),
            )
        )
    return result
