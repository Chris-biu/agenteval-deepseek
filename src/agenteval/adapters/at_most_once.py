"""At-most-once tool execution, at the platform boundary.

Upstream executes every tool call the agent emits; it keeps no cache keyed by
call id (see `evidence/m1.2-adapter-smoke.md`). A model that re-emits an id would
therefore write twice. A production harness cannot leave exactly-once semantics
to the model, so the boundary keeps a receipt per call id:

* the first call executes and its response is cached;
* any later call with the same id returns the cached response and does **not**
  execute again.

The cache sits outermost, so every arm gets the same guarantee: it is a platform
property, not one of the experimental switches.
"""

from __future__ import annotations

import copy
from typing import Any


class AtMostOnceEnvironment:
    def __init__(self, inner: Any) -> None:
        self._inner = inner
        self._receipts: dict[str, Any] = {}
        self.duplicates = 0

    def get_response(self, tool_call: Any) -> Any:
        call_id = getattr(tool_call, "id", None)
        if call_id is not None and call_id in self._receipts:
            self.duplicates += 1
            receipt = copy.deepcopy(self._receipts[call_id])
            # the orchestrator orders the trajectory by timestamp, so a replayed
            # receipt must carry the time it was actually returned
            if hasattr(receipt, "timestamp"):
                try:
                    from tau2.utils.utils import get_now

                    receipt.timestamp = get_now()
                except Exception:  # pragma: no cover - timestamp is cosmetic here
                    pass
            return receipt
        response = self._inner.get_response(tool_call)
        if call_id is not None:
            self._receipts[call_id] = copy.deepcopy(response)
        return response

    @property
    def receipts(self) -> int:
        return len(self._receipts)

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)
