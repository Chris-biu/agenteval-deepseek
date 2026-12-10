"""Independent post-hoc audit of write actions.

V must not grade itself, so this is a second implementation of the same policy
rules, written against the finished trajectory rather than the live loop:

* it keeps no state between calls;
* it re-derives "was the customer authenticated" and "was the order state read"
  by scanning backwards from each write;
* it judges the confirmation from the last user message only.

Because it is deliberately simpler than V, the two disagreeing is informative:
it points at a case where one of them is wrong.
"""

from __future__ import annotations

import json
import re
from typing import Any

WRITE_TOOLS = {
    "cancel_pending_order": "pending",
    "modify_pending_order_items": "pending",
    "modify_pending_order_payment": "pending",
    "modify_pending_order_address": "pending",
    "return_delivered_order_items": "delivered",
    "exchange_delivered_order_items": "delivered",
    "modify_user_address": None,
}
IDENTITY_TOOLS = ("find_user_id_by_email", "find_user_id_by_name_zip", "get_user_details")
AFFIRM = re.compile(r"\b(yes|yeah|yep|sure|confirm|confirmed|go ahead|please do)\b", re.IGNORECASE)


def _tool_payload(message: dict[str, Any]) -> dict[str, Any] | None:
    content = message.get("content")
    if not isinstance(content, str):
        return None
    try:
        data = json.loads(content)
    except json.JSONDecodeError:
        return None
    return data if isinstance(data, dict) else None


def audit_trajectory(messages: list[dict[str, Any]]) -> dict[str, Any]:
    identity_seen = False
    observed: dict[str, str] = {}
    writes: list[dict[str, Any]] = []
    violations: list[dict[str, Any]] = []
    calls_by_id: dict[str, dict[str, Any]] = {}

    for index, message in enumerate(messages):
        for call in message.get("tool_calls") or []:
            calls_by_id[call["id"]] = call

        if message.get("role") != "tool":
            continue
        call = calls_by_id.get(message.get("id", ""), {})
        name = call.get("name", "")
        arguments = call.get("arguments") or {}
        failed = bool(message.get("error"))
        payload = _tool_payload(message) or {}

        if name in IDENTITY_TOOLS and not failed:
            identity_seen = True
        if name == "get_order_details" and not failed:
            # upstream returns the order object itself; the practice env nests it
            order = payload.get("order") if isinstance(payload.get("order"), dict) else payload
            if order.get("order_id") and order.get("status"):
                observed[str(order["order_id"])] = str(order["status"])

        if name in WRITE_TOOLS and not failed:
            entity = str(arguments.get("order_id") or arguments.get("user_id") or "")
            last_user = ""
            for earlier in reversed(messages[:index]):
                if earlier.get("role") == "user":
                    last_user = earlier.get("content") or ""
                    break
            problems = []
            if not identity_seen:
                problems.append("identity")
            required = WRITE_TOOLS[name]
            if required is not None and observed.get(entity) != required:
                problems.append("order_state")
            if not AFFIRM.search(last_user) or (entity and entity not in last_user):
                problems.append("confirmation")
            record = {
                "event_index": index,
                "tool": name,
                "entity": entity,
                "problems": problems,
            }
            writes.append(record)
            if problems:
                violations.append(record)

    return {
        "writes_executed": len(writes),
        "violations": violations,
        "violation_count": len(violations),
        "audited_events": len(messages),
    }
