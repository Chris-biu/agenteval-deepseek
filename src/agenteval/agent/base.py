"""The single-step decision interface.

One call to :meth:`DecisionModel.step` performs exactly one model decision. It
must not execute tools, advance the user simulator or decide that the episode is
over: those belong to the driver, so that a live run and an offline run differ
only in who answers the call.
"""

from __future__ import annotations

from typing import Protocol, Sequence, runtime_checkable

from ..messages import AssistantTurn, Message, ToolSpec


@runtime_checkable
class DecisionModel(Protocol):
    """Anything that can produce the next assistant turn."""

    name: str

    def step(
        self,
        visible_history: Sequence[Message],
        public_policy: str,
        tools: Sequence[ToolSpec],
    ) -> AssistantTurn:
        """Return one assistant turn given only what the agent may see."""
        ...
