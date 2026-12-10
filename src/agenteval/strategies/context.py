"""C: send the policy plus a structured state plus a short window.

The full transcript grows without bound and buries the few facts that matter.
This module keeps those facts explicitly, each with the event that established
it and a quote, so a claim in the prompt can always be traced back to a message:

    verified user, target order, user constraints, pending action,
    the live confirmation, and every order status that has been observed.

Nothing is inferred from the task: every field comes from a visible message. A
field with no evidence stays empty, and an empty field is a fact the model is
told about rather than a gap it has to guess.

The raw transcript is never discarded - the trace keeps all of it; only what is
sent to the model is reduced.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any, Sequence

from ..messages import Message
from .base import StrategyCounters

ORDER_ID_RE = re.compile(r"(#[A-Z]\d{6,8}\b|ord-[A-Za-z0-9]+)")
AFFIRM_RE = re.compile(
    r"\b(yes|yeah|yep|sure|confirm|confirmed|go ahead|please do|that'?s right|correct|okay)\b",
    re.IGNORECASE,
)
RETRACT_RE = re.compile(
    r"\b(no|nope|actually|instead|never ?mind|don'?t|do not|forget it|"
    r"changed my mind|cancel that|not that)\b",
    re.IGNORECASE,
)
CONSTRAINT_RE = re.compile(
    r"\b(refund|gift card|original payment|store credit|no longer needed|"
    r"ordered by mistake|keep it|do not cancel|don't cancel|same address)\b",
    re.IGNORECASE,
)
WRITE_VERBS = (
    ("cancel", "cancel"),
    ("return", "return"),
    ("exchange", "exchange"),
    ("modify", "modify"),
    ("change", "modify"),
)

IDENTITY_TOOLS = ("find_user_id_by_email", "find_user_id_by_name_zip", "get_user_details")


@dataclass(frozen=True)
class Fact:
    """One value plus where it came from."""

    value: str
    event: int
    quote: str

    def to_dict(self) -> dict[str, Any]:
        return {"value": self.value, "event": self.event, "quote": self.quote}

    def render(self) -> str:
        return f"{self.value}  [event {self.event}: \"{self.quote}\"]"


@dataclass
class ConversationState:
    verified_user: Fact | None = None
    target_order: Fact | None = None
    constraints: list[Fact] = field(default_factory=list)
    pending_action: Fact | None = None
    confirmation: Fact | None = None
    observed_orders: dict[str, Fact] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "verified_user": self.verified_user.to_dict() if self.verified_user else None,
            "target_order": self.target_order.to_dict() if self.target_order else None,
            "constraints": [item.to_dict() for item in self.constraints],
            "pending_action": self.pending_action.to_dict() if self.pending_action else None,
            "confirmation": self.confirmation.to_dict() if self.confirmation else None,
            "observed_orders": {
                key: value.to_dict() for key, value in sorted(self.observed_orders.items())
            },
        }

    def render(self) -> str:
        lines = ["# Structured state (each value cites the event that established it)"]
        lines.append(f"verified_user: {self.verified_user.render() if self.verified_user else 'unknown'}")
        lines.append(f"target_order: {self.target_order.render() if self.target_order else 'unknown'}")
        if self.observed_orders:
            observed = "; ".join(
                f"{order_id}={fact.value} [event {fact.event}]"
                for order_id, fact in sorted(self.observed_orders.items())
            )
            lines.append(f"observed_orders: {observed}")
        else:
            lines.append("observed_orders: none read yet")
        if self.constraints:
            lines.append("user_constraints:")
            lines.extend(f"  - {item.render()}" for item in self.constraints)
        else:
            lines.append("user_constraints: none stated")
        lines.append(
            f"pending_action: {self.pending_action.render() if self.pending_action else 'none'}"
        )
        lines.append(
            f"confirmation: {self.confirmation.render() if self.confirmation else 'none'}"
        )
        return "\n".join(lines)


class ContextBuilder:
    """Builds the state and the reduced history."""

    def __init__(self, window: int = 4, counters: StrategyCounters | None = None) -> None:
        self.window = window
        self.counters = counters or StrategyCounters()
        self.state = ConversationState()
        self._last_user_quote = ""

    # -- observation ----------------------------------------------------------

    def update(self, message: Message) -> None:
        if message.role == "user":
            self._observe_user(message)
        elif message.role == "tool":
            self._observe_tool(message)
        elif message.role == "assistant":
            self._observe_assistant(message)

    def _observe_user(self, message: Message) -> None:
        text = message.content or ""
        self._last_user_quote = " ".join(text.split())[:80]

        for order_id in ORDER_ID_RE.findall(text):
            self.state.target_order = Fact(order_id, message.event, self._last_user_quote)
            break

        for match in CONSTRAINT_RE.finditer(text):
            phrase = match.group(0).lower()
            if all(item.value.lower() != phrase for item in self.state.constraints):
                self.state.constraints.append(Fact(phrase, message.event, self._last_user_quote))

        if RETRACT_RE.search(text):
            self.state.confirmation = None
            self.state.pending_action = None

        if AFFIRM_RE.search(text) and not RETRACT_RE.search(text):
            target = ORDER_ID_RE.findall(text)
            entity = target[0] if target else (
                self.state.target_order.value if self.state.target_order else None
            )
            action = self.state.pending_action.value.split(" ")[0] if self.state.pending_action else None
            if entity:
                self.state.confirmation = Fact(
                    f"{action or 'write'} {entity}", message.event, self._last_user_quote
                )

    def _observe_assistant(self, message: Message) -> None:
        if message.tool_calls:
            return
        text = (message.content or "").lower()
        order_ids = ORDER_ID_RE.findall(message.content or "")
        for verb, action in WRITE_VERBS:
            if verb in text:
                entity = order_ids[0] if order_ids else (
                    self.state.target_order.value if self.state.target_order else ""
                )
                self.state.pending_action = Fact(
                    f"{action} {entity}".strip(), message.event, (message.content or "")[:80]
                )
                return

    def _observe_tool(self, message: Message) -> None:
        payload = _payload(message)
        if message.name in IDENTITY_TOOLS and payload:
            user_id = payload.get("user_id") or (
                payload.get("value") if isinstance(payload.get("value"), str) else None
            )
            if user_id:
                self.state.verified_user = Fact(
                    str(user_id), message.event, str(user_id)
                )
        if message.name == "get_order_details" and payload:
            order = payload.get("order") if isinstance(payload.get("order"), dict) else payload
            order_id = order.get("order_id")
            status = order.get("status")
            if order_id and status:
                self.state.observed_orders[str(order_id)] = Fact(
                    str(status), message.event, f"{order_id} is {status}"
                )

    # -- rendering ------------------------------------------------------------

    def render_policy(self, public_policy: str) -> str:
        """Full policy, verbatim, followed by the state block."""
        return (
            public_policy.rstrip()
            + "\n\n"
            + self.state.render()
            + "\n\nUse the state above as the record of what has already been "
            "established. If a field says unknown, ask rather than assume.\n"
        )

    def window_history(self, history: Sequence[Message]) -> list[Message]:
        """The last N turns, with tool calls and results kept together."""
        blocks = _turn_blocks(history)
        if len(blocks) <= self.window:
            return list(history)
        kept = blocks[-self.window :]
        first_index = kept[0][0]
        # never start on a tool result whose request was cut off
        while first_index > 0 and history[first_index].role == "tool":
            first_index -= 1
        self.counters.context_builds += 1
        return list(history[first_index:])

    def build(
        self, history: Sequence[Message], public_policy: str
    ) -> tuple[list[Message], str]:
        return self.window_history(history), self.render_policy(public_policy)


def _payload(message: Message) -> dict[str, Any] | None:
    if not message.content:
        return None
    try:
        data = json.loads(message.content)
    except json.JSONDecodeError:
        return None
    return data if isinstance(data, dict) else None


def _turn_blocks(history: Sequence[Message]) -> list[tuple[int, int]]:
    """(start, end) index ranges, one per user turn or assistant tool call."""
    blocks: list[tuple[int, int]] = []
    index = 0
    while index < len(history):
        message = history[index]
        start = index
        if message.role == "assistant" and message.tool_calls:
            index += 1
            while index < len(history) and history[index].role == "tool":
                index += 1
        else:
            index += 1
        blocks.append((start, index))
    return blocks
