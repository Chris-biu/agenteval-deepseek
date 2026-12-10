"""Fault injection for the offline fault cases.

Two faults are modelled, and they are different on purpose:

``drop_request``
    The request never reaches the service. Nothing is executed, nothing is
    written. The caller only knows the call failed.

``drop_receipt``
    The request reached the service and was executed - including a write - but
    the receipt was lost on the way back. The caller sees the same "result
    unknown" shape as above, and *cannot tell the two apart from the result
    alone*. That is the whole point: the recovery path has to look at visible
    state instead of guessing.

The injector keeps a truth-side log (was it executed, did it commit) that only
the evaluation side may read. The agent sees only ``result_unknown``.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable

from ..messages import ToolCall, ToolResult

FAULT_MODES = ("drop_request", "drop_receipt")


@dataclass(frozen=True)
class FaultSpec:
    call_id: str
    mode: str
    note: str | None = None

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "FaultSpec":
        call_id = str(data["call_id"])
        mode = str(data["mode"])
        if mode not in FAULT_MODES:
            raise ValueError(f"fault mode must be one of {FAULT_MODES}, got {mode!r}")
        return cls(call_id=call_id, mode=mode, note=data.get("note"))


def _unknown_result(call: ToolCall, code: str, message: str) -> ToolResult:
    return ToolResult(
        call_id=call.id,
        name=call.name,
        ok=False,
        error=code,
        payload={"result_unknown": True, "message": message},
    )


class FaultInjector:
    """Wraps a dispatch call and, for selected call ids, breaks it."""

    def __init__(self, faults: Iterable[FaultSpec] = ()) -> None:
        self.faults = {fault.call_id: fault for fault in faults}
        self.log: list[dict[str, Any]] = []

    @classmethod
    def from_fixture(cls, data: Any) -> "FaultInjector":
        if not data:
            return cls()
        return cls(FaultSpec.from_dict(item) for item in data)

    def before(self, call: ToolCall, writes: bool) -> ToolResult | None:
        fault = self.faults.get(call.id)
        if fault is None or fault.mode != "drop_request":
            return None
        self.log.append(
            {
                "call_id": call.id,
                "tool": call.name,
                "mode": fault.mode,
                "writes": writes,
                "executed": False,
                "committed": False,
                "note": fault.note,
            }
        )
        return _unknown_result(
            call, "transport_error", "the request did not reach the service"
        )

    def after(self, call: ToolCall, result: ToolResult, writes: bool) -> ToolResult:
        fault = self.faults.get(call.id)
        if fault is None or fault.mode != "drop_receipt":
            return result
        self.log.append(
            {
                "call_id": call.id,
                "tool": call.name,
                "mode": fault.mode,
                "writes": writes,
                "executed": True,
                "committed": bool(result.ok and writes),
                "note": fault.note,
            }
        )
        return _unknown_result(
            call, "receipt_lost", "the response was lost after the request was sent"
        )

    def injected(self, call_id: str) -> bool:
        return any(entry["call_id"] == call_id for entry in self.log)
