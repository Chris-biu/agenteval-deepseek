"""Human-readable rendering of a transcript, used by demo and replay."""

from __future__ import annotations

import json
from typing import Sequence

from ..messages import Message


def _short(text: str, limit: int = 160) -> str:
    flat = " ".join(text.split())
    return flat if len(flat) <= limit else flat[: limit - 1] + "…"


def render_transcript(messages: Sequence[Message], *, width: int = 9) -> str:
    lines: list[str] = []
    for message in messages:
        tag = f"[{message.event:>2}] {message.role:<{width}}"
        if message.role == "tool":
            body = _short(message.content or "")
            lines.append(f"{tag} <- {message.name or '?'} {body}  ({message.tool_call_id})")
            continue
        if message.content:
            lines.append(f"{tag} {_short(message.content)}")
        else:
            lines.append(f"{tag}")
        for call in message.tool_calls:
            args = json.dumps(call.arguments, ensure_ascii=False, sort_keys=True)
            lines.append(f"{'':>{width + 5}}-> {call.name}{args}  ({call.id})")
    return "\n".join(lines)


def render_state_diff(before: dict, after: dict) -> str:
    lines: list[str] = []
    before_orders = before.get("orders", {})
    after_orders = after.get("orders", {})
    for order_id in sorted(set(before_orders) | set(after_orders)):
        old = before_orders.get(order_id, {})
        new = after_orders.get(order_id, {})
        if old.get("status") != new.get("status") or old.get("write_count") != new.get("write_count"):
            lines.append(
                f"  {order_id}: {old.get('status')}/writes={old.get('write_count')} "
                f"-> {new.get('status')}/writes={new.get('write_count')}"
            )
        else:
            lines.append(
                f"  {order_id}: {new.get('status')}/writes={new.get('write_count')} (unchanged)"
            )
    lines.append(
        "  writes: attempts={a} successful={s}".format(
            a=after.get("write_attempts"), s=after.get("successful_writes")
        )
    )
    return "\n".join(lines)
