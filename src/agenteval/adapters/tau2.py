"""Adapter between tau2-bench messages and this project's events.

Two directions, one rule: nothing is interpreted twice. The orchestrator owns
tool execution and turn advancement; this adapter only translates shapes and
keeps the call ids intact.

    tau2 AssistantMessage  <-  AssistantTurn        (model output)
    tau2 UserMessage/ToolMessage  ->  Message       (model input)
"""

from __future__ import annotations

from typing import Any, Sequence

from tau2.agent.base import BaseAgent, ValidAgentInputMessage
from tau2.data_model.message import (
    AssistantMessage,
    Message as Tau2Message,
    MultiToolMessage,
    SystemMessage,
    ToolCall as Tau2ToolCall,
    ToolMessage,
    UserMessage,
)
from tau2.user.base import BaseUser, STOP, UserState, ValidUserInputMessage

from ..agent.base import DecisionModel
from ..messages import AssistantTurn, Message, ToolCall, ToolSpec


def _spec_from_tool(tool: Any) -> ToolSpec:
    schema = tool.openai_schema
    body = schema.get("function", schema)
    tool_type = getattr(tool, "tool_type", None)
    writes = str(getattr(tool_type, "value", tool_type)).lower() == "write"
    return ToolSpec(
        name=body["name"],
        description=body.get("description", ""),
        parameters=body.get("parameters", {"type": "object", "properties": {}}),
        writes=writes,
    )


def specs_from_tools(tools: Sequence[Any]) -> list[ToolSpec]:
    return [_spec_from_tool(tool) for tool in tools]


def to_project_messages(message: Tau2Message) -> list[Message]:
    """Translate one upstream message into zero or more project messages."""
    if isinstance(message, MultiToolMessage):
        return [to_project_messages(item)[0] for item in message.tool_messages]
    if isinstance(message, UserMessage):
        calls = tuple(
            ToolCall(id=call.id, name=call.name, arguments=call.arguments or {})
            for call in (message.tool_calls or [])
        )
        return [Message(role="user", content=message.content, tool_calls=calls)]
    if isinstance(message, AssistantMessage):
        calls = tuple(
            ToolCall(id=call.id, name=call.name, arguments=call.arguments or {})
            for call in (message.tool_calls or [])
        )
        return [Message(role="assistant", content=message.content, tool_calls=calls)]
    if isinstance(message, ToolMessage):
        return [
            Message(
                role="tool",
                content=message.content,
                tool_call_id=message.id,
                meta={"error": message.error, "requestor": message.requestor},
            )
        ]
    if isinstance(message, SystemMessage):
        return [Message(role="system", content=message.content)]
    raise TypeError(f"unsupported upstream message type: {type(message).__name__}")


def to_tau2_assistant(turn: AssistantTurn) -> AssistantMessage:
    calls = (
        [
            Tau2ToolCall(
                id=call.id, name=call.name, arguments=call.arguments, requestor="assistant"
            )
            for call in turn.tool_calls
        ]
        if turn.tool_calls
        else None
    )
    return AssistantMessage(role="assistant", content=turn.content, tool_calls=calls)


class Tau2Agent(BaseAgent[list[Message]]):
    """Presents a :class:`DecisionModel` as an upstream agent.

    The state is the list of project messages the agent has been shown, which is
    exactly what gets passed to ``step``. Keeping it here (rather than in the
    model) means the adapter can hand the same history to any model and the
    leak check can inspect precisely what the model saw.
    """

    def __init__(
        self,
        model: DecisionModel,
        tools: Sequence[Any],
        domain_policy: str,
        name: str = "agenteval",
        on_assistant: Any = None,
    ) -> None:
        self.model = model
        self.specs = specs_from_tools(tools)
        self.domain_policy = domain_policy
        self.name = name
        self.steps = 0
        self.seen_inputs: list[dict[str, Any]] = []
        self._on_assistant = on_assistant

    def get_init_state(
        self, message_history: Sequence[Tau2Message] | None = None
    ) -> list[Message]:
        state: list[Message] = []
        for message in message_history or []:
            state.extend(to_project_messages(message))
        return state

    def generate_next_message(
        self, message: ValidAgentInputMessage | None, state: list[Message]
    ) -> tuple[AssistantMessage, list[Message]]:
        history = list(state)
        if message is not None:  # the orchestrator opens the conversation with None
            history.extend(to_project_messages(message))
        self.seen_inputs.append(
            {
                "step": self.steps,
                "history_len": len(history),
                "incoming_role": history[-1].role if history else None,
                "incoming_tool_call_id": history[-1].tool_call_id if history else None,
                "text": "\n".join(
                    item.content or "" for item in history if item.role != "tool"
                ),
            }
        )
        turn = self.model.step(tuple(history), self.domain_policy, self.specs)
        self.steps += 1
        if self._on_assistant is not None:
            self._on_assistant(
                Message(
                    role="assistant",
                    content=turn.content,
                    tool_calls=turn.tool_calls,
                    event=self.steps,
                )
            )
        return to_tau2_assistant(turn), history


class ScriptedUser(BaseUser):
    """A user that says a fixed list of things, then stops.

    Used to exercise the official orchestrator and grader without a model. The
    script is per-run fixture data, not a simulator: it never reacts to what the
    agent says, which is exactly why it is only used for plumbing checks.
    """

    def __init__(self, script: Sequence[str], instructions: str | None = None) -> None:
        super().__init__(instructions=instructions)
        self.script = list(script)
        self.cursor = 0
        self.seed: int | None = None

    def set_seed(self, seed: int) -> None:
        """A fixed script has no randomness; accept the seed and keep going.

        The base class raises when no LLM is configured, which would make an
        offline run impossible.
        """
        self.seed = seed

    def get_init_state(
        self, message_history: Sequence[Tau2Message] | None = None
    ) -> UserState:
        return UserState(system_messages=[], messages=list(message_history or []))

    @classmethod
    def is_stop(cls, message: UserMessage) -> bool:
        if message.is_tool_call():
            return False
        return STOP in (message.content or "")

    def generate_next_message(
        self, message: ValidUserInputMessage, state: UserState
    ) -> tuple[UserMessage, UserState]:
        state.messages.append(message)
        if self.cursor >= len(self.script):
            reply = UserMessage(role="user", content=STOP)
        else:
            reply = UserMessage(role="user", content=self.script[self.cursor])
            self.cursor += 1
        state.messages.append(reply)
        return reply, state


class ObservingUser(BaseUser):
    """Forwards to another user simulator and reports each user turn.

    Used so a strategy can watch the conversation without the strategy being
    part of the simulator.
    """

    def __init__(self, inner: BaseUser, on_user: Any = None) -> None:
        self._inner = inner
        self._on_user = on_user
        self._count = 0

    def get_init_state(self, message_history: Any = None) -> UserState:
        return self._inner.get_init_state(message_history)

    def set_seed(self, seed: int) -> None:
        setter = getattr(self._inner, "set_seed", None)
        if setter is not None:
            setter(seed)

    @classmethod
    def is_stop(cls, message: UserMessage) -> bool:
        if message.is_tool_call():
            return False
        return STOP in (message.content or "")

    def generate_next_message(
        self, message: ValidUserInputMessage, state: UserState
    ) -> tuple[UserMessage, UserState]:
        reply, state = self._inner.generate_next_message(message, state)
        self._count += 1
        if self._on_user is not None:
            self._on_user(
                Message(role="user", content=reply.content, event=self._count)
            )
        return reply, state

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)
