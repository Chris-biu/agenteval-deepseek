"""JSONL trace writer.

One file per episode. The first line is a header (run id, arm, task, config
digest, code hash), then one line per visible event, then one result line. The
header is what lets a reader tie a trace to a revision without trusting the
directory name.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from ..messages import Message


class TraceWriter:
    def __init__(self, path: str | Path, meta: dict[str, Any]) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._handle = self.path.open("w", encoding="utf-8", newline="\n")
        self._write({"kind": "header", **meta})

    def _write(self, record: dict[str, Any]) -> None:
        self._handle.write(json.dumps(record, ensure_ascii=False, sort_keys=True))
        self._handle.write("\n")
        self._handle.flush()

    def event(self, message: Message) -> None:
        record: dict[str, Any] = {
            "kind": "event",
            "event": message.event,
            "role": message.role,
        }
        if message.content is not None:
            record["content"] = message.content
        if message.tool_calls:
            record["tool_calls"] = [call.to_dict() for call in message.tool_calls]
        if message.tool_call_id:
            record["tool_call_id"] = message.tool_call_id
        if message.name:
            record["name"] = message.name
        if message.meta:
            record["meta"] = message.meta
        self._write(record)

    def result(self, payload: dict[str, Any]) -> None:
        self._write({"kind": "result", **payload})

    def close(self) -> None:
        if not self._handle.closed:
            self._handle.close()

    def __enter__(self) -> "TraceWriter":
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()
