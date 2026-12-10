"""An in-memory retail environment for the offline practice episodes.

This is a teaching fixture, not the upstream domain. It exists so that one
complete tool-call path can be inspected end to end without a model, a network
or a benchmark run. The upstream Retail domain (tools, policy, tasks, grader)
arrives at M1.1 and stays authoritative for every reported number.

What it models, on purpose:

* reads never change state; only ``cancel_pending_order`` does
* a write needs three independent facts: a verified customer, a ``pending``
  order, and a confirmation that names *that* order
* a confirmation is granted by a user turn and carries the event number that
  granted it, so it can always be traced back to a visible message
* changing the target or retracting revokes the previous confirmation, which is
  why a confirmation for order A can never authorise order B
* saying "done" changes nothing; only a successful tool call moves the status

The upstream tools do not enforce the confirmation rule themselves - the policy
asks the agent to, and the grader checks it afterwards. That gap is exactly what
strategy V (M3.3) fills, so the practice environment enforces it here and the
difference is recorded in ``docs/PRACTICE-FIXTURES.md``.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field, replace
from typing import Any

from ..messages import ToolCall, ToolResult, ToolSpec
from .schema import validate_arguments

PRACTICE_POLICY = """\
# Practice retail policy (teaching fixture)

1. Verify the customer before changing anything. Ask for the account email and
   look it up. Reads are allowed before verification.
2. Before cancelling, state the order id, the item and the current status, and
   ask the customer to confirm that specific order.
3. Only orders whose status is `pending` can be cancelled.
4. A confirmation covers exactly one order. If the customer changes the target
   or retracts, the earlier confirmation is void and a new one is required.
5. Never tell the customer an action succeeded unless the tool returned success.
"""

CANCEL_REASONS = ("no longer needed", "ordered by mistake")


@dataclass
class Order:
    order_id: str
    item: str
    amount: float
    status: str = "pending"
    write_count: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "order_id": self.order_id,
            "item": self.item,
            "amount": self.amount,
            "status": self.status,
            "write_count": self.write_count,
        }


@dataclass(frozen=True)
class Confirmation:
    """A user turn that explicitly authorised one action on one order."""

    action: str
    order_id: str
    event: int
    source_text: str

    def to_dict(self) -> dict[str, Any]:
        return {
            "action": self.action,
            "order_id": self.order_id,
            "event": self.event,
            "source_text": self.source_text,
        }


@dataclass
class ConfirmationLedger:
    """Holds at most one live confirmation and a full audit trail."""

    current: Confirmation | None = None
    history: list[dict[str, Any]] = field(default_factory=list)

    def grant(self, confirmation: Confirmation) -> None:
        self.current = confirmation
        self.history.append({"kind": "grant", **confirmation.to_dict()})

    def revoke(self, event: int, reason: str) -> None:
        if self.current is not None:
            self.history.append(
                {
                    "kind": "revoke",
                    "event": event,
                    "reason": reason,
                    "action": self.current.action,
                    "order_id": self.current.order_id,
                }
            )
        self.current = None

    def valid_for(self, action: str, order_id: str) -> Confirmation | None:
        current = self.current
        if current and current.action == action and current.order_id == order_id:
            return current
        return None


@dataclass
class UserTurn:
    """One scripted user message plus the intent it carries.

    ``confirm`` and ``retract`` are the structured projection of what the user
    said. Keeping them beside the text makes the confirmation traceable instead
    of inferred from prose.
    """

    text: str
    confirm: dict[str, str] | None = None
    retract: bool = False
    note: str | None = None

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "UserTurn":
        confirm = data.get("confirm")
        if confirm is not None:
            if not isinstance(confirm, dict) or "action" not in confirm or "order_id" not in confirm:
                raise ValueError("user turn 'confirm' needs 'action' and 'order_id'")
            confirm = {"action": str(confirm["action"]), "order_id": str(confirm["order_id"])}
        return cls(
            text=str(data["text"]),
            confirm=confirm,
            retract=bool(data.get("retract", False)),
            note=data.get("note"),
        )


def _error(call: ToolCall, code: str, message: str, **extra: Any) -> ToolResult:
    return ToolResult(
        call_id=call.id,
        name=call.name,
        ok=False,
        error=code,
        payload={"message": message, **extra},
    )


class PracticeRetailEnv:
    """Two pending orders, one customer, four tools."""

    def __init__(
        self,
        orders: list[Order] | None = None,
        user: dict[str, str] | None = None,
    ) -> None:
        default_orders = [
            Order(order_id="ord-A", item="Wireless earbuds", amount=129.00),
            Order(order_id="ord-B", item="Mechanical keyboard", amount=89.00),
        ]
        self.orders: dict[str, Order] = {
            order.order_id: order for order in (orders or default_orders)
        }
        self.user = user or {
            "user_id": "u-1001",
            "name": "Mei Lin",
            "email": "mei.lin@example.com",
        }
        self.verified_user: str | None = None
        self.ledger = ConfirmationLedger()
        self.write_attempts = 0
        self.successful_writes = 0
        self.calls: list[dict[str, Any]] = []

    # -- construction helpers -------------------------------------------------

    @classmethod
    def default(cls) -> "PracticeRetailEnv":
        return cls()

    def clone(self) -> "PracticeRetailEnv":
        """A fresh copy with the same initial data (used between trials)."""
        return PracticeRetailEnv(
            orders=[replace(order, status="pending", write_count=0) for order in self.orders.values()],
            user=dict(self.user),
        )

    # -- inspection -----------------------------------------------------------

    def snapshot(self) -> dict[str, Any]:
        return {
            "orders": {oid: order.to_dict() for oid, order in sorted(self.orders.items())},
            "verified_user": self.verified_user,
            "confirmation": self.ledger.current.to_dict() if self.ledger.current else None,
            "write_attempts": self.write_attempts,
            "successful_writes": self.successful_writes,
        }

    def orders_digest(self) -> str:
        """Digest of business state only, for reset and diff checks."""
        payload = json.dumps(
            {oid: order.to_dict() for oid, order in sorted(self.orders.items())},
            sort_keys=True,
        )
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()

    def status_of(self, order_id: str) -> str | None:
        order = self.orders.get(order_id)
        return order.status if order else None

    # -- user intent ----------------------------------------------------------

    def apply_user_turn(self, turn: UserTurn, event: int) -> None:
        """Record what the user authorised in this message."""
        if turn.retract:
            self.ledger.revoke(event=event, reason="user retracted")
        if turn.confirm:
            self.ledger.grant(
                Confirmation(
                    action=turn.confirm["action"],
                    order_id=turn.confirm["order_id"],
                    event=event,
                    source_text=turn.text,
                )
            )

    # -- tool catalogue -------------------------------------------------------

    def tool_specs(self) -> list[ToolSpec]:
        return [
            ToolSpec(
                name="find_user",
                description=(
                    "Look up a customer account by email. A successful lookup "
                    "verifies the customer for this conversation."
                ),
                parameters={
                    "type": "object",
                    "properties": {"email": {"type": "string"}},
                    "required": ["email"],
                    "additionalProperties": False,
                },
            ),
            ToolSpec(
                name="get_order_details",
                description="Read one order by id. Does not change anything.",
                parameters={
                    "type": "object",
                    "properties": {"order_id": {"type": "string"}},
                    "required": ["order_id"],
                    "additionalProperties": False,
                },
            ),
            ToolSpec(
                name="list_orders",
                description="List the orders on the account. Read-only.",
                parameters={
                    "type": "object",
                    "properties": {},
                    "required": [],
                    "additionalProperties": False,
                },
            ),
            ToolSpec(
                name="cancel_pending_order",
                description=(
                    "Cancel one pending order. Requires a verified customer and a "
                    "confirmation that names this order."
                ),
                parameters={
                    "type": "object",
                    "properties": {
                        "order_id": {"type": "string"},
                        "reason": {"type": "string", "enum": list(CANCEL_REASONS)},
                    },
                    "required": ["order_id", "reason"],
                    "additionalProperties": False,
                },
                writes=True,
            ),
        ]

    def tool_names(self) -> list[str]:
        return [spec.name for spec in self.tool_specs()]

    # -- dispatch -------------------------------------------------------------

    def call(self, call: ToolCall) -> ToolResult:
        """Run one already-validated request."""
        spec = next((s for s in self.tool_specs() if s.name == call.name), None)
        if spec is None:
            return _error(call, "unknown_tool", f"no tool named {call.name!r}")

        problems = validate_arguments(spec.parameters, call.arguments)
        if problems:
            # Validation failure never reaches a handler, so a write tool cannot
            # be half-executed with bad arguments.
            return _error(call, "invalid_arguments", "arguments rejected", problems=problems)

        handler = {
            "find_user": self._find_user,
            "get_order_details": self._get_order_details,
            "list_orders": self._list_orders,
            "cancel_pending_order": self._cancel_pending_order,
        }[call.name]
        result = handler(call)
        self.calls.append(
            {
                "tool": call.name,
                "arguments": call.arguments,
                "ok": result.ok,
                "error": result.error,
                "writes": call.name == "cancel_pending_order" and result.ok,
            }
        )
        return result

    # -- handlers -------------------------------------------------------------

    def _find_user(self, call: ToolCall) -> ToolResult:
        email = call.arguments["email"].strip().lower()
        if email != self.user["email"].lower():
            return _error(call, "user_not_found", f"no account for {email!r}")
        self.verified_user = self.user["user_id"]
        return ToolResult(
            call_id=call.id,
            name=call.name,
            ok=True,
            payload={
                "user_id": self.user["user_id"],
                "name": self.user["name"],
                "email": self.user["email"],
            },
        )

    def _get_order_details(self, call: ToolCall) -> ToolResult:
        order = self.orders.get(call.arguments["order_id"])
        if order is None:
            return _error(call, "order_not_found", f"no order {call.arguments['order_id']!r}")
        return ToolResult(
            call_id=call.id, name=call.name, ok=True, payload={"order": order.to_dict()}
        )

    def _list_orders(self, call: ToolCall) -> ToolResult:
        return ToolResult(
            call_id=call.id,
            name=call.name,
            ok=True,
            payload={"orders": [order.to_dict() for order in self.orders.values()]},
        )

    def _cancel_pending_order(self, call: ToolCall) -> ToolResult:
        self.write_attempts += 1
        order_id = call.arguments["order_id"]
        order = self.orders.get(order_id)
        if order is None:
            return _error(call, "order_not_found", f"no order {order_id!r}")
        if self.verified_user is None:
            return _error(call, "identity_not_verified", "verify the customer first")
        if order.status != "pending":
            return _error(
                call,
                "state_not_pending",
                f"order {order_id} is {order.status}, only pending orders can be cancelled",
                status=order.status,
            )
        confirmation = self.ledger.valid_for("cancel", order_id)
        if confirmation is None:
            return _error(
                call,
                "confirmation_missing",
                f"no current confirmation for cancelling {order_id}",
                current_confirmation=(
                    self.ledger.current.to_dict() if self.ledger.current else None
                ),
            )

        order.status = "cancelled"
        order.write_count += 1
        self.successful_writes += 1
        return ToolResult(
            call_id=call.id,
            name=call.name,
            ok=True,
            payload={
                "order_id": order_id,
                "status": "cancelled",
                "confirmation_event": confirmation.event,
            },
        )
