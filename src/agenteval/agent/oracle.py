"""A model that replays a task's expected actions.

This exists for one reason: to prove the adapter, the environment and the
official grader are wired correctly, by showing that the grader returns 1.0 when
the expected actions are actually performed. It is **not** an agent and its
reward is **not** an agent result - it is a plumbing check. Anything reported as
agent performance must come from a real model.

The class is also useful in the other direction: replaying a *subset* of the
actions is how the "does the grader notice a missing step" check is built.
"""

from __future__ import annotations

from typing import Any, Sequence

from ..messages import AssistantTurn, Message, ToolCall, ToolSpec


class OracleModel:
    name = "oracle-replay"

    def __init__(
        self,
        actions: Sequence[Any],
        final_message: str,
        skip: Sequence[int] = (),
    ) -> None:
        self.calls = [
            ToolCall(id=f"oracle-{index + 1}", name=action.name, arguments=dict(action.arguments))
            for index, action in enumerate(actions)
            if getattr(action, "requestor", "assistant") == "assistant"
            and index not in set(skip)
        ]
        self.final_message = final_message
        self.cursor = 0

    def step(
        self,
        visible_history: Sequence[Message],
        public_policy: str,
        tools: Sequence[ToolSpec],
    ) -> AssistantTurn:
        if self.cursor < len(self.calls):
            call = self.calls[self.cursor]
            self.cursor += 1
            return AssistantTurn(tool_calls=(call,))
        return AssistantTurn(content=self.final_message)


class SilentModel:
    """Never calls a tool; just greets. Used to show the grader discriminates."""

    name = "silent"

    def __init__(self, message: str = "Hello, how can I help you today?") -> None:
        self.message = message
        self.steps = 0

    def step(
        self,
        visible_history: Sequence[Message],
        public_policy: str,
        tools: Sequence[ToolSpec],
    ) -> AssistantTurn:
        self.steps += 1
        return AssistantTurn(content=self.message)
