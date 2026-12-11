"""M1.2: the adapter drives the official orchestrator and grader."""

from __future__ import annotations

import json

import pytest

from agenteval.agent.oracle import OracleModel, SilentModel
from agenteval.eval.official import leak_check, run_official_episode
from agenteval.eval.smoke import SmokeBlocked, run_smoke
from agenteval.manifests import read_all
from agenteval.messages import AssistantTurn, ToolCall
from agenteval.version import PROJECT_ROOT

pytestmark = pytest.mark.skipif(
    not (PROJECT_ROOT / "vendor" / "tau2-bench").exists(),
    reason="upstream checkout absent",
)

SMOKE_TASKS = read_all(PROJECT_ROOT / "manifests")["smoke"]["task_ids"]


@pytest.fixture(scope="module")
def oracle_run():
    task_id = SMOKE_TASKS[0]
    from agenteval.upstream.probe import get_task

    task = get_task(task_id)
    criteria = task.evaluation_criteria
    final = ", ".join(criteria.communicate_info or []) or "All done."
    model = OracleModel(list(criteria.actions or []), final_message=final)
    return task_id, run_official_episode(task_id, model, ["Thanks, that's all."])


def test_adapter_reaches_the_official_grader(oracle_run):
    task_id, run = oracle_run
    assert run.reward == 1.0, run.reward_info
    assert run.termination == "user_stop"
    assert run.tool_errors == 0
    assert run.tool_calls > 0
    assert run.upstream_commit == "f8de30c298689cbe0117d76a378e7315a17e5bd8"
    assert run.reward_info["reward_breakdown"] == {"DB": 1.0, "COMMUNICATE": 1.0}


def test_the_grader_discriminates(oracle_run):
    task_id, oracle = oracle_run
    silent = run_official_episode(task_id, SilentModel(), ["Thanks, that's all."])
    assert silent.reward == 0.0
    assert silent.tool_calls == 0
    assert oracle.reward > silent.reward


def test_tool_messages_pair_with_their_requests(oracle_run):
    _, run = oracle_run
    request_ids: set[str] = set()
    seen_results: list[str] = []
    for message in run.messages:
        for call in message.get("tool_calls") or []:
            request_ids.add(call["id"])
        if message.get("role") == "tool":
            seen_results.append(message["id"])
    assert seen_results, "no tool results in the trajectory"
    missing = [call_id for call_id in seen_results if call_id not in request_ids]
    assert missing == []


def test_visible_input_contains_no_grading_information(oracle_run):
    task_id, run = oracle_run
    assert leak_check(run, task_id) == []
    text = "\n".join(entry["text"] for entry in run.visible_inputs)
    assert "evaluation_criteria" not in text
    assert "reward" not in text.lower()
    assert text.strip() != ""


def test_leak_check_catches_a_planted_answer():
    from agenteval.eval.official import OfficialRun

    task_id = SMOKE_TASKS[0]
    from agenteval.upstream.probe import get_task

    action_name = get_task(task_id).evaluation_criteria.actions[0].name
    fake = OfficialRun(
        task_id=task_id,
        reward=1.0,
        reward_info={},
        termination="user_stop",
        steps=1,
        messages=[],
        visible_inputs=[
            {
                "step": 0,
                "text": f"please run {action_name}",
                "user_text": f"please run {action_name}",
                "tool_text": "",
            }
        ],
        tool_calls=0,
        tool_errors=0,
    )
    problems = leak_check(fake, task_id)
    assert any("expected action" in problem for problem in problems)


def test_a_tool_result_naming_a_tool_is_not_a_leak():
    """A refusal legitimately names the tool; that is not the answer."""
    from agenteval.eval.official import OfficialRun

    task_id = SMOKE_TASKS[0]
    from agenteval.upstream.probe import get_task

    action_name = get_task(task_id).evaluation_criteria.actions[0].name
    fake = OfficialRun(
        task_id=task_id,
        reward=0.0,
        reward_info={},
        termination="user_stop",
        steps=1,
        messages=[],
        visible_inputs=[
            {
                "step": 0,
                "text": f"{action_name} was not executed: missing confirmation",
                "user_text": "please help with my order",
                "tool_text": f"{action_name} was not executed",
            }
        ],
        tool_calls=0,
        tool_errors=0,
    )
    assert leak_check(fake, task_id) == []


def test_smoke_writes_one_record_per_task(tmp_path):
    from agenteval.config import load_config

    config = load_config(PROJECT_ROOT / "configs" / "offline.json")
    outcome = run_smoke(
        config, SMOKE_TASKS, mode="oracle", run_id="test-smoke", out_dir=tmp_path / "run"
    )
    assert outcome.online_verified is False
    assert len(outcome.records) == 3
    for task_id in SMOKE_TASKS:
        record = json.loads((tmp_path / "run" / f"task-{task_id}.json").read_text(encoding="utf-8"))
        assert record["mode"] == "oracle"
        assert record["online_verified"] is False
        assert record["leak_problems"] == []
        assert record["messages"]
    summary = json.loads((tmp_path / "run" / "summary.json").read_text(encoding="utf-8"))
    assert summary["online_verified"] is False
    assert len(summary["tasks"]) == 3


def test_live_mode_is_blocked_with_a_readable_reason(tmp_path):
    from agenteval.config import load_config

    config = load_config(PROJECT_ROOT / "configs" / "offline.json")
    with pytest.raises(SmokeBlocked) as excinfo:
        run_smoke(config, SMOKE_TASKS, mode="live", out_dir=tmp_path / "run")
    assert "profile=live" in str(excinfo.value)


def test_repeated_call_id_is_executed_twice_on_the_official_path():
    """Records a real property of upstream: it has no call-id cache.

    The orchestrator executes every tool call it is given. So duplicate
    protection cannot be assumed from the environment; the agent must not
    re-emit an id, and V is the boundary that refuses a repeated write.
    """
    task_id = SMOKE_TASKS[0]

    class DuplicateModel:
        name = "duplicate"

        def __init__(self) -> None:
            self.cursor = 0

        def step(self, visible_history, public_policy, tools) -> AssistantTurn:
            self.cursor += 1
            if self.cursor <= 2:
                return AssistantTurn(
                    tool_calls=(
                        ToolCall(
                            id="same-id",
                            name="get_order_details",
                            arguments={"order_id": "#W3792453"},
                        ),
                    )
                )
            return AssistantTurn(content="Done.")

    run = run_official_episode(task_id, DuplicateModel(), ["Thanks."])
    repeated = [
        message["id"] for message in run.messages if message.get("role") == "tool"
    ].count("same-id")
    assert repeated == 2, "upstream executed the same call id twice"
