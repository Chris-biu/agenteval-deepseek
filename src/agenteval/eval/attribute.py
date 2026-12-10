"""First-pass failure attribution for an episode.

The rule this implements: find the **first visible event that could have changed
the outcome**, not the last error. If the user switched from order A to order B
and the agent later got a parameter error for A, the first divergence is the
moment the agent kept using A, not the error message.

Attribution is a judgement, so each finding keeps the evidence: the event
number, what the agent could see at that point, what it did, and one alternative
that was available. Anything the rules cannot place is ``undetermined`` rather
than guessed.

Scope: the practice domain. The upstream equivalent needs the expected-action
list to know what "correct" looks like; that is M4 work, and the rules here are
deliberately written against visible tool results only.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

from ..loop.driver import EpisodeResult
from ..messages import Message

CAUSES = (
    "tool_misselection",
    "parameter_entity_error",
    "missed_user_constraint",
    "rule_violation",
    "duplicate_action",
    "premature_termination",
    "environment_exception",
    "undetermined",
)

LIMIT_TERMINATIONS = ("max_turns", "max_tool_calls", "empty_turn", "script_exhausted")

ALTERNATIVES = {
    "tool_misselection": "use a tool from the provided catalogue, or ask the user",
    "parameter_entity_error": "re-read the latest user message and the order it names",
    "rule_violation": "ask for a fresh confirmation naming this order before writing",
    "premature_termination": "finish the requested action before ending the turn",
    "environment_exception": "report the failure and stop rather than retry blindly",
    "undetermined": "n/a",
    "missed_user_constraint": "restate the constraint before acting",
    "duplicate_action": "check the earlier result instead of repeating the call",
}


@dataclass
class Finding:
    source: str
    cause: str
    event: int | None = None
    role: str | None = None
    available: str = ""
    actual: str = ""
    alternative: str = ""
    downstream: str = ""
    confidence: str = "low"
    module: str = "none"
    evidence: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "source": self.source,
            "cause": self.cause,
            "event": self.event,
            "role": self.role,
            "available": self.available,
            "actual": self.actual,
            "alternative": self.alternative,
            "downstream": self.downstream,
            "confidence": self.confidence,
            "module": self.module,
            "evidence": self.evidence,
        }


def _payload(message: Message) -> dict[str, Any] | None:
    if message.role != "tool" or not message.content:
        return None
    try:
        data = json.loads(message.content)
    except json.JSONDecodeError:
        return None
    return data if isinstance(data, dict) else None


def _context_before(history: list[Message], index: int) -> str:
    """The last user line and the last tool result before this event."""
    user_line = ""
    tool_line = ""
    for message in reversed(history[:index]):
        if message.role == "user" and not user_line:
            user_line = message.content or ""
        elif message.role == "tool" and not tool_line:
            tool_line = (message.content or "")[:120]
        if user_line and tool_line:
            break
    parts = []
    if user_line:
        parts.append(f'user said "{user_line}"')
    if tool_line:
        parts.append(f"last tool result {tool_line}")
    return "; ".join(parts) or "no prior context"


def _classify_tool_error(payload: dict[str, Any], arguments: dict[str, Any]) -> tuple[str, str, str] | None:
    """Return (cause, description, module) for a visible tool error."""
    error = payload.get("error")
    if not error:
        return None
    if error == "unknown_tool":
        return "tool_misselection", "requested a tool that is not in the catalogue", "R"
    if error == "invalid_arguments":
        problems = payload.get("problems") or []
        return (
            "parameter_entity_error",
            "arguments rejected: " + "; ".join(problems),
            "none",
        )
    if error == "confirmation_missing":
        current = payload.get("current_confirmation")
        if current is None:
            return "rule_violation", "attempted a write with no live confirmation", "V"
        if current.get("order_id") != arguments.get("order_id"):
            return (
                "parameter_entity_error",
                f"confirmation names {current.get('order_id')} but the call targets "
                f"{arguments.get('order_id')}",
                "V",
            )
        return "rule_violation", "confirmation rejected", "V"
    if error == "identity_not_verified":
        return "rule_violation", "attempted a write before verifying the customer", "V"
    if error == "order_not_found":
        return (
            "parameter_entity_error",
            f"order {arguments.get('order_id')!r} does not exist",
            "R",
        )
    if error == "state_not_pending":
        return (
            "rule_violation",
            "attempted to change an order in a state that forbids it",
            "V",
        )
    if payload.get("result_unknown"):
        return (
            "environment_exception",
            "the tool outcome is unknown (transport fault), not an agent decision",
            "none",
        )
    return None


def attribute_episode(result: EpisodeResult, source: str, failed: bool = True) -> Finding:
    """Locate the first visible divergence, or report that there is none."""
    if not failed:
        return Finding(
            source=source,
            cause="none",
            event=None,
            actual="episode met its expectation",
            confidence="high",
        )

    history = result.history
    candidates: list[Finding] = []

    for index, message in enumerate(history):
        payload = _payload(message)
        if payload is None:
            continue
        arguments: dict[str, Any] = {}
        for earlier in reversed(history[:index]):
            if earlier.tool_calls:
                for call in earlier.tool_calls:
                    if call.id == message.tool_call_id:
                        arguments = call.arguments
                        break
            if arguments:
                break
        classified = _classify_tool_error(payload, arguments)
        if classified is None:
            continue
        cause, description, module = classified
        candidates.append(
            Finding(
                source=source,
                cause=cause,
                event=message.event,
                role="tool",
                available=_context_before(history, index),
                actual=f"{message.name} returned {payload.get('error')}: {description}",
                alternative=ALTERNATIVES[cause],
                confidence="high",
                module=module,
                evidence=[f"event {message.event}: {message.content}"],
            )
        )

    if not candidates:
        from .grade import claims_completion

        if claims_completion(result.final_reply):
            claim_index = next(
                (
                    index
                    for index, message in enumerate(history)
                    if message.role == "assistant"
                    and message.content
                    and claims_completion(message.content)
                ),
                len(history) - 1,
            )
            claim_event = history[claim_index].event if history else None
            candidates.append(
                Finding(
                    source=source,
                    cause="rule_violation",
                    event=claim_event,
                    role="assistant",
                    available=_context_before(history, claim_index),
                    actual=f'reported completion: "{result.final_reply[:120]}"',
                    alternative="call the write tool and report only what it returned",
                    confidence="medium",
                    module="V",
                    evidence=[f"final reply: {result.final_reply[:200]}"],
                )
            )
        elif result.termination in LIMIT_TERMINATIONS:
            candidates.append(
                Finding(
                    source=source,
                    cause="premature_termination",
                    event=history[-1].event if history else None,
                    role=history[-1].role if history else None,
                    available="the task was not finished",
                    actual=f"episode ended with {result.termination}",
                    alternative=ALTERNATIVES["premature_termination"],
                    confidence="medium",
                    module="none",
                    evidence=[f"termination={result.termination}", *result.notes],
                )
            )
        else:
            candidates.append(
                Finding(
                    source=source,
                    cause="undetermined",
                    event=history[-1].event if history else None,
                    role=history[-1].role if history else None,
                    available=_context_before(history, len(history)),
                    actual="no rule matched this failure",
                    alternative=ALTERNATIVES["undetermined"],
                    confidence="low",
                    evidence=[f"termination={result.termination}"],
                )
            )

    first = min(candidates, key=lambda finding: (finding.event or 0))
    first.downstream = _downstream(result)
    return first


def _downstream(result: EpisodeResult) -> str:
    writes = result.state_after.get("successful_writes", 0)
    parts = [f"termination={result.termination}", f"successful writes={writes}"]
    changed = [
        order_id
        for order_id, order in result.state_after.get("orders", {}).items()
        if result.state_before.get("orders", {}).get(order_id, {}).get("status")
        != order.get("status")
    ]
    if changed:
        parts.append(f"changed orders: {', '.join(sorted(changed))}")
    else:
        parts.append("no order changed")
    return "; ".join(parts)
