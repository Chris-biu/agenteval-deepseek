"""A real model behind the same single-step interface.

Not exercised in this environment: no model id, credential or budget has been
registered, so every live acceptance item stays "online not verified" until the
project owner supplies them. The code path is written now so that the only
missing piece is configuration, not plumbing.

Failure handling is explicit: an authentication, rate-limit or timeout error is
raised as :class:`ModelError` with the provider's message, so a batch run can
record it as an infrastructure fault instead of a business failure.
"""

from __future__ import annotations

import json
import time
from typing import Any, Sequence

from ..errors import AgentEvalError
from ..messages import AssistantTurn, Message, ToolCall, ToolSpec


class ModelError(AgentEvalError):
    code = "model_error"


TRANSIENT_STATUS = (408, 409, 425, 429, 500, 502, 503, 504)
TRANSIENT_WORDS = (
    "timeout",
    "timed out",
    "rate limit",
    "rate_limit",
    "connection",
    "temporarily",
    "overloaded",
)


def _is_transient(exc: BaseException) -> bool:
    """Retry what is worth retrying; never retry a bad key or a bad request."""
    status = getattr(exc, "status_code", None)
    if status is None:
        response = getattr(exc, "response", None)
        status = getattr(response, "status_code", None)
    if isinstance(status, int):
        return status in TRANSIENT_STATUS
    text = str(exc).lower()
    return any(word in text for word in TRANSIENT_WORDS)


class LiteLLMModel:
    """Calls one chat-completions endpoint through litellm."""

    name = "litellm"

    def __init__(
        self,
        model: str,
        api_key: str | None = None,
        base_url: str | None = None,
        temperature: float = 0.0,
        max_tokens: int | None = None,
        timeout_s: float = 120.0,
        seed: int | None = None,
        max_retries: int = 0,
        backoff_s: float = 0.0,
    ) -> None:
        self.model = model
        self.api_key = api_key
        self.base_url = base_url
        self.temperature = temperature
        self.max_tokens = max_tokens
        self.timeout_s = timeout_s
        self.seed = seed
        self.max_retries = max(0, int(max_retries))
        self.backoff_s = max(0.0, float(backoff_s))
        self.retries_used = 0
        self.usage = {"prompt_tokens": 0, "completion_tokens": 0, "calls": 0}

    # -- request building -----------------------------------------------------

    def _messages(
        self, history: Sequence[Message], public_policy: str
    ) -> list[dict[str, Any]]:
        messages: list[dict[str, Any]] = [
            {
                "role": "system",
                "content": (
                    "You are a customer service agent. Follow this policy exactly.\n\n"
                    + public_policy
                ),
            }
        ]
        for message in history:
            if message.role == "tool":
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": message.tool_call_id,
                        "content": message.content or "",
                    }
                )
            elif message.role == "assistant" and message.tool_calls:
                messages.append(
                    {
                        "role": "assistant",
                        "content": message.content or "",
                        "tool_calls": [
                            {
                                "id": call.id,
                                "type": "function",
                                "function": {
                                    "name": call.name,
                                    "arguments": json.dumps(call.arguments),
                                },
                            }
                            for call in message.tool_calls
                        ],
                    }
                )
            else:
                messages.append({"role": message.role, "content": message.content or ""})
        return messages

    @staticmethod
    def _tools(tools: Sequence[ToolSpec]) -> list[dict[str, Any]]:
        return [
            {
                "type": "function",
                "function": {
                    "name": spec.name,
                    "description": spec.description,
                    "parameters": spec.parameters,
                },
            }
            for spec in tools
        ]

    # -- the single step ------------------------------------------------------

    def step(
        self,
        visible_history: Sequence[Message],
        public_policy: str,
        tools: Sequence[ToolSpec],
    ) -> AssistantTurn:
        import litellm

        kwargs: dict[str, Any] = {
            "model": self.model,
            "messages": self._messages(visible_history, public_policy),
            "temperature": self.temperature,
            "timeout": self.timeout_s,
            # one retry policy, here, with our backoff; litellm must not add its own
            "num_retries": 0,
        }
        if tools:
            kwargs["tools"] = self._tools(tools)
            kwargs["tool_choice"] = "auto"
        if self.api_key:
            kwargs["api_key"] = self.api_key
        if self.base_url:
            kwargs["base_url"] = self.base_url
        if self.max_tokens:
            kwargs["max_tokens"] = self.max_tokens
        if self.seed is not None:
            kwargs["seed"] = self.seed

        response = None
        last_error: Exception | None = None
        for attempt in range(self.max_retries + 1):
            try:
                response = litellm.completion(**kwargs)
                break
            except Exception as exc:  # provider errors must not look like tool errors
                last_error = exc
                if attempt >= self.max_retries or not _is_transient(exc):
                    raise ModelError(f"{type(exc).__name__}: {exc}") from exc
                self.retries_used += 1
                if self.backoff_s:
                    time.sleep(self.backoff_s * (2**attempt))
        assert response is not None, last_error

        choice = response.choices[0].message
        usage = getattr(response, "usage", None)
        self.usage["calls"] += 1
        if usage is not None:
            self.usage["prompt_tokens"] += int(getattr(usage, "prompt_tokens", 0) or 0)
            self.usage["completion_tokens"] += int(
                getattr(usage, "completion_tokens", 0) or 0
            )

        calls: list[ToolCall] = []
        for index, raw in enumerate(getattr(choice, "tool_calls", None) or []):
            arguments = raw.function.arguments
            if isinstance(arguments, str):
                try:
                    arguments = json.loads(arguments) if arguments.strip() else {}
                except json.JSONDecodeError:
                    arguments = {"__raw__": arguments}
            calls.append(
                ToolCall(
                    id=raw.id or f"call_{self.usage['calls']}_{index}",
                    name=raw.function.name,
                    arguments=arguments or {},
                )
            )
        return AssistantTurn(content=choice.content, tool_calls=tuple(calls))
