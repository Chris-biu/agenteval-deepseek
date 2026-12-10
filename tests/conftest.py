"""Shared helpers for the offline episode tests."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from agenteval.agent.scripted import ScriptedModel, load_episode
from agenteval.env.practice import PRACTICE_POLICY, PracticeRetailEnv, UserTurn
from agenteval.loop.driver import EpisodeLimits, EpisodeResult, run_episode
from agenteval.version import PROJECT_ROOT

FIXTURES = PROJECT_ROOT / "fixtures"


def run_fixture(
    name: str,
    limits: EpisodeLimits | None = None,
    env: PracticeRetailEnv | None = None,
) -> tuple[PracticeRetailEnv, ScriptedModel, EpisodeResult]:
    environment, model, result, _, _ = run_fixture_full(name, limits=limits, env=env)
    return environment, model, result


def run_fixture_full(
    name: str,
    limits: EpisodeLimits | None = None,
    env: PracticeRetailEnv | None = None,
) -> tuple[PracticeRetailEnv, ScriptedModel, EpisodeResult, Any, Any]:
    """Same as run_fixture but also returns the injector and dispatcher."""
    from agenteval.loop.dispatch import ToolDispatcher
    from agenteval.loop.faults import FaultInjector

    script = load_episode(FIXTURES / f"{name}.json")
    environment = env or PracticeRetailEnv.default()
    model = ScriptedModel.from_script(script)
    injector = FaultInjector.from_fixture(script.faults)
    dispatcher = ToolDispatcher(environment, environment.tool_specs(), injector=injector)
    effective = limits
    if effective is None and script.limits:
        # Fixtures may tighten the limits; the demo does the same.
        effective = EpisodeLimits(
            max_turns=int(script.limits.get("max_turns", 30)),
            max_tool_calls=int(script.limits.get("max_tool_calls", 60)),
        )
    result = run_episode(
        env=environment,
        user_turns=script.user,
        model=model,
        limits=effective,
        policy=PRACTICE_POLICY,
        dispatcher=dispatcher,
    )
    return environment, model, result, injector, dispatcher


def run_steps(
    steps: list[dict[str, Any]],
    user: list[dict[str, Any]],
    limits: EpisodeLimits | None = None,
    env: PracticeRetailEnv | None = None,
) -> tuple[PracticeRetailEnv, ScriptedModel, EpisodeResult]:
    environment = env or PracticeRetailEnv.default()
    model = ScriptedModel(steps)
    result = run_episode(
        env=environment,
        user_turns=[UserTurn.from_dict(turn) for turn in user],
        model=model,
        limits=limits,
        policy=PRACTICE_POLICY,
    )
    return environment, model, result


def tool_payloads(result: EpisodeResult) -> list[dict[str, Any]]:
    """Decode every tool result body in order."""
    payloads = []
    for message in result.history:
        if message.role == "tool":
            payloads.append(json.loads(message.content or "{}"))
    return payloads


def event_of_last_user_message(result: EpisodeResult, needle: str) -> int:
    for message in reversed(result.history):
        if message.role == "user" and needle in (message.content or ""):
            return message.event
    raise AssertionError(f"no user message containing {needle!r}")
