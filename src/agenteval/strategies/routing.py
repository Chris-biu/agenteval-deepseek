"""R: choose which tools the model is shown.

The catalogue is small (15 tools) but the plan's question is whether a smaller,
stage-appropriate catalogue helps or hurts. This module only changes **what the
model sees**; the environment still holds every tool, so a hidden tool cannot
make a call fail — it can only stop the model from thinking of it.

Scoring is deliberately simple and auditable:

    score(tool) = 2 * matching query terms
                + stage bonus
                + 0.5 if a word of the tool name appears in the query

Stage comes from the visible history, not from the task: unverified, reading an
order, about to write, or browsing. Required tools are added after scoring, so a
low-scoring but necessary tool (identity, the order read, the write that matches
the user's verb) cannot fall out.

Fallback to the full catalogue happens on an empty selection, a best score below
the threshold, or a stall (two turns with no tool call and no progress). Every
fallback records its reason.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any, Sequence

from ..messages import Message, ToolSpec
from .base import StrategyCounters

#: Hand-built functional index over the pinned retail catalogue.
TOOL_INDEX: dict[str, dict[str, Any]] = {
    "find_user_id_by_email": {
        "category": "identity",
        "keywords": ["email", "account", "user", "customer", "identify", "authenticate", "lookup"],
    },
    "find_user_id_by_name_zip": {
        "category": "identity",
        "keywords": ["name", "zip", "postal", "account", "customer", "identify", "authenticate"],
    },
    "get_user_details": {
        "category": "identity",
        "keywords": ["profile", "account", "user", "customer", "details", "address", "payment method"],
    },
    "get_order_details": {
        "category": "order",
        "keywords": ["order", "status", "where", "tracking", "items", "details", "check"],
    },
    "cancel_pending_order": {
        "category": "order_write",
        "keywords": ["cancel", "cancellation", "bought by mistake", "no longer needed", "stop"],
    },
    "modify_pending_order_items": {
        "category": "order_write",
        "keywords": ["modify", "change item", "different item", "size", "colour", "color", "swap item"],
    },
    "modify_pending_order_payment": {
        "category": "order_write",
        "keywords": ["payment", "pay", "card", "method", "charge", "billing"],
    },
    "modify_pending_order_address": {
        "category": "order_write",
        "keywords": ["address", "shipping", "deliver to", "ship to"],
    },
    "modify_user_address": {
        "category": "user_write",
        "keywords": ["default address", "profile address", "home address", "move"],
    },
    "return_delivered_order_items": {
        "category": "aftersale",
        "keywords": ["return", "send back", "refund", "returned"],
    },
    "exchange_delivered_order_items": {
        "category": "aftersale",
        "keywords": ["exchange", "replace", "swap", "different size", "different colour", "different color"],
    },
    "get_product_details": {
        "category": "product",
        "keywords": ["product", "item", "specification", "options", "available", "price"],
    },
    "list_all_product_types": {
        "category": "product",
        "keywords": ["product type", "catalogue", "catalog", "what do you sell", "types"],
    },
    "calculate": {
        "category": "utility",
        "keywords": ["calculate", "total", "sum", "difference", "price difference", "how much"],
    },
    "transfer_to_human_agents": {
        "category": "utility",
        "keywords": ["human", "agent", "supervisor", "escalate", "transfer"],
    },
}

STAGE_BONUS = {
    "identity": {"identity": 1.5},
    "order": {"order": 1.0, "aftersale": 0.5},
    "write": {"order_write": 1.5, "aftersale": 1.0, "utility": 0.5},
    "browse": {"product": 0.5},
}

IDENTITY_TOOLS = ("find_user_id_by_email", "find_user_id_by_name_zip", "get_user_details")

ORDER_ID_RE = re.compile(r"(#[A-Z]\d{6,8}\b|ord-[A-Za-z0-9]+)")
WRITE_VERBS = (
    ("cancel", "cancel_pending_order"),
    ("return", "return_delivered_order_items"),
    ("exchange", "exchange_delivered_order_items"),
    ("swap", "exchange_delivered_order_items"),
    ("modify", "modify_pending_order_items"),
    ("change", "modify_pending_order_items"),
    ("payment", "modify_pending_order_payment"),
    ("address", "modify_pending_order_address"),
)


@dataclass
class RoutingDecision:
    selected: list[str]
    scores: dict[str, float]
    stage: str
    k: int
    fallback: bool = False
    reason: str | None = None
    required: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "selected": list(self.selected),
            "scores": dict(self.scores),
            "stage": self.stage,
            "k": self.k,
            "fallback": self.fallback,
            "reason": self.reason,
            "required": list(self.required),
        }


class ToolRouter:
    def __init__(
        self,
        k: int = 6,
        threshold: float = 1.0,
        counters: StrategyCounters | None = None,
    ) -> None:
        if k <= 0:
            raise ValueError("k must be positive")
        self.k = k
        self.threshold = threshold
        self.counters = counters or StrategyCounters()
        self.stall_turns = 0
        self.recovered: set[str] = set()
        self.decisions: list[RoutingDecision] = []

    # -- observation ----------------------------------------------------------

    def note_turn(self, had_tool_call: bool, progressed: bool) -> None:
        """Track stalls so the next turn can fall back."""
        if had_tool_call or progressed:
            self.stall_turns = 0
        else:
            self.stall_turns += 1

    def note_hidden(self, names: Sequence[str]) -> None:
        """Remember a tool the model asked for but could not see.

        The model knows the tool names from the policy text, so it can request a
        hidden one. Next turn it is forced back into the catalogue: a tool that
        was needed once is not allowed to stay hidden.
        """
        for name in names:
            if name:
                self.recovered.add(name)

    # -- selection ------------------------------------------------------------

    def select(
        self, history: Sequence[Message], tools: Sequence[ToolSpec]
    ) -> RoutingDecision:
        names = [tool.name for tool in tools]
        query = _query_text(history)
        stage = _stage(history)
        terms = set(re.findall(r"[a-z_]+", query.lower()))

        scores: dict[str, float] = {}
        for name in names:
            entry = TOOL_INDEX.get(name)
            if entry is None:
                scores[name] = 0.0
                continue
            score = 0.0
            for keyword in entry["keywords"]:
                if " " in keyword:
                    if keyword in query.lower():
                        score += 2.0
                elif keyword in terms:
                    score += 2.0
            for word in name.split("_"):
                if word in terms:
                    score += 0.5
            score += STAGE_BONUS.get(stage, {}).get(entry["category"], 0.0)
            scores[name] = round(score, 3)

        ranked = sorted(names, key=lambda name: (-scores[name], name))
        top = ranked[: self.k]
        required = _required_tools(stage, query, names)
        required.extend(name for name in self.recovered if name in names)
        required = list(dict.fromkeys(required))
        selected = list(dict.fromkeys([*top, *required]))

        fallback = False
        reason = None
        if not selected:
            fallback, reason = True, "empty_selection"
        elif max(scores.values(), default=0.0) < self.threshold:
            fallback, reason = True, "below_threshold"
        elif self.stall_turns >= 2:
            fallback, reason = True, "stalled_without_tool"

        if fallback:
            selected = list(names)
            self.counters.routing_fallbacks += 1

        self.counters.routing_rounds += 1
        decision = RoutingDecision(
            selected=selected,
            scores=scores,
            stage=stage,
            k=self.k,
            fallback=fallback,
            reason=reason,
            required=required,
        )
        self.decisions.append(decision)
        return decision


def _query_text(history: Sequence[Message]) -> str:
    parts: list[str] = []
    for message in reversed(history):
        if message.role == "user" and message.content:
            parts.append(message.content)
            break
    for message in reversed(history):
        if message.role == "tool" and message.content:
            parts.append(message.content[:400])
            break
    return "\n".join(parts)


def _authenticated(history: Sequence[Message]) -> bool:
    """The policy's authentication step is ``get_user_details``, not a lookup."""
    return any(
        message.role == "tool" and message.name == "get_user_details" for message in history
    )


def _stage(history: Sequence[Message]) -> str:
    if not _authenticated(history):
        return "identity"
    last_assistant = next(
        (m.content for m in reversed(history) if m.role == "assistant" and m.content), ""
    ) or ""
    last_user = next(
        (m.content for m in reversed(history) if m.role == "user" and m.content), ""
    ) or ""
    if any(verb in last_assistant.lower() for verb, _ in WRITE_VERBS):
        return "write"
    if any(verb in last_user.lower() for verb, _ in WRITE_VERBS):
        return "write"
    if ORDER_ID_RE.search(last_user) or ORDER_ID_RE.search(last_assistant):
        return "order"
    return "browse"


def _required_tools(stage: str, query: str, names: Sequence[str]) -> list[str]:
    """Tools the current turn cannot do without, added after scoring.

    A low-scoring tool that is obviously needed must not fall out of the
    catalogue just because the user phrased the request without its keywords.
    """
    required: list[str] = []
    if stage == "identity":
        required.extend(name for name in IDENTITY_TOOLS if name in names)

    lowered = query.lower()
    if ORDER_ID_RE.search(query) and "get_order_details" in names:
        required.append("get_order_details")
    if stage in ("write", "order") and "get_order_details" in names:
        # the policy requires checking the order state before acting on it
        required.append("get_order_details")
    for verb, tool in WRITE_VERBS:
        if verb in lowered and tool in names:
            required.append(tool)
            break
    if "address" in lowered:
        # the two address tools are a pair; picking one and hiding the other is
        # the most common way a routing decision goes wrong here
        for name in ("modify_pending_order_address", "modify_user_address"):
            if name in names:
                required.append(name)
    if ("default" in lowered or "profile" in lowered or "home" in lowered) and (
        "address" in lowered
    ):
        if "modify_user_address" in names:
            required.append("modify_user_address")
    if any(word in lowered for word in ("total", "how much", "difference", "sum")):
        if "calculate" in names:
            required.append("calculate")
    return list(dict.fromkeys(required))


def estimate_tool_tokens(specs: Sequence[ToolSpec], encoding_name: str = "cl100k_base") -> dict[str, Any]:
    """Count the tokens of the tool catalogue as it is sent to the model."""
    import json

    payload = json.dumps(
        [
            {
                "type": "function",
                "function": {
                    "name": spec.name,
                    "description": spec.description,
                    "parameters": spec.parameters,
                },
            }
            for spec in specs
        ],
        ensure_ascii=False,
    )
    try:
        import tiktoken

        encoding = tiktoken.get_encoding(encoding_name)
        return {"tokens": len(encoding.encode(payload)), "tokenizer": encoding_name}
    except Exception as exc:  # pragma: no cover - tokenizer is a soft dependency
        return {
            "tokens": len(payload) // 4,
            "tokenizer": f"chars/4 fallback ({type(exc).__name__})",
        }
