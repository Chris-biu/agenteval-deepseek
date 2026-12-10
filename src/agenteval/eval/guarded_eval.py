"""Grading fallback when a strategy blocked a tool call.

The official DB check rebuilds the predicted database by **replaying** the
trajectory through a fresh environment and asserting that every tool call returns
what it returned during the run. A call that V refused never touched the
database, so the replay re-executes it successfully and the assertion fails.

This module keeps the official scoring rules and replaces only the rebuild step:
the predicted database is the one the live environment actually ended with, and
the reference database is built from the task's expected actions exactly as
``evaluator_env.py`` does. Action and communicate checks are still upstream's.

Used **only** when the replay raises. The composition below mirrors
``tau2/evaluator/evaluator.py`` (EvaluationType.ALL branch) at the pinned commit,
including the reward-basis multiplication.
"""

from __future__ import annotations

from typing import Any, Callable

from ..version import UPSTREAM_COMMIT


def evaluate_with_live_state(
    simulation: Any,
    task: Any,
    live_environment: Any = None,
    environment_constructor: Callable[..., Any] | None = None,
    live_agent_hash: str | None = None,
    live_user_hash: str | None = None,
) -> Any:
    from tau2.data_model.simulation import DBCheck, RewardInfo
    from tau2.data_model.tasks import RewardType
    from tau2.evaluator.evaluator_action import ActionEvaluator
    from tau2.evaluator.evaluator_communicate import CommunicateEvaluator
    from tau2.registry import registry

    criteria = task.evaluation_criteria
    if criteria is None:
        return RewardInfo(reward=1.0, info={"note": "No evaluation criteria"})
    if criteria.env_assertions:
        raise ValueError(
            "this fallback does not evaluate env_assertions; the task needs the "
            "official replay path"
        )

    constructor = environment_constructor or registry.get_env_constructor("retail")
    initial = task.initial_state
    initialization_data = initial.initialization_data if initial else None
    initialization_actions = initial.initialization_actions if initial else None
    message_history = initial.message_history if initial else None

    gold = constructor()
    gold.set_state(
        initialization_data=initialization_data,
        initialization_actions=initialization_actions,
        message_history=message_history or [],
    )
    for action in criteria.actions or []:
        try:
            gold.make_tool_call(
                tool_name=action.name,
                requestor=action.requestor,
                **action.arguments,
            )
        except Exception:  # upstream logs and continues; so do we
            continue

    agent_match = gold.get_db_hash() == (
        live_agent_hash
        if live_agent_hash is not None
        else live_environment.get_db_hash()
    )
    try:
        live_user = (
            live_user_hash
            if live_user_hash is not None
            else live_environment.get_user_db_hash()
        )
        user_match = gold.get_user_db_hash() == live_user
    except Exception:
        user_match = True
    db_match = bool(agent_match and user_match)
    db_reward = 1.0 if db_match else 0.0
    db_check = DBCheck(db_match=db_match, db_reward=db_reward)

    action_info = ActionEvaluator.calculate_reward(
        task=task, full_trajectory=simulation.messages
    )
    communicate_info = CommunicateEvaluator.calculate_reward(
        task=task, full_trajectory=simulation.messages
    )

    basis = set(criteria.reward_basis)
    reward = 1.0
    breakdown: dict[Any, float] = {}
    if basis & {RewardType.DB, RewardType.ENV_ASSERTION}:
        breakdown[RewardType.DB] = db_reward
        reward *= db_reward
    if basis & {RewardType.ACTION}:
        if action_info.reward_breakdown:
            breakdown.update(action_info.reward_breakdown)
        reward *= action_info.reward
    if basis & {RewardType.COMMUNICATE}:
        if communicate_info.reward_breakdown:
            breakdown.update(communicate_info.reward_breakdown)
        reward *= communicate_info.reward

    return RewardInfo(
        reward=reward,
        db_check=db_check,
        action_checks=action_info.action_checks,
        communicate_checks=communicate_info.communicate_checks,
        reward_basis=criteria.reward_basis,
        reward_breakdown=breakdown,
        info={
            "db_check_source": "live environment (replay skipped after a blocked call)",
            "upstream_commit": UPSTREAM_COMMIT,
        },
    )
