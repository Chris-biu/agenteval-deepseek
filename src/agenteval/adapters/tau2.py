"""Adapter between tau2-bench messages and this project's events.

Two directions, one rule: nothing is interpreted twice. The orchestrator owns
tool execution and turn advancement; this adapter only translates shapes and
keeps the call ids intact.

    tau2 AssistantMessage  <-  AssistantTurn        (model output)
    tau2 UserMessage/ToolMessage  ->  Message       (model input)
"""

from __future__ import annotations

import json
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


def backfill_tool_names(history: list[Message]) -> list[Message]:
    """Give tool messages the name of the call they answer.

    Upstream ``ToolMessage`` has no name field, only the call id, so a strategy
    that reasons about "which tool was used" would otherwise see ``None`` for
    every tool result.
    """
    names: dict[str, str] = {}
    fixed: list[Message] = []
    for message in history:
        for call in message.tool_calls:
            names[call.id] = call.name
        if message.role == "tool" and message.name is None and message.tool_call_id in names:
            message = Message(
                role=message.role,
                content=message.content,
                tool_call_id=message.tool_call_id,
                name=names[message.tool_call_id],
                event=message.event,
                meta=message.meta,
            )
        fixed.append(message)
    return fixed


def renumber(history: list[Message]) -> list[Message]:
    """Give every message a stable, gap-free event number.

    Strategies cite these numbers, so they must mean the same thing on every
    turn: the n-th message of the conversation is event n.
    """
    return [
        message
        if message.event == index
        else Message(
            role=message.role,
            content=message.content,
            tool_calls=message.tool_calls,
            tool_call_id=message.tool_call_id,
            name=message.name,
            event=index,
            meta=message.meta,
        )
        for index, message in enumerate(history, start=1)
    ]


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
        router: Any = None,
        context: Any = None,
        measure_tokens: bool = False,
    ) -> None:
        self.model = model
        self.specs = specs_from_tools(tools)
        self.domain_policy = domain_policy
        self.name = name
        self.steps = 0
        self.seen_inputs: list[dict[str, Any]] = []
        self._on_assistant = on_assistant
        self.router = router
        self.route_log: list[dict[str, Any]] = []
        self.context = context
        self.context_log: list[dict[str, Any]] = []
        self._observed = 0
        self.measure_tokens = measure_tokens
        self.prompt_tokens: list[int] = []
        self._encoding = None

    def _count_tokens(self, history: Sequence[Message], policy: str) -> int:
        if self._encoding is None:
            try:
                import tiktoken

                self._encoding = tiktoken.get_encoding("cl100k_base")
            except Exception:  # pragma: no cover - tokenizer is a soft dependency
                self._encoding = False
        text = policy + "\n" + "\n".join(
            (message.content or "") + json.dumps([c.to_dict() for c in message.tool_calls])
            for message in history
        )
        if self._encoding is False:
            return len(text) // 4
        return len(self._encoding.encode(text))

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
        history = renumber(backfill_tool_names(history))
        if self.context is not None:
            for message in history[self._observed :]:
                self.context.update(message)
            self._observed = len(history)
        self.seen_inputs.append(
            {
                "step": self.steps,
                "history_len": len(history),
                "incoming_role": history[-1].role if history else None,
                "incoming_tool_call_id": history[-1].tool_call_id if history else None,
                # what the model was *given*: user and tool content, not its own words
                "text": "\n".join(
                    item.content or "" for item in history if item.role in ("user", "tool")
                ),
                "user_text": "\n".join(
                    item.content or "" for item in history if item.role == "user"
                ),
                "tool_text": "\n".join(
                    item.content or "" for item in history if item.role == "tool"
                ),
                "assistant_text": "\n".join(
                    item.content or "" for item in history if item.role == "assistant"
                ),
            }
        )
        visible_tools = self.specs
        if self.router is not None:
            decision = self.router.select(history, self.specs)
            visible_tools = [spec for spec in self.specs if spec.name in decision.selected]
            self.route_log.append({"step": self.steps, **decision.to_dict()})
        model_history = history
        model_policy = self.domain_policy
        if self.context is not None:
            model_history, model_policy = self.context.build(history, self.domain_policy)
            self.context_log.append(
                {
                    "step": self.steps,
                    "full_messages": len(history),
                    "sent_messages": len(model_history),
                    "policy_chars": len(model_policy),
                }
            )
        # Recorded after the window is chosen: this is the text the model really
        # saw, including its own earlier turns.
        sent_text = model_policy + "\n" + "\n".join(
            item.content or "" for item in model_history
        )
        self.seen_inputs[-1].update(
            {
                "sent_messages": len(model_history),
                "sent_text": sent_text,
                "sent_user_text": "\n".join(
                    item.content or "" for item in model_history if item.role == "user"
                ),
            }
        )
        if self.measure_tokens:
            self.prompt_tokens.append(self._count_tokens(model_history, model_policy))
        turn = self.model.step(tuple(model_history), model_policy, visible_tools)
        self.steps += 1
        if self.router is not None:
            entry = self.route_log[-1]
            entry["requested"] = [call.name for call in turn.tool_calls]
            entry["hidden"] = [
                call.name for call in turn.tool_calls if call.name not in entry["selected"]
            ]
            self.router.note_hidden(entry["hidden"])
            self.router.note_turn(
                had_tool_call=bool(turn.tool_calls), progressed=bool(turn.content)
            )
        if self._on_assistant is not None:
            self._on_assistant(
                Message(
                    role="assistant",
                    content=turn.content,
                    tool_calls=turn.tool_calls,
                    event=self.steps,
                )
            )
        # The agent's own turn is part of what it will be shown next time.
        history.append(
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

    def _count_tokens(self, history: Sequence[Message], policy: str) -> int:
        if self._encoding is None:
            try:
                import tiktoken

                self._encoding = tiktoken.get_encoding("cl100k_base")
            except Exception:  # pragma: no cover - tokenizer is a soft dependency
                self._encoding = False
        text = policy + "\n" + "\n".join(
            (message.content or "") + json.dumps([c.to_dict() for c in message.tool_calls])
            for message in history
        )
        if self._encoding is False:
            return len(text) // 4
        return len(self._encoding.encode(text))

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

    def _count_tokens(self, history: Sequence[Message], policy: str) -> int:
        if self._encoding is None:
            try:
                import tiktoken

                self._encoding = tiktoken.get_encoding("cl100k_base")
            except Exception:  # pragma: no cover - tokenizer is a soft dependency
                self._encoding = False
        text = policy + "\n" + "\n".join(
            (message.content or "") + json.dumps([c.to_dict() for c in message.tool_calls])
            for message in history
        )
        if self._encoding is False:
            return len(text) // 4
        return len(self._encoding.encode(text))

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
