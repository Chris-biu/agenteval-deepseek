"""Run one task through the official orchestrator and grader.

This is the live path minus the model. It builds the real environment, the real
orchestrator and the real evaluator, and lets an injected decision model drive
it. With a scripted model it is a plumbing check; with a real model it is the
M1.2 smoke run.

Nothing here decides success. The reward comes from
``tau2.evaluator.evaluator.evaluate_simulation``, and the termination reason from
the orchestrator, exactly as upstream produces them.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Sequence

from ..adapters.tau2 import ScriptedUser, Tau2Agent
from ..agent.base import DecisionModel
from ..version import UPSTREAM_COMMIT


@dataclass
class OfficialRun:
    task_id: str
    reward: float
    reward_info: dict[str, Any]
    termination: str
    steps: int
    messages: list[dict[str, Any]]
    visible_inputs: list[dict[str, Any]]
    tool_calls: int
    tool_errors: int
    seed: int | None = None
    upstream_commit: str = UPSTREAM_COMMIT
    notes: list[str] = field(default_factory=list)
    v_decisions: list[dict[str, Any]] = field(default_factory=list)
    v_snapshot: dict[str, Any] | None = None
    watched_order: str | None = None
    watched_status: str | None = None
    simulation: Any = None
    route_log: list[dict[str, Any]] = field(default_factory=list)
    duplicate_calls: int = 0
    context_log: list[dict[str, Any]] = field(default_factory=list)
    context_state: dict[str, Any] | None = None
    prompt_tokens: list[int] = field(default_factory=list)
    final_agent_db_hash: str | None = None
    final_user_db_hash: str | None = None

    def summary(self) -> dict[str, Any]:
        return {
            "task_id": self.task_id,
            "reward": self.reward,
            "reward_info": self.reward_info,
            "termination": self.termination,
            "steps": self.steps,
            "tool_calls": self.tool_calls,
            "tool_errors": self.tool_errors,
            "seed": self.seed,
            "upstream_commit": self.upstream_commit,
            "notes": list(self.notes),
            "v_decisions": list(self.v_decisions),
            "watched_order": self.watched_order,
            "watched_status": self.watched_status,
        }


def _quiet_upstream() -> None:
    """Silence tau2's debug logging unless explicitly asked for it.

    Upstream logs every tool response at DEBUG, which drowns a run report.
    Set AGENTEVAL_TAU2_DEBUG=1 to keep it. litellm's remote price-map fetch is
    disabled too: an offline run must not need the network.
    """
    import os

    os.environ.setdefault("LITELLM_LOCAL_MODEL_COST_MAP", "True")
    if os.environ.get("AGENTEVAL_TAU2_DEBUG") == "1":
        return
    try:
        from loguru import logger

        logger.remove()
    except Exception:  # loguru is a hard dependency of tau2, but never fail on logging
        pass


def run_official_episode(
    task_id: str,
    model: DecisionModel,
    user: Sequence[str] | Any,
    max_steps: int = 100,
    max_errors: int = 10,
    seed: int | None = None,
    evaluation_type: str = "all",
    validator: Any = None,
    router: Any = None,
    context: Any = None,
    measure_tokens: bool = False,
    watch_order: str | None = None,
) -> OfficialRun:
    """Run one retail task end to end with the official components.

    ``user`` is either a list of scripted lines (wrapped in :class:`ScriptedUser`)
    or an upstream user simulator instance, so the same runner serves the
    plumbing check and the live path. ``validator`` is an optional V strategy; it
    is applied at the environment boundary, never inside the agent.
    """
    _quiet_upstream()
    from tau2.data_model.message import ToolMessage as Tau2ToolMessage
    from tau2.evaluator.evaluator import EvaluationType, evaluate_simulation
    from tau2.orchestrator.orchestrator import Orchestrator
    from tau2.registry import registry

    from ..adapters.tau2 import ObservingUser
    from ..upstream.probe import get_task

    task = get_task(task_id)
    environment = registry.get_env_constructor("retail")()
    agent = Tau2Agent(
        model,
        environment.get_tools(),
        environment.get_policy(),
        on_assistant=(validator.observe_assistant if validator is not None else None),
        router=router,
        context=context,
        measure_tokens=measure_tokens,
    )
    if not isinstance(user, (list, tuple)):
        user_impl = user
    else:
        user_impl = ScriptedUser(user, instructions=str(task.user_scenario))
    if validator is not None:
        user_impl = ObservingUser(user_impl, on_user=validator.observe_user)
        from ..strategies.validator import ValidatedEnvironment

        environment = ValidatedEnvironment(environment, validator)
    # exactly-once is a platform guarantee, applied to every arm
    from ..adapters.at_most_once import AtMostOnceEnvironment

    ledger = AtMostOnceEnvironment(environment)
    environment = ledger

    orchestrator = Orchestrator(
        domain="retail",
        agent=agent,
        user=user_impl,
        environment=environment,
        task=task,
        max_steps=max_steps,
        max_errors=max_errors,
        seed=seed,
        solo_mode=False,
    )
    simulation = orchestrator.run()
    notes: list[str] = []
    reward_info = None
    try:
        reward_info = evaluate_simulation(
            simulation=simulation,
            task=task,
            evaluation_type=EvaluationType(evaluation_type),
            solo_mode=False,
            domain="retail",
        )
    except ValueError as exc:
        if validator is None:
            raise
        # The DB check replays the trajectory and cannot re-execute a call that
        # V refused. Score from the live database instead, keeping the rest.
        from .guarded_eval import evaluate_with_live_state

        notes.append(
            "official replay could not re-execute a blocked call; the DB check "
            f"used the live environment instead ({exc.__class__.__name__})"
        )
        reward_info = evaluate_with_live_state(simulation, task, environment)
    simulation.reward_info = reward_info

    tool_messages = [
        message for message in simulation.messages if isinstance(message, Tau2ToolMessage)
    ]
    if agent.steps != len(agent.seen_inputs):
        notes.append("step count and recorded inputs disagree")

    reward_dump = reward_info.model_dump()
    breakdown = reward_dump.get("reward_breakdown")
    if isinstance(breakdown, dict):  # enum keys -> plain strings
        reward_dump["reward_breakdown"] = {
            str(getattr(key, "value", key)): value for key, value in breakdown.items()
        }

    watched_status = None
    if watch_order is not None:
        try:
            order = environment.use_tool("get_order_details", order_id=watch_order)
            watched_status = getattr(order, "status", None)
        except Exception as exc:  # never fail a run because of the observation
            notes.append(f"could not read back {watch_order}: {type(exc).__name__}")

    try:
        final_agent_hash = environment.get_db_hash()
    except Exception:
        final_agent_hash = None
    try:
        final_user_hash = environment.get_user_db_hash()
    except Exception:
        final_user_hash = None

    termination = simulation.termination_reason
    return OfficialRun(
        task_id=task_id,
        reward=float(reward_info.reward),
        reward_info=reward_dump,
        termination=str(getattr(termination, "value", termination)),
        steps=len(simulation.messages),
        messages=[_message_dict(message) for message in simulation.messages],
        visible_inputs=agent.seen_inputs,
        tool_calls=len(tool_messages),
        tool_errors=sum(1 for message in tool_messages if message.error),
        seed=seed,
        notes=notes,
        v_decisions=[decision.to_dict() for decision in getattr(validator, "decisions", [])],
        v_snapshot=validator.snapshot() if validator is not None else None,
        watched_order=watch_order,
        watched_status=watched_status,
        simulation=simulation,
        route_log=list(agent.route_log),
        duplicate_calls=ledger.duplicates,
        context_log=list(agent.context_log),
        context_state=context.state.to_dict() if context is not None else None,
        prompt_tokens=list(agent.prompt_tokens),
        final_agent_db_hash=final_agent_hash,
        final_user_db_hash=final_user_hash,
    )


def _message_dict(message: Any) -> dict[str, Any]:
    if hasattr(message, "model_dump"):
        data = message.model_dump()
        data.pop("raw_data", None)
        return data
    return {"repr": repr(message)}


def leak_check(run: OfficialRun, task_id: str) -> list[str]:
    """Check that the agent's visible input contains no grading information.

    The check runs on the text actually sent to the model on each step, which
    includes the assistant's own earlier turns — a grading field echoed into the
    history would reach the model just as surely as one in a user message.

    The channels are not equally risky:

    * **user** text must never contain an expected action name or the
      simulator's private brief — that hands over the answer;
    * **assistant** and **tool** text may legitimately name tools (a refusal
      says which call was refused, the model may say what it is doing), so they
      are only checked for grading keywords;
    * grading keywords (``evaluation_criteria``, ``reward_basis``,
      ``expected_state``, "reward") must not appear anywhere in the sent text.
    """
    from ..upstream.probe import get_task

    task = get_task(task_id)
    problems: list[str] = []
    criteria = task.evaluation_criteria
    action_names: list[str] = []
    if criteria is not None and criteria.actions:
        action_names = [action.name for action in criteria.actions]

    sent_text = "\n".join(entry.get("sent_text", "") for entry in run.visible_inputs)
    user_text = "\n".join(entry.get("sent_user_text", "") for entry in run.visible_inputs)
    if not sent_text:
        sent_text = "\n".join(entry.get("text", "") for entry in run.visible_inputs)
    if not user_text:
        user_text = "\n".join(entry.get("user_text", "") for entry in run.visible_inputs)

    for needle in action_names:
        if needle and needle in user_text:
            problems.append(f"user input contains the expected action {needle!r}")

    instructions = getattr(task.user_scenario, "instructions", None)
    if instructions is not None:
        text = str(instructions)
        snippet = text.strip().splitlines()[0][:40] if text.strip() else ""
        if len(snippet) >= 12 and snippet in user_text:
            problems.append("user input contains the simulator's private brief")

    for needle in ("evaluation_criteria", "reward_basis", "expected_state"):
        if needle in sent_text:
            problems.append(f"sent input contains {needle!r}")
    if "reward" in sent_text.lower():
        problems.append("sent input mentions reward")
    return problems
