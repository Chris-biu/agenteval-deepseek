"""M1.1: the five upstream entry points resolve and a reset is repeatable."""

from __future__ import annotations

import pytest

from agenteval.manifests import read_all
from agenteval.version import PROJECT_ROOT, UPSTREAM_COMMIT, upstream_status

pytestmark = pytest.mark.skipif(
    not (PROJECT_ROOT / "vendor" / "tau2-bench").exists(),
    reason="upstream checkout absent",
)


@pytest.fixture(scope="module")
def probe_info():
    from agenteval.upstream.probe import probe

    return probe()


def test_checkout_is_at_the_pinned_commit():
    status = upstream_status()
    assert status["present"] and status["match"], status


def test_all_five_entry_points_resolve(probe_info):
    entries = {entry["id"]: entry for entry in probe_info["entry_points"]}
    assert set(entries) == {"retail_env", "policy_tools", "tasks", "agent_step", "grader"}
    for entry in entries.values():
        assert entry["resolved"], entry["id"]
        for symbol in entry["resolved"]:
            assert symbol["resolved"] is True
            assert symbol["module_file"], symbol["symbol"]
            assert PROJECT_ROOT in __import__("pathlib").Path(symbol["module_file"]).parents


def test_policy_and_tools_are_present(probe_info):
    info = probe_info["policy_tools"]
    assert info["policy_chars"] > 1000
    assert info["tool_count"] == 15
    assert "cancel_pending_order" in info["tool_names"]
    assert info["user_tool_count"] == 0
    assert info["policy_path"].endswith("policy.md")


def test_task_set_has_114_tasks_and_matches_the_manifests(probe_info):
    ids = set(probe_info["task_index"]["ids"])
    assert len(ids) == 114
    documents = read_all(PROJECT_ROOT / "manifests")
    for name in ("dev", "smoke", "heldout"):
        assert set(documents[name]["task_ids"]) <= ids


def test_reset_twice_gives_the_same_digest_for_a_smoke_task():
    from agenteval.upstream.probe import reset_digest

    smoke = read_all(PROJECT_ROOT / "manifests")["smoke"]["task_ids"]
    for task_id in smoke:
        result = reset_digest(task_id)
        assert result["stable"] is True, result
        assert len(result["first"]) == 64


def test_two_independent_environments_start_equal():
    from agenteval.upstream.probe import db_digest, get_task, reset_environment

    smoke = read_all(PROJECT_ROOT / "manifests")["smoke"]["task_ids"][0]
    task = get_task(smoke)
    first = db_digest(reset_environment(task))
    second = db_digest(reset_environment(task))
    assert first == second


def test_manifests_pin_the_same_upstream_commit(probe_info):
    documents = read_all(PROJECT_ROOT / "manifests")
    for name, document in documents.items():
        assert document["upstream_commit"] == UPSTREAM_COMMIT, name


def test_reset_restores_the_database_after_a_real_write():
    """All retail tasks start from the same pristine db, so prove the reset bites."""
    from agenteval.upstream.probe import reset_after_write

    smoke = read_all(PROJECT_ROOT / "manifests")["smoke"]["task_ids"][0]
    result = reset_after_write(smoke)
    assert result["write_changed_state"] is True, result
    assert result["reset_restored"] is True, result


def test_retail_tasks_carry_no_per_task_initial_state(probe_info):
    """Recorded because it changes how 'reset' should be read for this domain."""
    import json

    from agenteval.version import VENDOR_DIR

    tasks = json.loads(
        (VENDOR_DIR / "data" / "tau2" / "domains" / "retail" / "tasks.json").read_text(
            encoding="utf-8"
        )
    )
    for task in tasks:
        initial = task.get("initial_state") or {}
        assert not initial.get("initialization_data"), task["id"]
        assert not initial.get("initialization_actions"), task["id"]
        assert not initial.get("message_history"), task["id"]
