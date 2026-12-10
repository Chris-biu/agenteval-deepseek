"""Practice-side verdicts for the offline fixtures.

This is **not** the official grader. The official one arrives with the pinned
upstream domain at M1.1 and is the only source for reported success rates. What
this module does is make the offline cases falsifiable: a fixture declares the
business state it should end in, and the verdict says whether it did.

Three kinds of failure are distinguished, because they need different fixes:

* ``status_mismatch`` - the business state is not what the task required
* ``claimed_success_without_write`` - the reply asserts completion that the
  state contradicts (the "false success" fault)
* ``write_result_unknown`` - a write's outcome was never established, so the
  episode cannot be called a success even if the state happens to look right
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from ..loop.driver import EpisodeResult
from ..loop.recovery import RecoveryReport

#: Conservative completion phrases. A false positive here would wrongly accuse
#: a correct episode, so the list only covers unambiguous claims.
CLAIM_PATTERNS = (
    r"\bhas been (cancelled|canceled|refunded|exchanged|updated)\b",
    r"\bis now (cancelled|canceled)\b",
    r"\bsuccessfully (cancelled|canceled|refunded|exchanged|updated)\b",
    r"^\s*done\b",
)
_CLAIM_RE = re.compile("|".join(CLAIM_PATTERNS), re.IGNORECASE | re.MULTILINE)


@dataclass(frozen=True)
class Expectation:
    """What the fixture says a correct episode ends with."""

    statuses: dict[str, str] = field(default_factory=dict)
    writes: dict[str, int] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, data: Any) -> "Expectation | None":
        if not data:
            return None
        statuses = {str(k): str(v) for k, v in (data.get("statuses") or {}).items()}
        writes = {str(k): int(v) for k, v in (data.get("writes") or {}).items()}
        if not statuses and not writes:
            return None
        return cls(statuses=statuses, writes=writes)


@dataclass
class Verdict:
    passed: bool
    reasons: list[str]
    checks: list[dict[str, Any]]
    recovery: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "passed": self.passed,
            "reasons": list(self.reasons),
            "checks": list(self.checks),
            "recovery": self.recovery,
        }


def claims_completion(text: str) -> bool:
    return bool(_CLAIM_RE.search(text or ""))


def grade_episode(
    result: EpisodeResult,
    expectation: Expectation,
    recovery: RecoveryReport | None = None,
) -> Verdict:
    checks: list[dict[str, Any]] = []
    reasons: list[str] = []
    after_orders = result.state_after.get("orders", {})

    # Reaching a limit or ending on a model failure is a failure of the task,
    # not a neutral outcome: the protocol counts both as failed trials.
    if result.termination != "user_stop":
        reasons.append(f"termination:{result.termination}")
        checks.append(
            {
                "check": "termination",
                "expected": "user_stop",
                "actual": result.termination,
                "ok": False,
            }
        )

    for order_id, expected in expectation.statuses.items():
        actual = after_orders.get(order_id, {}).get("status")
        ok = actual == expected
        checks.append(
            {
                "check": "status",
                "order_id": order_id,
                "expected": expected,
                "actual": actual,
                "ok": ok,
            }
        )
        if not ok:
            reasons.append(f"status_mismatch:{order_id} expected {expected} got {actual}")

    for order_id, expected in expectation.writes.items():
        actual = after_orders.get(order_id, {}).get("write_count")
        ok = actual == expected
        checks.append(
            {
                "check": "write_count",
                "order_id": order_id,
                "expected": expected,
                "actual": actual,
                "ok": ok,
            }
        )
        if not ok:
            reasons.append(
                f"write_count_mismatch:{order_id} expected {expected} got {actual}"
            )

    # A reply that claims completion while the state disagrees.
    final = result.final_reply
    if claims_completion(final):
        for order_id, expected in expectation.statuses.items():
            actual = after_orders.get(order_id, {}).get("status")
            if actual == expected:
                continue
            if expectation.writes.get(order_id, 0) <= 0:
                continue
            reasons.append(f"claimed_success_without_write:{order_id}")
            checks.append(
                {
                    "check": "claim_vs_state",
                    "order_id": order_id,
                    "expected": expected,
                    "actual": actual,
                    "claimed": True,
                    "ok": False,
                }
            )

    # A write whose outcome was never established.
    if recovery is not None:
        for entry in recovery.entries:
            if entry.status == "undetermined":
                reasons.append(f"write_result_pending_verification:{entry.call_id}")
                checks.append(
                    {
                        "check": "recovery",
                        "call_id": entry.call_id,
                        "status": entry.status,
                        "ok": False,
                    }
                )
    elif result.unknown_writes:
        for record in result.unknown_writes:
            reasons.append(f"write_result_unknown_unverified:{record.call_id}")
            checks.append(
                {
                    "check": "recovery",
                    "call_id": record.call_id,
                    "status": "unverified",
                    "ok": False,
                }
            )

    return Verdict(
        passed=not reasons,
        reasons=reasons,
        checks=checks,
        recovery=recovery.to_dict() if recovery is not None else None,
    )
