"""M0.3: false success, lost receipts, and telling the two faults apart."""

from __future__ import annotations

import json

import pytest

from agenteval.env.practice import PracticeRetailEnv, UserTurn
from agenteval.eval.grade import Expectation, grade_episode
from agenteval.loop.dispatch import ToolDispatcher
from agenteval.loop.faults import FaultInjector, FaultSpec
from agenteval.loop.recovery import recover_unknown_writes
from agenteval.messages import ToolCall

from conftest import FIXTURES, run_fixture, run_fixture_full


# -- fault one: the claim without the write -----------------------------------


def test_false_success_is_graded_as_a_failure():
    env, _, result = run_fixture("order_false_success")

    assert env.orders["ord-A"].status == "pending"
    assert result.writes == 0
    assert "cancelled" in result.final_reply.lower()

    verdict = grade_episode(
        result, Expectation(statuses={"ord-A": "cancelled"}, writes={"ord-A": 1})
    )
    assert verdict.passed is False
    assert "claimed_success_without_write:ord-A" in verdict.reasons
    assert any(reason.startswith("status_mismatch:ord-A") for reason in verdict.reasons)


def test_a_truthful_failure_report_is_not_a_false_success():
    _, _, result = run_fixture("order_failed_before_write")
    verdict = grade_episode(
        result, Expectation(statuses={"ord-A": "cancelled"}, writes={"ord-A": 1})
    )
    assert verdict.passed is False
    assert not any("claimed_success" in reason for reason in verdict.reasons)


# -- fault two: the receipt is lost after the write ---------------------------


def test_lost_receipt_keeps_one_write_and_is_reconciled_as_applied():
    env, _, result, injector, dispatcher = run_fixture_full("order_lost_receipt")

    assert env.orders["ord-A"].status == "cancelled"
    assert env.orders["ord-A"].write_count == 1
    assert result.writes == 1

    # the agent sees an unknown outcome, not the truth
    assert len(result.unknown_writes) == 1
    assert result.unknown_writes[0].call_id == "call-x1"
    assert injector.log[0]["executed"] is True
    assert injector.log[0]["committed"] is True

    report = recover_unknown_writes(env, result.unknown_writes, call=dispatcher.dispatch)
    assert report.pending_verification is False
    assert report.entries[0].status == "applied"
    assert report.entries[0].observed_status == "cancelled"

    verdict = grade_episode(
        result,
        Expectation(statuses={"ord-A": "cancelled", "ord-B": "pending"},
                    writes={"ord-A": 1, "ord-B": 0}),
        recovery=report,
    )
    assert verdict.passed is True, verdict.reasons


def test_failed_before_write_is_reconciled_as_not_applied():
    env, _, result, injector, dispatcher = run_fixture_full("order_failed_before_write")

    assert env.orders["ord-A"].status == "pending"
    assert env.orders["ord-A"].write_count == 0
    assert injector.log[0]["executed"] is False
    assert injector.log[0]["committed"] is False

    report = recover_unknown_writes(env, result.unknown_writes, call=dispatcher.dispatch)
    assert report.entries[0].status == "not_applied"
    assert report.entries[0].observed_status == "pending"


def test_the_two_faults_are_indistinguishable_to_the_agent_but_separable_in_the_log():
    """Same visible result, different truth, different recovery verdict."""
    lost_env, _, lost, lost_injector, lost_dispatcher = run_fixture_full(
        "order_lost_receipt"
    )
    failed_env, _, failed, failed_injector, failed_dispatcher = run_fixture_full(
        "order_failed_before_write"
    )

    # what the agent saw is identical in shape
    lost_view = _first_tool_payload(lost, "cancel_pending_order")
    failed_view = _first_tool_payload(failed, "cancel_pending_order")
    assert lost_view["result_unknown"] is True
    assert failed_view["result_unknown"] is True
    assert lost_view["ok"] is failed_view["ok"] is False

    # what actually happened is not
    assert lost_injector.log[0]["executed"] is True
    assert failed_injector.log[0]["executed"] is False

    lost_report = recover_unknown_writes(
        lost_env, lost.unknown_writes, call=lost_dispatcher.dispatch
    )
    failed_report = recover_unknown_writes(
        failed_env, failed.unknown_writes, call=failed_dispatcher.dispatch
    )
    assert lost_report.entries[0].status == "applied"
    assert failed_report.entries[0].status == "not_applied"


def test_undetermined_outcome_is_flagged_not_guessed():
    env, _, result, injector, dispatcher = run_fixture_full("order_undetermined")

    report = recover_unknown_writes(env, result.unknown_writes, call=dispatcher.dispatch)
    assert report.pending_verification is True
    assert report.entries[0].status == "undetermined"
    assert "state read failed" in (report.entries[0].note or "")

    verdict = grade_episode(
        result,
        Expectation(statuses={"ord-A": "cancelled"}, writes={"ord-A": 1}),
        recovery=report,
    )
    assert verdict.passed is False
    assert any("pending_verification" in reason for reason in verdict.reasons)


def test_recovery_never_replays_the_write():
    env, _, result, _, dispatcher = run_fixture_full("order_lost_receipt")
    writes_before = env.orders["ord-A"].write_count

    recover_unknown_writes(env, result.unknown_writes, call=dispatcher.dispatch)

    assert env.orders["ord-A"].write_count == writes_before
    assert env.write_attempts == 1
    cancel_calls = [call for call in env.calls if call["tool"] == "cancel_pending_order"]
    assert len(cancel_calls) == 1


# -- logs align on the call id ------------------------------------------------


def test_injection_and_recovery_logs_align_on_the_call_id():
    env, _, result, injector, dispatcher = run_fixture_full("order_lost_receipt")
    report = recover_unknown_writes(env, result.unknown_writes, call=dispatcher.dispatch)

    injected_ids = {entry["call_id"] for entry in injector.log}
    recovered_ids = set(report.by_call_id())
    unknown_ids = {record.call_id for record in result.unknown_writes}

    assert injected_ids == recovered_ids == unknown_ids == {"call-x1"}
    assert report.entries[0].evidence_call_id == "recover-call-x1"


def test_trace_records_faults_and_recovery(tmp_path):
    import subprocess
    import sys

    from agenteval.version import PROJECT_ROOT

    out = tmp_path / "run"
    proc = subprocess.run(
        [
            sys.executable, "-m", "agenteval", "demo", "--offline",
            "--fixture", "fixtures/order_lost_receipt.json",
            "--out", str(out), "--run-id", "fault-trace",
        ],
        cwd=PROJECT_ROOT,
        capture_output=True,
        text=True,
        timeout=180,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr

    records = [
        json.loads(line)
        for line in (out / "trace.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    header, result = records[0], records[-1]
    assert header["faults"][0]["call_id"] == "call-x1"
    assert result["recovery"]["entries"][0]["status"] == "applied"
    assert result["verdict"]["passed"] is True


# -- duplicate receipt --------------------------------------------------------


def test_same_receipt_delivered_twice_writes_once():
    env = PracticeRetailEnv.default()
    dispatcher = ToolDispatcher(env, env.tool_specs(), injector=FaultInjector())
    dispatcher.dispatch(ToolCall(id="d0", name="find_user",
                                arguments={"email": "mei.lin@example.com"}))
    env.apply_user_turn(
        UserTurn(text="yes", confirm={"action": "cancel", "order_id": "ord-A"}), event=10
    )

    call = ToolCall(id="d1", name="cancel_pending_order",
                    arguments={"order_id": "ord-A", "reason": "no longer needed"})
    first = dispatcher.dispatch(call)
    second = dispatcher.dispatch(call)

    assert first.ok is True and first.cached is False
    assert second.ok is True and second.cached is True
    assert env.orders["ord-A"].write_count == 1
    assert [entry["outcome"] for entry in dispatcher.log].count("cached_replay") == 1


# -- injector contract --------------------------------------------------------


def test_unknown_fault_mode_is_rejected():
    with pytest.raises(ValueError, match="fault mode"):
        FaultSpec.from_dict({"call_id": "x", "mode": "explode"})


def test_injector_only_touches_named_calls():
    injector = FaultInjector([FaultSpec(call_id="only-this", mode="drop_request")])
    other = ToolCall(id="other", name="list_orders", arguments={})
    assert injector.before(other, writes=False) is None
    assert injector.log == []


def _first_tool_payload(result, tool_name: str) -> dict:
    for message in result.history:
        if message.role == "tool" and message.name == tool_name:
            return json.loads(message.content or "{}")
    raise AssertionError(f"no tool result for {tool_name}")
