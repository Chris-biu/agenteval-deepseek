"""A scripted stand-in for the model, plus the episode fixture format.

The double replaces only the model's answers. Everything else in the loop is
the real code path: argument validation, dispatch, the tool handler, the tool
result, the trace. That is what makes an offline episode worth inspecting.

A fixture is one JSON file:

```json
{
  "name": "order_cancel_basic",
  "description": "user changes target from A to B, then confirms B",
  "user": [
    {"text": "please cancel the order I bought by mistake"},
    {"text": "it is ord-B", "retract": true},
    {"text": "yes, cancel ord-B", "confirm": {"action": "cancel", "order_id": "ord-B"}}
  ],
  "steps": [
    {"type": "tool_call", "name": "get_order_details", "arguments": {"order_id": "ord-B"}},
    {"type": "reply", "content": "ord-B is pending. Cancel it?"}
  ]
}
```

``retract`` and ``confirm`` are the structured projection of the user's intent;
they are what the environment uses to decide whether a write is authorised.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Sequence

from ..env.practice import UserTurn
from ..messages import AssistantTurn, Message, ToolCall, ToolSpec


class ScriptExhausted(RuntimeError):
    """The scripted model ran out of steps before the episode ended."""


@dataclass
class EpisodeScript:
    name: str
    description: str
    user: list[UserTurn]
    steps: list[dict[str, Any]]
    source: Path | None = None
    expect: dict[str, Any] | None = None
    faults: list[dict[str, Any]] = field(default_factory=list)
    limits: dict[str, int] | None = None
    meta: dict[str, Any] = field(default_factory=dict)


_RESERVED_KEYS = {"name", "description", "user", "steps", "expect", "faults", "limits"}


def load_episode(path: str | Path) -> EpisodeScript:
    file = Path(path)
    data = json.loads(file.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise ValueError(f"{file}: fixture must be a JSON object")
    user_raw = data.get("user")
    steps = data.get("steps")
    if not isinstance(user_raw, list) or not user_raw:
        raise ValueError(f"{file}: 'user' must be a non-empty list")
    if not isinstance(steps, list) or not steps:
        raise ValueError(f"{file}: 'steps' must be a non-empty list")
    faults = data.get("faults") or []
    if not isinstance(faults, list):
        raise ValueError(f"{file}: 'faults' must be a list")
    expect = data.get("expect")
    if expect is not None and not isinstance(expect, dict):
        raise ValueError(f"{file}: 'expect' must be an object")
    limits = data.get("limits")
    if limits is not None:
        if not isinstance(limits, dict):
            raise ValueError(f"{file}: 'limits' must be an object")
        unknown = set(limits) - {"max_turns", "max_tool_calls"}
        if unknown:
            raise ValueError(f"{file}: unknown limit keys {sorted(unknown)}")
    return EpisodeScript(
        name=str(data.get("name") or file.stem),
        description=str(data.get("description") or ""),
        user=[UserTurn.from_dict(turn) for turn in user_raw],
        steps=steps,
        source=file,
        expect=expect,
        faults=faults,
        limits=limits,
        meta={k: v for k, v in data.items() if k not in _RESERVED_KEYS},
    )


class ScriptedModel:
    """Replays a fixed list of assistant turns.

    It records what it was shown, so a test can prove that the tool result the
    model receives carries the same call id as the request it made.
    """

    def __init__(self, steps: Sequence[dict[str, Any]], name: str = "scripted") -> None:
        self.steps = list(steps)
        self.name = name
        self.cursor = 0
        self.seen: list[dict[str, Any]] = []
        self._generated = 0

    @classmethod
    def from_script(cls, script: EpisodeScript) -> "ScriptedModel":
        return cls(script.steps, name=f"scripted:{script.name}")

    def step(
        self,
        visible_history: Sequence[Message],
        public_policy: str,
        tools: Sequence[ToolSpec],
    ) -> AssistantTurn:
        self.seen.append(
            {
                "history_len": len(visible_history),
                "last": visible_history[-1].to_dict() if visible_history else None,
                "tool_names": [spec.name for spec in tools],
                "policy_chars": len(public_policy),
            }
        )
        if self.cursor >= len(self.steps):
            raise ScriptExhausted(
                f"scripted model exhausted after {len(self.steps)} steps; "
                "the episode asked for another decision"
            )
        raw = self.steps[self.cursor]
        self.cursor += 1
        return self._to_turn(raw)

    def _to_turn(self, raw: dict[str, Any]) -> AssistantTurn:
        kind = raw.get("type")
        if kind == "reply":
            content = raw.get("content")
            if not isinstance(content, str) or not content.strip():
                raise ValueError("reply step needs non-empty 'content'")
            return AssistantTurn(content=content)
        if kind == "tool_call":
            name = raw.get("name")
            if not isinstance(name, str) or not name:
                raise ValueError("tool_call step needs 'name'")
            arguments = raw.get("arguments") or {}
            if not isinstance(arguments, dict):
                raise ValueError("tool_call 'arguments' must be an object")
            self._generated += 1
            call_id = str(raw.get("id") or f"call_{self._generated:03d}")
            return AssistantTurn(
                content=raw.get("content"),
                tool_calls=(ToolCall(id=call_id, name=name, arguments=arguments),),
            )
        raise ValueError(f"unknown step type {kind!r}")
