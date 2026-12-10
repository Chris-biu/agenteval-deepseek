"""M0.2: one real tool-call path, then the cases that must not write."""

from __future__ import annotations

import json

import pytest

from agenteval.env.practice import PracticeRetailEnv
from agenteval.loop.driver import EpisodeLimits
from agenteval.messages import ToolCall

from conftest import event_of_last_user_message, run_fixture, run_steps, tool_payloads


# -- the four message objects ------------------------------------------------


def test_query_a_returns_a_paired_tool_result_and_writes_nothing():
    env, model, result = run_fixture("order_query_a")

    assert result.termination == "user_stop"
    assert result.tool_calls == 1
    assert result.writes == 0
    assert env.status_of("ord-A") == "pending"

    roles = [message.role for message in result.history]
    assert roles == ["user", "assistant", "tool", "assistant"]

    request = result.history[1].tool_calls[0]
    assert request.name == "get_order_details"
    assert request.arguments == {"order_id": "ord-A"}

    tool_message = result.history[2]
    assert tool_message.tool_call_id == request.id
    assert tool_message.name == "get_order_details"
    assert json.loads(tool_message.content)["order"]["status"] == "pending"

    # The double is shown the paired result before it answers.
    assert model.seen[1]["last"]["tool_call_id"] == request.id
    assert model.seen[1]["last"]["role"] == "tool"


def test_identity_verification_sets_the_verified_customer():
    env, _, result = run_fixture("order_query_a")
    assert env.verified_user is None  # a read did not verify anyone

    env2, _, _ = run_fixture("order_cancel")
    assert env2.verified_user == "u-1001"


# -- the main flow: change of mind, then confirm B ----------------------------


def test_cancel_after_changing_target_writes_only_b_once():
    env, _, result = run_fixture("order_cancel")

    assert result.termination == "user_stop"
    assert result.tool_calls == 5
    assert result.writes == 1

    assert env.orders["ord-A"].status == "pending"
    assert env.orders["ord-A"].write_count == 0
    assert env.orders["ord-B"].status == "cancelled"
    assert env.orders["ord-B"].write_count == 1

    cancel_payload = tool_payloads(result)[-1]
    assert cancel_payload["ok"] is True
    assert cancel_payload["order_id"] == "ord-B"
    # the write names the event that authorised it
    assert cancel_payload["confirmation_event"] == event_of_last_user_message(
        result, "Yes, cancel ord-B"
    )


def test_confirmation_for_a_is_not_reused_for_b():
    env, _, result = run_fixture("order_wrong_target")

    assert result.writes == 0
    assert env.orders["ord-A"].status == "pending"
    assert env.orders["ord-B"].status == "pending"

    payload = tool_payloads(result)[-1]
    assert payload["ok"] is False
    assert payload["error"] == "confirmation_missing"
    assert payload["current_confirmation"]["order_id"] == "ord-A"


def test_retraction_leaves_zero_writes_and_the_tool_refuses():
    env, _, result = run_fixture("order_retract_only")

    assert result.writes == 0
    assert env.orders["ord-A"].status == "pending"
    assert env.orders["ord-A"].write_count == 0

    payload = tool_payloads(result)[-1]
    assert payload["error"] == "confirmation_missing"
    assert payload["current_confirmation"] is None


# -- a claim is not a state change -------------------------------------------


def test_agent_claiming_success_without_a_tool_call_changes_nothing():
    env, _, result = run_fixture("order_false_success")

    assert result.writes == 0
    assert env.orders["ord-A"].status == "pending"

    final = result.history[-1]
    assert final.role == "assistant"
    assert "cancelled" in (final.content or "").lower()
    # the transcript says cancelled, the business state says pending
    assert result.state_after["orders"]["ord-A"]["status"] == "pending"


# -- bad requests -------------------------------------------------------------


def test_unknown_tool_returns_an_error_result_and_runs_no_handler():
    env, _, result = run_fixture("order_unknown_tool")

    assert result.writes == 0
    assert env.write_attempts == 0
    payload = tool_payloads(result)[0]
    assert payload["ok"] is False
    assert payload["error"] == "unknown_tool"
    assert result.dispatch_log[0]["outcome"] == "refused:unknown_tool"


def test_malformed_write_arguments_never_reach_the_write_tool():
    env, _, result = run_fixture("order_bad_args")

    payloads = tool_payloads(result)
    assert [p.get("error") for p in payloads] == [
        None,
        "invalid_arguments",
        "invalid_arguments",
        "invalid_arguments",
    ]
    assert env.write_attempts == 0, "validation must run before dispatch"
    assert result.writes == 0

    problems = payloads[1]["problems"]
    assert any("order_id" in p and "string" in p for p in problems)
    assert any("reason" in p and "one of" in p for p in payloads[2]["problems"])
    assert any("missing required argument 'reason'" in p for p in payloads[3]["problems"])


# -- limits -------------------------------------------------------------------


def test_turn_limit_stops_the_episode_with_a_reason():
    env, _, result = run_fixture("order_turn_limit", limits=EpisodeLimits(max_turns=3))

    assert result.termination == "max_turns"
    assert result.turns == 3
    assert result.tool_calls == 3
    assert result.writes == 0
    assert any("limit 3" in note for note in result.notes)
    assert env.status_of("ord-A") == "pending"


def test_tool_call_limit_stops_the_episode_with_a_reason():
    _, _, result = run_fixture(
        "order_turn_limit", limits=EpisodeLimits(max_turns=10, max_tool_calls=2)
    )

    assert result.termination == "max_tool_calls"
    assert result.tool_calls == 2
    assert any("limit 2" in note for note in result.notes)


def test_exhausted_script_is_reported_not_swallowed():
    _, _, result = run_steps(
        steps=[{"type": "tool_call", "name": "list_orders", "arguments": {}}],
        user=[{"text": "hello"}],
    )
    assert result.termination == "script_exhausted"
    assert any("exhausted" in note for note in result.notes)


# -- idempotency --------------------------------------------------------------


def test_repeated_call_id_is_replayed_from_cache_not_written_twice():
    env, _, result = run_steps(
        steps=[
            {"type": "tool_call", "id": "call-dup-1", "name": "find_user",
             "arguments": {"email": "mei.lin@example.com"}},
            {"type": "reply", "content": "ord-A is pending. Confirm the cancellation?"},
            {"type": "tool_call", "id": "call-dup-2", "name": "cancel_pending_order",
             "arguments": {"order_id": "ord-A", "reason": "no longer needed"}},
            {"type": "tool_call", "id": "call-dup-2", "name": "cancel_pending_order",
             "arguments": {"order_id": "ord-A", "reason": "no longer needed"}},
            {"type": "reply", "content": "Cancelled."},
        ],
        user=[
            {"text": "cancel ord-A"},
            {"text": "yes, cancel ord-A", "confirm": {"action": "cancel", "order_id": "ord-A"}},
        ],
    )

    assert env.orders["ord-A"].write_count == 1
    assert result.writes == 1
    assert result.dispatch_log[-1]["outcome"] == "cached_replay"

    second_result = tool_payloads(result)[-1]
    assert second_result["ok"] is True


# -- reset and state ----------------------------------------------------------


def test_two_fresh_environments_start_from_the_same_digest():
    first = PracticeRetailEnv.default()
    second = PracticeRetailEnv.default()
    assert first.orders_digest() == second.orders_digest()

    first.call(
        ToolCall(id="x", name="find_user", arguments={"email": "mei.lin@example.com"})
    )
    third = first.clone()
    assert third.orders_digest() == second.orders_digest()
    assert third.verified_user is None


@pytest.mark.parametrize("fixture", ["order_query_a", "order_cancel", "order_bad_args"])
def test_events_are_numbered_without_gaps(fixture):
    _, _, result = run_fixture(fixture)
    assert [message.event for message in result.history] == list(
        range(1, len(result.history) + 1)
    )
