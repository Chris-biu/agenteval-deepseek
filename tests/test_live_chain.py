"""The live chain, exercised end to end against a local stub endpoint.

No paid call is made. The point is to show that a *ready* live config really
travels: config -> LiteLLM client -> HTTP -> agent -> tools -> official grader
-> trial record, with the upstream user simulator driving the conversation.
"""

from __future__ import annotations

import json

import pytest

from agenteval.config import load_config
from agenteval.eval.live_executor import LiveBlocked, LiveExecutor
from agenteval.eval.executors import make_executor
from agenteval.manifests import read_all
from agenteval.version import PROJECT_ROOT

from stub_llm import StubLLM

pytestmark = pytest.mark.skipif(
    not (PROJECT_ROOT / "vendor" / "tau2-bench").exists(),
    reason="upstream checkout absent",
)

SMOKE = read_all(PROJECT_ROOT / "manifests")["smoke"]["task_ids"]


def _live_config(tmp_path, base_url: str, *, cap: float | None = 1.0, profile: str = "live"):
    document = {
        "profile": profile,
        "seed": 42,
        "limits": {"max_turns": 30, "max_tool_calls": 60, "timeout_s": 30},
        "strategies": {"routing": False, "context": False, "validator": False},
        "models": {
            "agent": {
                "model": "openai/stub-agent",
                "api_key_env": "STUB_KEY",
                "base_url": base_url,
                "temperature": 0.0,
            },
            "user": {
                "model": "openai/stub-user",
                "api_key_env": "STUB_KEY",
                "base_url": base_url,
                "temperature": 0.0,
            },
        },
        "budget": {
            "currency": "CNY",
            "max_total": cap,
            "price_source": "stub endpoint: zero cost per token",
            "prices": {"input_per_1k": 0.001, "output_per_1k": 0.002},
        },
        "retry": {"max_attempts": 1, "model_retries": 0, "backoff_s": 0.0},
    }
    path = tmp_path / f"live-{profile}.json"
    path.write_text(json.dumps(document, indent=2), encoding="utf-8")
    return path


def _script_for(task_id: str) -> tuple[list[dict], str, list[str]]:
    """Tool calls, final line and user lines for a task, from its expected actions."""
    from agenteval.upstream.probe import get_task

    task = get_task(task_id)
    criteria = task.evaluation_criteria
    calls = [
        {"name": action.name, "arguments": dict(action.arguments)}
        for action in (criteria.actions or [])
        if getattr(action, "requestor", "assistant") == "assistant"
    ]
    communicated = ", ".join(criteria.communicate_info or [])
    final = f"All done. {communicated}".strip() if communicated else "All done."

    entities = []
    for action in criteria.actions or []:
        if action.name.startswith(
            ("cancel", "return", "exchange", "modify")
        ):
            entity = action.arguments.get("order_id") or action.arguments.get("user_id")
            if entity and entity not in entities:
                entities.append(entity)
    user_lines = ["Please help me with my order."]
    user_lines += [f"Yes, please proceed with {entity}." for entity in entities]
    user_lines.append("Thanks.")
    return calls, final, user_lines


# -- the readiness gate -------------------------------------------------------


def test_an_offline_profile_is_refused(tmp_path, monkeypatch):
    monkeypatch.setenv("STUB_KEY", "test")
    document = json.loads(
        (PROJECT_ROOT / "configs" / "offline.json").read_text(encoding="utf-8")
    )
    path = tmp_path / "offline.json"
    path.write_text(json.dumps(document, indent=2), encoding="utf-8")
    with pytest.raises(LiveBlocked) as excinfo:
        LiveExecutor(load_config(path))
    assert "profile=live" in str(excinfo.value)


def test_a_missing_credential_is_named(tmp_path, monkeypatch):
    monkeypatch.delenv("STUB_KEY", raising=False)
    path = _live_config(tmp_path, "http://127.0.0.1:9/v1")
    with pytest.raises(Exception) as excinfo:
        load_config(path)
    assert "STUB_KEY" in str(excinfo.value)


def test_make_executor_returns_a_live_executor_when_ready(tmp_path, monkeypatch):
    monkeypatch.setenv("STUB_KEY", "test")
    path = _live_config(tmp_path, "http://127.0.0.1:9/v1")
    executor = make_executor(load_config(path), "live")
    assert isinstance(executor, LiveExecutor)
    assert executor.agent_model.model == "openai/stub-agent"


# -- the chain ----------------------------------------------------------------


@pytest.fixture(scope="module")
def live_run():
    task_id = SMOKE[0]
    calls, final, user_lines = _script_for(task_id)
    import os

    with StubLLM(calls, final_message=final, user_lines=user_lines) as stub:
        os.environ["STUB_KEY"] = "test"
        try:
            import tempfile
            from pathlib import Path

            tmp = Path(tempfile.mkdtemp(prefix="agenteval-live-"))
            path = _live_config(tmp, stub.base_url)
            executor = LiveExecutor(load_config(path))
            outcome = executor(task_id, 1)
        finally:
            os.environ.pop("STUB_KEY", None)
        return task_id, outcome, stub


def test_the_agent_model_is_reached(live_run):
    _, _, stub = live_run
    assert stub.agent_calls > 0, "the agent endpoint was never called"
    agent_requests = [
        request
        for request in stub.requests
        if any(
            "customer service agent" in str(message.get("content") or "").lower()
            for message in request.get("messages", [])
            if message.get("role") == "system"
        )
    ]
    assert agent_requests
    assert any(request.get("tools") for request in agent_requests), "no tool catalogue was sent"


def test_the_user_simulator_is_reached(live_run):
    _, _, stub = live_run
    assert stub.user_calls > 0, "the user simulator endpoint was never called"


def test_tools_ran_and_the_grader_scored(live_run):
    task_id, outcome, _ = live_run
    assert outcome.status == "completed", outcome.error
    assert outcome.tool_calls > 0
    assert outcome.reward == 1.0, outcome.extra.get("reward_breakdown")
    assert outcome.success == 1
    assert outcome.termination == "user_stop"


def test_usage_and_the_online_flag_are_recorded(live_run):
    _, outcome, _ = live_run
    assert outcome.input_tokens and outcome.input_tokens > 0
    assert outcome.output_tokens and outcome.output_tokens > 0
    # with a price table in the config the cost is computed, not left unknown
    expected = round(
        outcome.input_tokens / 1000 * 0.001 + outcome.output_tokens / 1000 * 0.002, 6
    )
    assert outcome.cost == expected
    assert outcome.cost > 0
    assert outcome.extra["online_verified"] is True
    assert outcome.extra["leak_problems"] == []
    assert outcome.extra["agent_model"] == "openai/stub-agent"
    assert outcome.extra["user_model"] == "openai/stub-user"


def test_the_trace_carries_the_whole_conversation(live_run):
    _, outcome, _ = live_run
    roles = [event.get("role") for event in outcome.events]
    assert "user" in roles
    assert "assistant" in roles
    assert "tool" in roles
    tool_events = [event for event in outcome.events if event.get("role") == "tool"]
    assert tool_events and all(event.get("id") for event in tool_events)


# -- the batch path -----------------------------------------------------------


def test_a_batch_run_in_live_mode_records_online_verified(tmp_path, monkeypatch):
    from agenteval.eval.runner import RunPlan, run_plan
    from agenteval.eval.store import RunStore
    from agenteval.eval.runner import config_digest

    task_id = SMOKE[0]
    calls, final, user_lines = _script_for(task_id)
    with StubLLM(calls, final_message=final, user_lines=user_lines) as stub:
        monkeypatch.setenv("STUB_KEY", "test")
        path = _live_config(tmp_path, stub.base_url)
        config = load_config(path)
        plan = RunPlan(
            run_id="live-batch",
            arm="B",
            mode="live",
            task_ids=[task_id],
            trials=1,
            seed=42,
            config_digest=config_digest(path, "B", "live", "sha"),
            manifest="manifests/smoke.json",
            manifest_sha="sha",
            model=config.agent.model,
        )
        store = RunStore(tmp_path / "run")
        result = run_plan(plan, make_executor(config, "live"), store)
        assert result["ran"] == 1
        records, problems = store.read_records()
        assert problems == []
        record = records[0]
        assert record["status"] == "completed"
        assert record["online_verified"] is True
        assert record["model"] == "openai/stub-agent"
        assert record["reward"] == 1.0


def test_smoke_live_runs_through_the_cli(tmp_path):
    """The command the owner will run once credentials exist."""
    import os
    import subprocess
    import sys

    task_id = SMOKE[0]
    calls, final, user_lines = _script_for(task_id)
    with StubLLM(calls, final_message=final, user_lines=user_lines) as stub:
        path = _live_config(tmp_path, stub.base_url)
        env = dict(os.environ)
        env["STUB_KEY"] = "test"
        proc = subprocess.run(
            [
                sys.executable,
                "-m",
                "agenteval",
                "smoke",
                "--mode",
                "live",
                "--config",
                str(path),
                "--tasks",
                task_id,
                "--run-id",
                "live-smoke",
                "--out",
                str(tmp_path / "run"),
            ],
            cwd=PROJECT_ROOT,
            capture_output=True,
            text=True,
            timeout=300,
            env=env,
        )
        assert proc.returncode == 0, proc.stdout + proc.stderr
        assert "online_verified=True" in proc.stdout
        assert "reward=1.00" in proc.stdout
        record = json.loads(
            (tmp_path / "run" / f"task-{task_id}.json").read_text(encoding="utf-8")
        )
        assert record["online_verified"] is True
        assert record["status"] == "completed"
        assert record["input_tokens"] > 0


# -- resilience ---------------------------------------------------------------


def test_a_transient_provider_error_is_retried(tmp_path):
    from agenteval.agent.live import LiteLLMModel

    task_id = SMOKE[0]
    calls, final, _ = _script_for(task_id)
    with StubLLM(calls, final_message=final, fail_first=1) as stub:
        model = LiteLLMModel(
            model="openai/stub-agent",
            api_key="test",
            base_url=stub.base_url,
            max_retries=2,
            backoff_s=0.01,
        )
        turn = model.step([], "policy", [])
        assert turn is not None
        assert model.retries_used == 1
        assert stub.agent_calls == 1
        assert sum(1 for r in stub.requests if r.get("failed")) == 1


def test_retries_are_bounded_and_raise_model_error(tmp_path):
    from agenteval.agent.live import LiteLLMModel, ModelError

    with StubLLM([], final_message="x", fail_first=5) as stub:
        model = LiteLLMModel(
            model="openai/stub-agent",
            api_key="test",
            base_url=stub.base_url,
            max_retries=2,
            backoff_s=0.0,
        )
        with pytest.raises(ModelError):
            model.step([], "policy", [])
        assert model.retries_used == 2
        assert stub.fail_remaining == 2  # 3 attempts consumed 3 of 5 failures


# -- the checked-in live configuration ----------------------------------------


def test_the_checked_in_live_config_is_complete_apart_from_the_credential(monkeypatch):
    """configs/live.json must be valid the moment DEEPSEEK_API_KEY is exported."""
    path = PROJECT_ROOT / "configs" / "live.json"
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    with pytest.raises(Exception) as excinfo:
        load_config(path)
    message = str(excinfo.value)
    assert "DEEPSEEK_API_KEY" in message
    assert "budget" not in message, "no budget problem may remain in the live config"

    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-placeholder")
    config = load_config(path)
    assert config.is_live
    assert config.agent.model == "deepseek-flash"
    assert config.user.model == "deepseek-flash"
    assert config.budget.max_total == 50.0
    assert config.budget.prices.known
    assert config.budget.prices.cost(1000, 1000) == pytest.approx(0.002 + 0.008)


def test_the_five_live_arm_configs_resolve_their_switches(monkeypatch):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-placeholder")
    seen = {}
    for name in ("b", "r", "c", "v", "f"):
        config = load_config(PROJECT_ROOT / "configs" / "arms-live" / f"{name}.json")
        seen[name] = config.strategies.as_dict()
    assert seen["b"] == {"routing": False, "context": False, "validator": False}
    assert seen["r"] == {"routing": True, "context": False, "validator": False}
    assert seen["c"] == {"routing": False, "context": True, "validator": False}
    assert seen["v"] == {"routing": False, "context": False, "validator": True}
    assert seen["f"] == {"routing": True, "context": True, "validator": True}


def test_a_dotenv_file_is_picked_up_when_the_variable_is_unset(tmp_path, monkeypatch):
    """A .env in the project root is enough; an exported variable still wins."""
    import os
    import subprocess
    import sys

    env_file = PROJECT_ROOT / ".env"
    assert not env_file.exists(), "test would clobber a real .env"
    env_file.write_text("DEEPSEEK_API_KEY=sk-from-dotenv\n", encoding="utf-8")
    try:
        clean = {k: v for k, v in os.environ.items() if k != "DEEPSEEK_API_KEY"}
        proc = subprocess.run(
            [sys.executable, "-m", "agenteval", "doctor", "--config", "configs/live.json"],
            cwd=PROJECT_ROOT,
            capture_output=True,
            text=True,
            timeout=120,
            env=clean,
        )
        assert proc.returncode == 0, proc.stdout + proc.stderr
        assert "verdict        ok" in proc.stdout
        assert "sk-from-dotenv" not in proc.stdout
    finally:
        env_file.unlink(missing_ok=True)


# -- the checked-in live configuration ----------------------------------------


def test_the_checked_in_live_config_is_complete_apart_from_the_credential(monkeypatch):
    """configs/live.json must be valid the moment DEEPSEEK_API_KEY is exported."""
    path = PROJECT_ROOT / "configs" / "live.json"
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    with pytest.raises(Exception) as excinfo:
        load_config(path)
    message = str(excinfo.value)
    assert "DEEPSEEK_API_KEY" in message
    assert "budget" not in message, "no budget problem may remain in the live config"

    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-placeholder")
    config = load_config(path)
    assert config.is_live
    assert config.agent.model == "deepseek-flash"
    assert config.user.model == "deepseek-flash"
    assert config.budget.max_total == 50.0
    assert config.budget.prices.known
    assert config.budget.prices.cost(1000, 1000) == pytest.approx(0.002 + 0.008)


def test_the_five_live_arm_configs_resolve_their_switches(monkeypatch):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "sk-placeholder")
    seen = {}
    for name in ("b", "r", "c", "v", "f"):
        config = load_config(PROJECT_ROOT / "configs" / "arms-live" / f"{name}.json")
        seen[name] = config.strategies.as_dict()
    assert seen["b"] == {"routing": False, "context": False, "validator": False}
    assert seen["r"] == {"routing": True, "context": False, "validator": False}
    assert seen["c"] == {"routing": False, "context": True, "validator": False}
    assert seen["v"] == {"routing": False, "context": False, "validator": True}
    assert seen["f"] == {"routing": True, "context": True, "validator": True}


def test_a_dotenv_file_is_picked_up_when_the_variable_is_unset(tmp_path, monkeypatch):
    """A .env in the project root is enough; an exported variable still wins."""
    import os
    import subprocess
    import sys

    env_file = PROJECT_ROOT / ".env"
    assert not env_file.exists(), "test would clobber a real .env"
    env_file.write_text("DEEPSEEK_API_KEY=sk-from-dotenv\n", encoding="utf-8")
    try:
        clean = {k: v for k, v in os.environ.items() if k != "DEEPSEEK_API_KEY"}
        proc = subprocess.run(
            [sys.executable, "-m", "agenteval", "doctor", "--config", "configs/live.json"],
            cwd=PROJECT_ROOT,
            capture_output=True,
            text=True,
            timeout=120,
            env=clean,
        )
        assert proc.returncode == 0, proc.stdout + proc.stderr
        assert "verdict        ok" in proc.stdout
        assert "sk-from-dotenv" not in proc.stdout
    finally:
        env_file.unlink(missing_ok=True)
