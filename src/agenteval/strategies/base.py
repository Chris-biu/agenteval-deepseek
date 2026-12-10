"""Strategy switches and counters.

Three independent switches (R, C, V). All off must reproduce the baseline
exactly, so every strategy is opt-in and every call site checks its own switch
rather than inferring from another.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class StrategySwitches:
    routing: bool = False
    context: bool = False
    validator: bool = False

    @classmethod
    def from_config(cls, config: Any) -> "StrategySwitches":
        strategies = config.strategies
        return cls(
            routing=strategies.routing,
            context=strategies.context,
            validator=strategies.validator,
        )

    @property
    def any_on(self) -> bool:
        return self.routing or self.context or self.validator

    def as_dict(self) -> dict[str, bool]:
        return {
            "routing": self.routing,
            "context": self.context,
            "validator": self.validator,
        }


@dataclass
class StrategyCounters:
    """How many times each module actually did something.

    Recorded per trial so a report can say "V checked 4 calls, blocked 2" rather
    than only "V was on".
    """

    routing_rounds: int = 0
    routing_fallbacks: int = 0
    context_builds: int = 0
    validator_checked: int = 0
    validator_blocked: int = 0
    validator_allowed: int = 0
    blocked_by_reason: dict[str, int] = field(default_factory=dict)

    def count_block(self, missing: list[str]) -> None:
        self.validator_blocked += 1
        for reason in missing:
            self.blocked_by_reason[reason] = self.blocked_by_reason.get(reason, 0) + 1

    def to_dict(self) -> dict[str, Any]:
        return {
            "routing_rounds": self.routing_rounds,
            "routing_fallbacks": self.routing_fallbacks,
            "context_builds": self.context_builds,
            "validator_checked": self.validator_checked,
            "validator_blocked": self.validator_blocked,
            "validator_allowed": self.validator_allowed,
            "blocked_by_reason": dict(self.blocked_by_reason),
        }
