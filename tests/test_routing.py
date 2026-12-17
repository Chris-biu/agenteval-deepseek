"""M3.1: R routing — recall, recovery and fallbacks."""

from __future__ import annotations

import pytest

from agenteval.adapters.tau2 import specs_from_tools
from agenteval.config import load_config
from agenteval.eval.routing_report import measure
from agenteval.manifests import read_all
from agenteval.messages import Message, ToolCall, ToolSpec
from agenteval.strategies.routing import ToolRouter, estimate_tool_tokens
from agenteval.version import PROJECT_ROOT

pytestmark = pytest.mark.skipif(
    not (PROJECT_ROOT / "vendor" / "tau2-bench").exists(),
    reason="upstream checkout absent",
)


@pytest.fixture(scope="module")
def specs() -> list[ToolSpec]:
    from agenteval.upstream.probe import make_environment

    return specs_from_tools(make_environment().get_tools())


def _user(text: str, event: int = 1) -> Message:
    return Message(role="user", content=text, event=event)


def _tool(name: str, event: int = 2) -> Message:
    return Message(role="tool", content="{}", name=name, tool_call_id="c", event=event)


# -- selection ----------------------------------------------------------------


def test_identity_tools_are_selected_before_authentication(specs):
    """Positive case: an unverified query must still reach the identity tools."""
    router = ToolRouter(k=4)
    decision = router.select([_user("I want to cancel an order")], specs)
    assert decision.stage == "identity"
    for name in ("find_user_id_by_email", "find_user_id_by_name_zip", "get_user_details"):
        assert name in decision.selected


def test_a_needed_tool_that_misses_the_cut_is_recovered_next_turn(specs):
    """Negative case: the router hid it, the next turn must show it again."""
    router = ToolRouter(k=2)
    history = [
        _user("where is my order"),
        _tool("get_user_details"),
        _tool("get_order_details"),
    ]
    first = router.select(history, specs)
    assert first.fallback is False
    assert "exchange_delivered_order_items" not in first.selected

    router.note_hidden(["exchange_delivered_order_items"])
    second = router.select(history, specs)
    assert "exchange_delivered_order_items" in second.selected


def test_fallback_on_empty_selection(specs):
    router = ToolRouter(k=4)
    decision = router.select([], specs)
    assert decision.fallback is False  # an empty history still has stage bonuses
    assert decision.selected


def test_fallback_below_threshold(specs):
    router = ToolRouter(k=4, threshold=99.0)
    decision = router.select([_user("zzz")], specs)
    assert decision.fallback is True
    assert decision.reason == "below_threshold"
    assert len(decision.selected) == len(specs)


def test_fallback_after_a_stall(specs):
    router = ToolRouter(k=4)
    router.note_turn(had_tool_call=False, progressed=False)
    router.note_turn(had_tool_call=False, progressed=False)
    decision = router.select([_user("cancel my order")], specs)
    assert decision.fallback is True
    assert decision.reason == "stalled_without_tool"


def test_progress_resets_the_stall_counter(specs):
    router = ToolRouter(k=4)
    router.note_turn(had_tool_call=False, progressed=False)
    router.note_turn(had_tool_call=True, progressed=False)
    decision = router.select([_user("cancel my order")], specs)
    assert decision.fallback is False


def test_required_tools_survive_a_small_k(specs):
    router = ToolRouter(k=1)
    decision = router.select([_user("cancel order #W1234567 please")], specs)
    assert "get_order_details" in decision.selected
    assert "cancel_pending_order" in decision.selected


def test_selection_is_deterministic(specs):
    history = [_user("I want to return an item from order #W1234567")]
    first = ToolRouter(k=6).select(history, specs).selected
    second = ToolRouter(k=6).select(history, specs).selected
    assert first == second


def test_non_write_turn_does_not_require_a_write_tool(specs):
    router = ToolRouter(k=6)
    decision = router.select(
        [_user("what is the status of my order?"), _tool("get_user_details")], specs
    )
    assert "cancel_pending_order" not in decision.required


# -- tokens -------------------------------------------------------------------


def test_token_estimate_names_its_tokenizer(specs):
    estimate = estimate_tool_tokens(specs)
    assert estimate["tokens"] > 0
    assert estimate["tokenizer"]


def test_routing_shrinks_the_catalogue(specs):
    full = estimate_tool_tokens(specs)["tokens"]
    router = ToolRouter(k=6)
    decision = router.select([_user("cancel order #W1234567 please")], specs)
    chosen = [spec for spec in specs if spec.name in decision.selected]
    assert estimate_tool_tokens(chosen)["tokens"] < full


# -- the dev measurement ------------------------------------------------------


@pytest.fixture(scope="module")
def measured():
    config = load_config(PROJECT_ROOT / "configs" / "offline.json")
    task_ids = read_all(PROJECT_ROOT / "manifests")["dev"]["task_ids"]
    return {result.k: result for result in measure(config, task_ids, (4, 6))}


def test_recall_is_measured_on_every_dev_step(measured):
    for k, result in measured.items():
        assert result.tasks == 12
        assert result.steps > 60
        assert 0.9 <= result.recall <= 1.0, (k, result.recall)


def test_k6_recalls_at_least_as_much_as_k4(measured):
    assert measured[6].recall >= measured[4].recall


def test_routing_cuts_tool_definition_tokens(measured):
    for result in measured.values():
        mean_selected = result.selected_tool_tokens / result.steps
        assert mean_selected < result.full_tool_tokens * 0.6


def test_the_measurement_records_the_remaining_misses(measured):
    # the remaining misses are utility/entity tools a text router cannot predict
    # from the request alone; recording them keeps a regression visible
    misses = sorted(
        row["task_id"] for row in measured[6].per_task if row["hidden_steps"]
    )
    assert misses == ["21", "41", "47", "98"], misses
