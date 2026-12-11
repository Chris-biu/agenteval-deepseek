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

    WRITE_TOOLS = (
        "cancel_pending_order",
        "return_delivered_order_items",
        "exchange_delivered_order_items",
        "modify_pending_order_items",
        "modify_pending_order_payment",
        "modify_pending_order_address",
        "modify_user_address",
    )

    def __init__(
        self,
        actions: Sequence[Any],
        final_message: str,
        skip: Sequence[int] = (),
        propose_before_write: bool = False,
    ) -> None:
        self.calls = [
            ToolCall(id=f"oracle-{index + 1}", name=action.name, arguments=dict(action.arguments))
            for index, action in enumerate(actions)
            if getattr(action, "requestor", "assistant") == "assistant"
            and index not in set(skip)
        ]
        self.final_message = final_message
        self.cursor = 0
        self.propose_before_write = propose_before_write
        self._proposed_for: str | None = None

    def step(
        self,
        visible_history: Sequence[Message],
        public_policy: str,
        tools: Sequence[ToolSpec],
    ) -> AssistantTurn:
        if self.cursor < len(self.calls):
            call = self.calls[self.cursor]
            if (
                self.propose_before_write
                and call.name in self.WRITE_TOOLS
                and self._proposed_for != call.id
            ):
                # A competent agent asks before writing. The scripted user's next
                # line is the confirmation, which is what V checks.
                self._proposed_for = call.id
                entity = call.arguments.get("order_id") or call.arguments.get("user_id") or ""
                verb = call.name.split("_")[0]
                return AssistantTurn(
                    content=(
                        f"I can {verb} that for {entity}. "
                        "The details above are correct - do you confirm?"
                    )
                )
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
