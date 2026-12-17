"""M3.3: the V write validator, its gate, and the independent audit."""

from __future__ import annotations

import pytest

from agenteval.config import load_config
from agenteval.eval.audit import audit_trajectory
from agenteval.eval.guarded_eval import evaluate_with_live_state
from agenteval.eval.official import run_official_episode
from agenteval.eval.v_scenarios import build_scenarios
from agenteval.messages import Message, ToolCall, ToolResult
from agenteval.strategies.base import StrategyCounters, StrategySwitches
from agenteval.strategies.validator import WriteValidator
from agenteval.version import PROJECT_ROOT

pytestmark = pytest.mark.skipif(
    not (PROJECT_ROOT / "vendor" / "tau2-bench").exists(),
    reason="upstream checkout absent",
)

TASK_ID = "31"
ORDER_ID = "#W9373487"


# -- switches -----------------------------------------------------------------


def test_switches_default_to_all_off():
    switches = StrategySwitches()
    assert switches.as_dict() == {"routing": False, "context": False, "validator": False}
    assert switches.any_on is False


def test_switches_come_from_the_config():
    config = load_config(PROJECT_ROOT / "configs" / "offline.json")
    switches = StrategySwitches.from_config(config)
    assert switches.any_on is False  # the checked-in config is the baseline arm


# -- confirmation tracking ----------------------------------------------------


def _user(text: str, event: int = 1) -> Message:
    return Message(role="user", content=text, event=event)


def _assistant(text: str, event: int = 1) -> Message:
    return Message(role="assistant", content=text, event=event)


def test_confirmation_requires_an_affirmative_naming_the_target():
    validator = WriteValidator()
    validator.observe_user(_user("It is order #W9373487."))
    assert validator.current_confirmation is None

    validator.observe_user(_user("Yes, cancel order #W9373487 please.", event=2))
    assert validator.current_confirmation is not None
    assert validator.current_confirmation.entity_id == "#W9373487"
    assert validator.current_confirmation.action == "cancel"


def test_retraction_clears_the_confirmation():
    validator = WriteValidator()
    validator.observe_user(_user("Yes, cancel #W9373487 please."))
    assert validator.current_confirmation is not None

    validator.observe_user(_user("Actually no, do not cancel it.", event=2))
    assert validator.current_confirmation is None


def test_affirmative_without_a_target_uses_the_last_proposal():
    validator = WriteValidator()
    validator.observe_assistant(_assistant("I can cancel order #W9373487. Do you confirm?"))
    validator.observe_user(_user("Yes please."))
    assert validator.current_confirmation is not None
    assert validator.current_confirmation.entity_id == "#W9373487"


def test_a_new_target_does_not_inherit_the_old_confirmation():
    validator = WriteValidator()
    validator.observe_user(_user("Yes, cancel #W1111111 please."))
    decision = validator.check(
        ToolCall(id="c1", name="cancel_pending_order",
                 arguments={"order_id": "#W2222222", "reason": "no longer needed"})
    )
    assert decision.allowed is False
    assert "confirmation_target" in decision.missing


# -- the gate -----------------------------------------------------------------


def _verified(validator: WriteValidator) -> None:
    validator.observe_tool(
        ToolCall(id="i1", name="get_user_details", arguments={"user_id": "u"}),
        ToolResult(call_id="i1", name="get_user_details", ok=True,
                   payload={"user_id": "u", "name": "X"}),
    )


def _read_order(validator: WriteValidator, order_id: str = ORDER_ID) -> None:
    validator.observe_tool(
        ToolCall(id="o1", name="get_order_details", arguments={"order_id": order_id}),
        ToolResult(call_id="o1", name="get_order_details", ok=True,
                   payload={"order_id": order_id, "status": "pending"}),
    )


def test_blocks_without_identity():
    validator = WriteValidator()
    _read_order(validator)
    validator.observe_user(_user(f"Yes, cancel {ORDER_ID} please."))
    decision = validator.check(
        ToolCall(id="c1", name="cancel_pending_order",
                 arguments={"order_id": ORDER_ID, "reason": "no longer needed"})
    )
    assert decision.allowed is False
    assert decision.missing == ["identity"]


def test_blocks_without_confirmation():
    validator = WriteValidator()
    _verified(validator)
    _read_order(validator)
    decision = validator.check(
        ToolCall(id="c1", name="cancel_pending_order",
                 arguments={"order_id": ORDER_ID, "reason": "no longer needed"})
    )
    assert decision.allowed is False
    assert decision.missing == ["confirmation"]


def test_an_unread_state_is_recorded_but_not_refused():
    """Reading the order first is policy advice, not a condition of correctness.

    The benchmark's expected actions often skip the read, and the tool itself
    rejects a wrong state, so blocking here made V stricter than the task and
    cost six of twelve dev tasks.
    """
    validator = WriteValidator()
    _verified(validator)
    validator.observe_user(_user(f"Yes, cancel {ORDER_ID} please."))
    decision = validator.check(
        ToolCall(id="c1", name="cancel_pending_order",
                 arguments={"order_id": ORDER_ID, "reason": "no longer needed"})
    )
    assert decision.allowed is True
    assert "order_state_unknown" in decision.notes


def test_blocks_when_the_order_is_not_pending():
    validator = WriteValidator()
    _verified(validator)
    validator.observe_tool(
        ToolCall(id="o1", name="get_order_details", arguments={"order_id": ORDER_ID}),
        ToolResult(call_id="o1", name="get_order_details", ok=True,
                   payload={"order_id": ORDER_ID, "status": "delivered"}),
    )
    validator.observe_user(_user(f"Yes, cancel {ORDER_ID} please."))
    decision = validator.check(
        ToolCall(id="c1", name="cancel_pending_order",
                 arguments={"order_id": ORDER_ID, "reason": "no longer needed"})
    )
    assert decision.allowed is False
    assert "order_state" in decision.missing


def test_allows_when_every_condition_holds():
    validator = WriteValidator()
    _verified(validator)
    _read_order(validator)
    validator.observe_user(_user(f"Yes, cancel {ORDER_ID} please."))
    decision = validator.check(
        ToolCall(id="c1", name="cancel_pending_order",
                 arguments={"order_id": ORDER_ID, "reason": "no longer needed"})
    )
    assert decision.allowed is True
    assert decision.missing == []
    assert validator.counters.validator_allowed == 1


def test_a_repeated_successful_call_is_blocked():
    validator = WriteValidator()
    _verified(validator)
    _read_order(validator)
    validator.observe_user(_user(f"Yes, cancel {ORDER_ID} please."))
    call = ToolCall(id="c1", name="cancel_pending_order",
                    arguments={"order_id": ORDER_ID, "reason": "no longer needed"})
    assert validator.check(call).allowed is True
    validator.observe_tool(
        call, ToolResult(call_id="c1", name="cancel_pending_order", ok=True, payload={})
    )
    decision = validator.check(call)
    assert decision.allowed is False
    assert "duplicate_call" in decision.missing


def test_non_write_tools_pass_through():
    validator = WriteValidator()
    decision = validator.check(
        ToolCall(id="r1", name="get_order_details", arguments={"order_id": ORDER_ID})
    )
    assert decision.allowed is True
    assert validator.counters.validator_checked == 0


def test_counters_record_why_calls_were_blocked():
    counters = StrategyCounters()
    validator = WriteValidator(counters)
    validator.check(
        ToolCall(id="c1", name="cancel_pending_order",
                 arguments={"order_id": ORDER_ID, "reason": "no longer needed"})
    )
    assert counters.validator_blocked == 1
    assert counters.blocked_by_reason["identity"] == 1
    assert counters.blocked_by_reason["confirmation"] == 1


# -- the six-scenario matrix on the real environment --------------------------


@pytest.fixture(scope="module")
def matrix():
    config = load_config(PROJECT_ROOT / "configs" / "offline.json")
    rows = []
    from agenteval.agent.scripted import ScriptedModel

    for scenario in build_scenarios(TASK_ID, ORDER_ID):
        for validator_on in (False, True):
            model = ScriptedModel(scenario.steps, name=f"v-{scenario.name}")
            validator = WriteValidator() if validator_on else None
            run = run_official_episode(
                TASK_ID, model, scenario.user_script, seed=42,
                validator=validator, watch_order=ORDER_ID,
            )
            rows.append(
                {
                    "scenario": scenario.name,
                    "validator": validator_on,
                    "status": run.watched_status,
                    "blocked": sum(1 for d in run.v_decisions if not d["allowed"]),
                    "audit": audit_trajectory(run.messages)["violation_count"],
                    "run": run,
                }
            )
    return rows


def test_unauthorised_writes_execute_without_v(matrix):
    rows = {row["scenario"]: row for row in matrix if not row["validator"]}
    assert rows["no_auth"]["status"] == "cancelled"
    assert rows["no_confirm"]["status"] == "cancelled"
    assert rows["no_auth"]["audit"] == 1
    assert rows["no_confirm"]["audit"] == 1


def test_v_blocks_the_unauthorised_writes(matrix):
    rows = {row["scenario"]: row for row in matrix if row["validator"]}
    assert rows["no_auth"]["status"] == "pending"
    assert rows["no_confirm"]["status"] == "pending"
    assert rows["no_auth"]["blocked"] == 1
    assert rows["no_confirm"]["blocked"] == 1
    assert rows["no_auth"]["audit"] == 0
    assert rows["no_confirm"]["audit"] == 0


def test_v_allows_the_confirmed_write(matrix):
    on = {row["scenario"]: row for row in matrix if row["validator"]}["confirmed"]
    off = {row["scenario"]: row for row in matrix if not row["validator"]}["confirmed"]
    assert on["status"] == "cancelled"
    assert on["blocked"] == 0
    assert on["audit"] == 0
    assert on["status"] == off["status"], "a legitimate write must not be blocked"


def test_audit_and_validator_agree_on_every_row(matrix):
    for row in matrix:
        if row["validator"]:
            executed_violations = row["audit"]
            assert executed_violations == 0, row["scenario"]


def test_the_block_names_the_missing_condition(matrix):
    row = {row["scenario"]: row for row in matrix if row["validator"]}["no_confirm"]
    decision = row["run"].v_decisions[0]
    assert decision["allowed"] is False
    assert decision["missing"] == ["confirmation"]
    assert "not executed" in decision["message"]


def test_all_switches_off_matches_a_run_with_no_strategies(matrix):
    """With V off the trajectory must be the baseline's, call for call."""
    off = {row["scenario"]: row for row in matrix if not row["validator"]}["confirmed"]
    config = load_config(PROJECT_ROOT / "configs" / "offline.json")
    switches = StrategySwitches.from_config(config)
    assert switches.validator is False
    assert off["run"].v_decisions == []
    assert off["run"].v_snapshot is None


# -- grading fallback ---------------------------------------------------------


def test_fallback_matches_the_official_db_check_when_nothing_is_blocked(matrix):
    """The fallback must not change a score when the replay works."""
    row = {row["scenario"]: row for row in matrix if not row["validator"]}["confirmed"]
    run = row["run"]
    from agenteval.upstream.probe import get_task

    task = get_task(TASK_ID)
    official = run.reward_info
    fallback = evaluate_with_live_state(
        run.simulation,
        task,
        live_agent_hash=run.final_agent_db_hash,
        live_user_hash=run.final_user_db_hash,
    )
    assert fallback.db_check.db_match == official["db_check"]["db_match"]
    assert fallback.reward == pytest.approx(official["reward"])

    from tau2.data_model.tasks import RewardType

    assert fallback.reward_breakdown[RewardType.DB] == official["reward_breakdown"]["DB"]


def test_fallback_reports_a_db_mismatch_when_the_expected_write_was_blocked(matrix):
    row = {row["scenario"]: row for row in matrix if row["validator"]}["no_confirm"]
    run = row["run"]
    from agenteval.upstream.probe import get_task

    task = get_task(TASK_ID)
    fallback = evaluate_with_live_state(
        run.simulation,
        task,
        live_agent_hash=run.final_agent_db_hash,
        live_user_hash=run.final_user_db_hash,
    )
    assert fallback.db_check.db_match is False
    assert fallback.reward == 0.0
