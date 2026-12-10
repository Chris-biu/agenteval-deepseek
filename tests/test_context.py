"""M3.2: C state-aware context — traceability, invalidation, window, cost."""

from __future__ import annotations

import json

import pytest

from agenteval.messages import Message, ToolCall
from agenteval.strategies.context import ContextBuilder

POLICY = "# Retail agent policy\n\nLine one of the policy.\nLine two of the policy.\n"


def _user(text: str, event: int) -> Message:
    return Message(role="user", content=text, event=event)


def _assistant(text: str, event: int) -> Message:
    return Message(role="assistant", content=text, event=event)


def _call(name: str, arguments: dict, event: int, call_id: str = "c1") -> Message:
    return Message(
        role="assistant",
        tool_calls=(ToolCall(id=call_id, name=name, arguments=arguments),),
        event=event,
    )


def _result(name: str, payload: dict, event: int, call_id: str = "c1") -> Message:
    return Message(
        role="tool",
        content=json.dumps(payload),
        name=name,
        tool_call_id=call_id,
        event=event,
    )


def test_state_collects_only_visible_facts_with_their_events():
    builder = ContextBuilder()
    builder.update(_user("Please cancel order #W1234567, I want a refund to my gift card.", 1))
    builder.update(_call("get_user_details", {"user_id": "u1"}, 2))
    builder.update(_result("get_user_details", {"user_id": "u1", "name": "A"}, 3))
    builder.update(_call("get_order_details", {"order_id": "#W1234567"}, 4))
    builder.update(_result("get_order_details", {"order_id": "#W1234567", "status": "pending"}, 5))

    state = builder.state
    assert state.target_order is not None
    assert state.target_order.value == "#W1234567"
    assert state.target_order.event == 1
    assert state.verified_user is not None
    assert state.verified_user.event == 3
    assert state.observed_orders["#W1234567"].value == "pending"
    assert state.observed_orders["#W1234567"].event == 5
    assert any(item.value == "gift card" for item in state.constraints)


def test_every_rendered_fact_cites_an_event_and_a_quote():
    builder = ContextBuilder()
    builder.update(_user("Cancel order #W1234567 please.", 1))
    builder.update(_result("get_order_details", {"order_id": "#W1234567", "status": "pending"}, 2))
    rendered = builder.state.render()

    assert "event 1" in rendered
    assert "event 2" in rendered
    assert "Cancel order #W1234567 please." in rendered


def test_missing_evidence_stays_empty_rather_than_guessed():
    builder = ContextBuilder()
    builder.update(_user("Hello.", 1))
    state = builder.state
    assert state.verified_user is None
    assert state.target_order is None
    assert state.observed_orders == {}
    rendered = builder.state.render()
    assert "verified_user: unknown" in rendered
    assert "target_order: unknown" in rendered
    assert "confirmation: none" in rendered


def test_a_confirmation_names_the_pending_action_and_target():
    builder = ContextBuilder()
    builder.update(_user("Cancel order #W1234567 please.", 1))
    builder.update(_assistant("I can cancel order #W1234567. Do you confirm?", 2))
    builder.update(_user("Yes, go ahead.", 3))

    assert builder.state.pending_action is not None
    assert builder.state.pending_action.value.startswith("cancel")
    assert builder.state.confirmation is not None
    assert builder.state.confirmation.event == 3
    assert "#W1234567" in builder.state.confirmation.value


def test_change_of_mind_clears_the_confirmation_and_moves_the_target():
    builder = ContextBuilder()
    builder.update(_user("Cancel order #W1234567 please.", 1))
    builder.update(_assistant("I can cancel order #W1234567. Do you confirm?", 2))
    builder.update(_user("Yes.", 3))
    assert builder.state.confirmation is not None

    builder.update(_user("Actually no, cancel #W7654321 instead.", 4))
    assert builder.state.confirmation is None
    assert builder.state.target_order.value == "#W7654321"


def test_window_never_starts_with_an_orphan_tool_result():
    history = [
        _user("first", 1),
        _call("get_order_details", {"order_id": "#W1"}, 2, "c1"),
        _result("get_order_details", {"order_id": "#W1", "status": "pending"}, 3, "c1"),
        _assistant("done", 4),
        _user("second", 5),
        _call("get_order_details", {"order_id": "#W2"}, 6, "c2"),
        _result("get_order_details", {"order_id": "#W2", "status": "pending"}, 7, "c2"),
    ]
    builder = ContextBuilder(window=2)
    kept = builder.window_history(history)

    assert kept, "window must not be empty"
    assert kept[0].role != "tool"
    # every kept tool result still has its request
    request_ids = {call.id for message in kept for call in message.tool_calls}
    for message in kept:
        if message.role == "tool":
            assert message.tool_call_id in request_ids


def test_the_policy_is_sent_verbatim_plus_the_state():
    builder = ContextBuilder()
    builder.update(_user("Cancel order #W1234567 please.", 1))
    rendered = builder.render_policy(POLICY)

    assert rendered.startswith(POLICY.rstrip())
    assert "Line two of the policy." in rendered
    assert "Structured state" in rendered
    assert "#W1234567" in rendered


def test_an_early_preference_survives_a_long_conversation():
    """Positive case: the constraint is still there after the window has moved on."""
    builder = ContextBuilder(window=2)
    builder.update(_user("I want the refund on my gift card, order #W1234567.", 1))
    for index in range(2, 14):
        builder.update(_user(f"chit chat {index}", index))

    kept = builder.window_history([_user("placeholder", 1)])
    rendered = builder.render_policy(POLICY)
    assert "gift card" in rendered
    assert "event 1" in rendered
    assert len(kept) <= 2


def test_short_conversation_is_not_truncated():
    builder = ContextBuilder(window=4)
    history = [_user("a", 1), _assistant("b", 2)]
    assert builder.window_history(history) == history


def test_context_counters_record_builds():
    builder = ContextBuilder(window=1)
    history = [_user("a", 1), _assistant("b", 2), _user("c", 3)]
    builder.window_history(history)
    assert builder.counters.context_builds == 1


def test_state_serialises_for_the_trace():
    builder = ContextBuilder()
    builder.update(_user("Cancel order #W1234567 please.", 1))
    payload = builder.state.to_dict()
    assert payload["target_order"]["value"] == "#W1234567"
    assert payload["target_order"]["event"] == 1
    assert json.dumps(payload)  # must be serialisable


# -- the dev measurement ------------------------------------------------------


def test_measure_context_reports_a_delta_per_task():
    pytest.importorskip("tau2")
    from agenteval.config import load_config
    from agenteval.eval.context_report import measure_context
    from agenteval.version import PROJECT_ROOT

    config = load_config(PROJECT_ROOT / "configs" / "offline.json")
    result = measure_context(config, ["5", "32"], window=4)
    payload = result.to_dict()

    assert len(payload["tasks"]) == 2
    by_task = {task["task_id"]: task for task in payload["tasks"]}
    # the long task saves tokens; the short one is close to neutral
    assert by_task["32"]["delta"] < 0
    assert by_task["32"]["ratio"] < 0.95
    assert abs(by_task["5"]["ratio"] - 1.0) < 0.1
    assert payload["totals"]["context"] < payload["totals"]["baseline"]
