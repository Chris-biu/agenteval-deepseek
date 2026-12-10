"""Message and tool value objects shared by every layer.

Deliberately small and provider-neutral: a decision model returns an assistant
turn, which is either a public reply, one or more tool requests, or both. Tool
results carry the request id back so a trace can pair them without guessing.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Literal

Role = Literal["system", "user", "assistant", "tool"]


@dataclass(frozen=True)
class ToolCall:
    """A request from the model to run one tool."""

    id: str
    name: str
    arguments: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {"id": self.id, "name": self.name, "arguments": self.arguments}


@dataclass(frozen=True)
class ToolResult:
    """Outcome of one dispatched request.

    ``ok`` is about the tool, not about the task: a business rule can refuse a
    cancellation and still return a well-formed, non-exceptional result that the
    model is expected to read and act on.
    """

    call_id: str
    name: str
    ok: bool
    payload: dict[str, Any] = field(default_factory=dict)
    error: str | None = None
    cached: bool = False

    @property
    def content(self) -> str:
        body = {"ok": self.ok}
        if self.error:
            body["error"] = self.error
        body.update(self.payload)
        return json.dumps(body, ensure_ascii=False, sort_keys=True)

    def to_dict(self) -> dict[str, Any]:
        return {
            "call_id": self.call_id,
            "name": self.name,
            "ok": self.ok,
            "error": self.error,
            "cached": self.cached,
            "payload": self.payload,
        }


@dataclass(frozen=True)
class Message:
    """One visible entry in the conversation."""

    role: Role
    content: str | None = None
    tool_calls: tuple[ToolCall, ...] = ()
    tool_call_id: str | None = None
    name: str | None = None
    event: int = 0
    meta: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        data: dict[str, Any] = {"role": self.role}
        if self.content is not None:
            data["content"] = self.content
        if self.tool_calls:
            data["tool_calls"] = [call.to_dict() for call in self.tool_calls]
        if self.tool_call_id:
            data["tool_call_id"] = self.tool_call_id
        if self.name:
            data["name"] = self.name
        return data


@dataclass(frozen=True)
class ToolSpec:
    """A tool the model is allowed to request, with its argument schema.

    The schema subset is the one this project validates by hand: an object with
    typed properties, a required list, enums and a closed set of keys. That is
    all the Retail tools need, and it keeps validation auditable.
    """

    name: str
    description: str
    parameters: dict[str, Any]
    writes: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "description": self.description,
            "parameters": self.parameters,
        }


@dataclass
class AssistantTurn:
    """What one decision step returns."""

    content: str | None = None
    tool_calls: tuple[ToolCall, ...] = ()

    def as_message(self, event: int = 0) -> Message:
        return Message(
            role="assistant",
            content=self.content,
            tool_calls=self.tool_calls,
            event=event,
        )


def tool_message(result: ToolResult, event: int = 0) -> Message:
    return Message(
        role="tool",
        content=result.content,
        tool_call_id=result.call_id,
        name=result.name,
        event=event,
        meta={"ok": result.ok, "error": result.error, "cached": result.cached},
    )
