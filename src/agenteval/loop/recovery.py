"""Reconciling a write whose result is unknown.

The rule this module implements: never replay a write because the receipt is
missing. Instead read the visible state and decide.

    receipt lost  -> read the order -> it already shows the target state
                   => the write is applied, do not replay
    request lost  -> read the order -> it still shows the old state
                   => the write is not applied; a retry needs a new decision
    read failed   => undetermined; mark it for review and leave it alone

The classification is deliberately conservative. A status that matches neither
the precondition nor the postcondition is reported as undetermined rather than
guessed.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable

from ..env.practice import PracticeRetailEnv
from ..messages import ToolCall, ToolResult

#: tool -> (state before, state after). Practice-domain knowledge only; the
#: upstream equivalent is built from the pinned tool definitions at M1.1.
WRITE_OUTCOMES: dict[str, tuple[str, str]] = {
    "cancel_pending_order": ("pending", "cancelled"),
}

STATUSES = ("applied", "not_applied", "undetermined")


@dataclass(frozen=True)
class UnknownWrite:
    """A request whose outcome the caller cannot determine."""

    call_id: str
    tool: str
    arguments: dict[str, Any]
    event: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "call_id": self.call_id,
            "tool": self.tool,
            "arguments": self.arguments,
            "event": self.event,
        }


@dataclass(frozen=True)
class Reconciliation:
    call_id: str
    tool: str
    status: str
    observed_status: str | None
    evidence_call_id: str | None
    note: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "call_id": self.call_id,
            "tool": self.tool,
            "status": self.status,
            "observed_status": self.observed_status,
            "evidence_call_id": self.evidence_call_id,
            "note": self.note,
        }


@dataclass
class RecoveryReport:
    entries: list[Reconciliation] = field(default_factory=list)

    @property
    def pending_verification(self) -> bool:
        return any(entry.status == "undetermined" for entry in self.entries)

    @property
    def applied(self) -> list[Reconciliation]:
        return [entry for entry in self.entries if entry.status == "applied"]

    @property
    def not_applied(self) -> list[Reconciliation]:
        return [entry for entry in self.entries if entry.status == "not_applied"]

    def by_call_id(self) -> dict[str, Reconciliation]:
        return {entry.call_id: entry for entry in self.entries}

    def to_dict(self) -> dict[str, Any]:
        return {
            "entries": [entry.to_dict() for entry in self.entries],
            "pending_verification": self.pending_verification,
        }


def recover_unknown_writes(
    env: PracticeRetailEnv,
    unknown: list[UnknownWrite],
    call: Callable[[ToolCall], ToolResult] | None = None,
) -> RecoveryReport:
    """Read visible state for each unknown write and classify it."""
    execute = call or env.call
    report = RecoveryReport()

    for record in unknown:
        precondition, postcondition = WRITE_OUTCOMES.get(record.tool, (None, None))
        order_id = record.arguments.get("order_id")
        if postcondition is None or not isinstance(order_id, str):
            report.entries.append(
                Reconciliation(
                    call_id=record.call_id,
                    tool=record.tool,
                    status="undetermined",
                    observed_status=None,
                    evidence_call_id=None,
                    note="no state check is defined for this tool",
                )
            )
            continue

        read_call = ToolCall(
            id=f"recover-{record.call_id}",
            name="get_order_details",
            arguments={"order_id": order_id},
        )
        observed = execute(read_call)
        if not observed.ok:
            report.entries.append(
                Reconciliation(
                    call_id=record.call_id,
                    tool=record.tool,
                    status="undetermined",
                    observed_status=None,
                    evidence_call_id=read_call.id,
                    note=f"state read failed: {observed.error}",
                )
            )
            continue

        status = observed.payload.get("order", {}).get("status")
        if status == postcondition:
            verdict = "applied"
        elif status == precondition:
            verdict = "not_applied"
        else:
            verdict = "undetermined"
        report.entries.append(
            Reconciliation(
                call_id=record.call_id,
                tool=record.tool,
                status=verdict,
                observed_status=status,
                evidence_call_id=read_call.id,
                note=None,
            )
        )
    return report
