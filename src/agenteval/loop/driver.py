"""The episode driver: user turn -> decision -> tool dispatch -> user turn.

Who does what, because this is the place where double execution creeps in:

* the **driver** advances the conversation, dispatches tool requests and decides
  when to stop;
* the **model** only returns one assistant turn;
* the **dispatcher** executes at most one request per call id;
* the **environment** only executes one already-validated request.

A tool request is dispatched at most once per call id, so a re-delivered receipt
returns the cached result and performs no second write.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Any, Callable, Sequence

from ..agent.base import DecisionModel
from ..agent.scripted import ScriptExhausted
from ..env.practice import PracticeRetailEnv, UserTurn
from ..messages import Message, ToolCall, ToolSpec, tool_message
from .dispatch import ToolDispatcher
from .faults import FaultInjector
from .recovery import UnknownWrite

TERMINATIONS = (
    "user_stop",
    "max_turns",
    "max_tool_calls",
    "script_exhausted",
    "empty_turn",
    "error",
)


@dataclass(frozen=True)
class EpisodeLimits:
    max_turns: int = 30
    max_tool_calls: int = 60

    @classmethod
    def from_config(cls, limits: Any) -> "EpisodeLimits":
        return cls(max_turns=limits.max_turns, max_tool_calls=limits.max_tool_calls)


@dataclass
class EpisodeResult:
    termination: str
    turns: int
    tool_calls: int
    writes: int
    history: list[Message]
    state_before: dict[str, Any]
    state_after: dict[str, Any]
    dispatch_log: list[dict[str, Any]] = field(default_factory=list)
    unknown_writes: list[UnknownWrite] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    @property
    def finished_cleanly(self) -> bool:
        return self.termination == "user_stop"

    @property
    def final_reply(self) -> str:
        for message in reversed(self.history):
            if message.role == "assistant" and message.content:
                return message.content
        return ""

    def summary(self) -> dict[str, Any]:
        return {
            "termination": self.termination,
            "turns": self.turns,
            "tool_calls": self.tool_calls,
            "writes": self.writes,
            "events": len(self.history),
            "notes": list(self.notes),
            "unknown_writes": [record.to_dict() for record in self.unknown_writes],
            "state_before": self.state_before,
            "state_after": self.state_after,
        }


def _emit(
    history: list[Message],
    message: Message,
    on_event: Callable[[Message], None] | None,
) -> Message:
    numbered = replace(message, event=len(history) + 1)
    history.append(numbered)
    if on_event is not None:
        on_event(numbered)
    return numbered


def run_episode(
    env: PracticeRetailEnv,
    user_turns: Sequence[UserTurn],
    model: DecisionModel,
    limits: EpisodeLimits | None = None,
    policy: str | None = None,
    on_event: Callable[[Message], None] | None = None,
    injector: FaultInjector | None = None,
    dispatcher: ToolDispatcher | None = None,
) -> EpisodeResult:
    """Run one episode to a recorded termination reason."""
    limits = limits or EpisodeLimits()
    policy_text = policy if policy is not None else _default_policy(env)
    tools: list[ToolSpec] = env.tool_specs()
    dispatcher = dispatcher or ToolDispatcher(env, tools, injector=injector)

    if not user_turns:
        raise ValueError("an episode needs at least one user turn")

    state_before = env.snapshot()
    history: list[Message] = []
    notes: list[str] = []
    turns = 0
    tool_calls_made = 0

    first = user_turns[0]
    _emit(history, Message(role="user", content=first.text), on_event)
    env.apply_user_turn(first, event=history[-1].event)
    next_user = 1
    termination = "error"

    while True:
        if turns >= limits.max_turns:
            termination = "max_turns"
            notes.append(f"stopped after {turns} model turns (limit {limits.max_turns})")
            break

        try:
            turn = model.step(tuple(history), policy_text, tools)
        except ScriptExhausted as exc:
            termination = "script_exhausted"
            notes.append(str(exc))
            break
        except Exception as exc:  # a model failure must end the episode, not crash the run
            termination = "error"
            notes.append(f"{type(exc).__name__}: {exc}")
            break

        turns += 1
        assistant = _emit(history, turn.as_message(), on_event)

        if turn.tool_calls:
            hit_tool_cap = False
            for call in turn.tool_calls:
                if tool_calls_made >= limits.max_tool_calls:
                    termination = "max_tool_calls"
                    notes.append(
                        f"stopped after {tool_calls_made} tool calls "
                        f"(limit {limits.max_tool_calls})"
                    )
                    hit_tool_cap = True
                    break
                result = dispatcher.dispatch(call, event=assistant.event)
                tool_calls_made += 1
                _emit(history, tool_message(result), on_event)
            if hit_tool_cap:
                break
            continue

        if not assistant.content:
            termination = "empty_turn"
            notes.append("assistant turn had neither content nor a tool request")
            break

        if next_user >= len(user_turns):
            termination = "user_stop"
            break

        turn_in = user_turns[next_user]
        next_user += 1
        _emit(history, Message(role="user", content=turn_in.text), on_event)
        env.apply_user_turn(turn_in, event=history[-1].event)

    state_after = env.snapshot()
    return EpisodeResult(
        termination=termination,
        turns=turns,
        tool_calls=tool_calls_made,
        writes=env.successful_writes,
        history=history,
        state_before=state_before,
        state_after=state_after,
        dispatch_log=list(dispatcher.log),
        unknown_writes=list(dispatcher.unknown),
        notes=notes,
    )


def _default_policy(env: PracticeRetailEnv) -> str:
    from ..env.practice import PRACTICE_POLICY

    return PRACTICE_POLICY
