"""A local OpenAI-compatible endpoint used to prove the live chain.

It is not a model: it replays a script. Its purpose is to show that a *ready*
live config really travels config -> LiteLLM client -> HTTP -> agent -> tools ->
official grader -> record, with no paid call and no network.

The stub answers two kinds of request by looking at the system prompt: the agent
(policy text) and the user simulator (its own instructions). The agent script is
a list of tool calls followed by a final line; the user script is a list of
lines followed by the stop token.
"""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any


class _Handler(BaseHTTPRequestHandler):
    server_version = "StubLLM/1.0"

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        pass

    def do_POST(self) -> None:  # noqa: N802
        length = int(self.headers.get("Content-Length", "0"))
        body = json.loads(self.rfile.read(length) or b"{}")
        stub = self.server.stub  # type: ignore[attr-defined]
        if stub.fail_remaining > 0:
            stub.fail_remaining -= 1
            stub.requests.append({"failed": True, "model": body.get("model")})
            data = json.dumps(
                {"error": {"message": "rate limit exceeded", "type": "rate_limit_error"}}
            ).encode("utf-8")
            self.send_response(429)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)
            return
        payload = stub.respond(body)
        data = json.dumps(payload).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


class StubLLM:
    """Deterministic agent and user behaviour behind one HTTP endpoint."""

    def __init__(
        self,
        tool_calls: list[dict[str, Any]],
        final_message: str = "All done.",
        user_lines: list[str] | None = None,
        prompt_tokens: int = 100,
        completion_tokens: int = 20,
        fail_first: int = 0,
    ) -> None:
        self.tool_calls = list(tool_calls)
        self.final_message = final_message
        self.user_lines = list(user_lines or ["Yes, please go ahead.", "Thanks."])
        self.prompt_tokens = prompt_tokens
        self.completion_tokens = completion_tokens
        self.fail_remaining = fail_first
        self.agent_calls = 0
        self.user_calls = 0
        self.requests: list[dict[str, Any]] = []
        self._httpd: ThreadingHTTPServer | None = None
        self._thread: threading.Thread | None = None

    # -- lifecycle ------------------------------------------------------------

    def __enter__(self) -> "StubLLM":
        self._httpd = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self._httpd.stub = self  # type: ignore[attr-defined]
        self._thread = threading.Thread(target=self._httpd.serve_forever, daemon=True)
        self._thread.start()
        return self

    def __exit__(self, *exc: Any) -> None:
        if self._httpd is not None:
            self._httpd.shutdown()
            self._httpd.server_close()
        if self._thread is not None:
            self._thread.join(timeout=5)

    @property
    def base_url(self) -> str:
        assert self._httpd is not None, "start the stub with 'with'"
        host, port = self._httpd.server_address[:2]
        return f"http://{host}:{port}/v1"

    # -- behaviour ------------------------------------------------------------

    def respond(self, body: dict[str, Any]) -> dict[str, Any]:
        self.requests.append(body)
        messages = body.get("messages") or []
        system = "\n".join(
            str(message.get("content") or "")
            for message in messages
            if message.get("role") == "system"
        )
        is_agent = "customer service agent" in system.lower()
        if is_agent:
            return self._agent_response()
        return self._user_response()

    def _agent_response(self) -> dict[str, Any]:
        index = self.agent_calls
        self.agent_calls += 1
        if index < len(self.tool_calls):
            call = self.tool_calls[index]
            message = {
                "role": "assistant",
                "content": None,
                "tool_calls": [
                    {
                        "id": f"stub-call-{index}",
                        "type": "function",
                        "function": {
                            "name": call["name"],
                            "arguments": json.dumps(call.get("arguments") or {}),
                        },
                    }
                ],
            }
        else:
            message = {"role": "assistant", "content": self.final_message}
        return self._envelope(message)

    def _user_response(self) -> dict[str, Any]:
        index = self.user_calls
        self.user_calls += 1
        content = (
            self.user_lines[index] if index < len(self.user_lines) else "###STOP###"
        )
        return self._envelope({"role": "assistant", "content": content})

    def _envelope(self, message: dict[str, Any]) -> dict[str, Any]:
        return {
            "id": "stub-completion",
            "object": "chat.completion",
            "created": 0,
            "model": "stub",
            "choices": [{"index": 0, "message": message, "finish_reason": "stop"}],
            "usage": {
                "prompt_tokens": self.prompt_tokens,
                "completion_tokens": self.completion_tokens,
                "total_tokens": self.prompt_tokens + self.completion_tokens,
            },
        }
