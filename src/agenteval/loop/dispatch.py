"""One place where a tool request becomes at most one execution.

The cache is keyed by call id. That single decision gives three properties the
milestones depend on:

* a re-delivered receipt (same call id) returns the cached result and does not
  write again;
* a retried request that reuses the id cannot double-execute;
* an injected fault cannot be "fixed" by the model simply asking again with the
  same id - it has to decide, from visible state, what to do next.

Validation happens here, before any handler runs, so a malformed write never
reaches the environment.
"""

from __future__ import annotations

from dataclasses import replace
from typing import Any, Sequence

from ..env.practice import PracticeRetailEnv
from ..env.schema import validate_arguments
from ..messages import ToolCall, ToolResult, ToolSpec
from .faults import FaultInjector
from .recovery import UnknownWrite


class ToolDispatcher:
    def __init__(
        self,
        env: PracticeRetailEnv,
        tools: Sequence[ToolSpec],
        injector: FaultInjector | None = None,
    ) -> None:
        self.env = env
        self.tools = {spec.name: spec for spec in tools}
        self.injector = injector
        self.cache: dict[str, ToolResult] = {}
        self.log: list[dict[str, Any]] = []
        self.unknown: list[UnknownWrite] = []

    def dispatch(self, call: ToolCall, event: int = 0) -> ToolResult:
        if call.id in self.cache:
            cached = replace(self.cache[call.id], cached=True)
            self.log.append(
                {
                    "call_id": call.id,
                    "tool": call.name,
                    "outcome": "cached_replay",
                    "event": event,
                }
            )
            return cached

        spec = self.tools.get(call.name)
        if spec is None:
            result = ToolResult(
                call_id=call.id,
                name=call.name,
                ok=False,
                error="unknown_tool",
                payload={"message": f"no tool named {call.name!r}"},
            )
            return self._finish(call, result, event, "refused:unknown_tool", writes=False)

        problems = validate_arguments(spec.parameters, call.arguments)
        if problems:
            result = ToolResult(
                call_id=call.id,
                name=call.name,
                ok=False,
                error="invalid_arguments",
                payload={"message": "arguments rejected", "problems": problems},
            )
            return self._finish(
                call, result, event, "refused:invalid_arguments", writes=spec.writes
            )

        injected = (
            self.injector.before(call, spec.writes) if self.injector is not None else None
        )
        if injected is not None:
            return self._finish(
                call, injected, event, f"injected:{injected.error}", writes=spec.writes
            )

        result = self.env.call(call)
        if self.injector is not None:
            result = self.injector.after(call, result, spec.writes)
            if result.error in {"receipt_lost"}:
                return self._finish(
                    call, result, event, f"injected:{result.error}", writes=spec.writes
                )

        outcome = "executed" if result.ok else f"refused:{result.error}"
        return self._finish(call, result, event, outcome, writes=spec.writes)

    def _finish(
        self,
        call: ToolCall,
        result: ToolResult,
        event: int,
        outcome: str,
        writes: bool,
    ) -> ToolResult:
        self.cache[call.id] = result
        self.log.append(
            {
                "call_id": call.id,
                "tool": call.name,
                "outcome": outcome,
                "event": event,
            }
        )
        # Only a write with an unknown outcome needs reconciling. A failed read
        # is just a failed read.
        if writes and result.payload.get("result_unknown"):
            self.unknown.append(
                UnknownWrite(
                    call_id=call.id,
                    tool=call.name,
                    arguments=dict(call.arguments),
                    event=event,
                )
            )
        return result
