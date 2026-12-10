"""Config validation: profile separation and readable failures (M0.1)."""

from __future__ import annotations

import copy
import json
from pathlib import Path

import pytest

from agenteval.config import (
    DEFAULT_CONFIG_PATH,
    build_config,
    load_config,
)
from agenteval.errors import ConfigError
from agenteval.version import PROJECT_ROOT


def _offline_doc() -> dict:
    return {
        "profile": "offline",
        "seed": 7,
        "limits": {"max_turns": 12, "max_tool_calls": 20, "timeout_s": 5},
        "strategies": {"routing": False, "context": False, "validator": False},
        "models": {
            "agent": {"model": None, "api_key_env": "DEEPSEEK_API_KEY"},
            "user": {"model": None, "api_key_env": "DEEPSEEK_API_KEY"},
        },
        "budget": {"currency": "CNY", "max_total": None, "price_source": None},
        "offline": {"script": "fixtures/order_cancel.json"},
    }


def _live_doc() -> dict:
    doc = _offline_doc()
    doc.pop("offline")
    doc["profile"] = "live"
    doc["models"] = {
        "agent": {"model": "deepseek-chat", "api_key_env": "DEEPSEEK_API_KEY"},
        "user": {"model": "deepseek-chat", "api_key_env": "DEEPSEEK_API_KEY"},
    }
    doc["budget"] = {
        "currency": "CNY",
        "max_total": 20.0,
        "price_source": "provider pricing page 2026-12-10",
    }
    return doc


def test_offline_profile_needs_no_credentials():
    config = build_config(_offline_doc(), Path("cfg.json"), env={})
    assert config.is_offline and not config.is_live
    assert config.agent.model is None
    assert config.offline_script == PROJECT_ROOT / "fixtures" / "order_cancel.json"
    assert config.arm == "B"


def test_checked_in_offline_config_is_valid_without_api_key(monkeypatch):
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    config = load_config(DEFAULT_CONFIG_PATH)
    assert config.is_offline
    readiness = config.model_readiness(env={})
    assert readiness["agent"]["ready"] is False  # nothing to be ready for offline
    assert readiness["agent"]["api_key_present"] is False


def test_live_profile_requires_model_ids_and_names_each_gap():
    doc = _live_doc()
    doc["models"]["agent"]["model"] = None
    doc["models"]["user"]["model"] = None
    with pytest.raises(ConfigError) as excinfo:
        build_config(doc, Path("live.json"), env={"DEEPSEEK_API_KEY": "sk-test"})
    message = str(excinfo.value)
    assert "models.agent.model is required" in message
    assert "models.user.model is required" in message
    assert "hint:" in message
    assert excinfo.value.code == "config_invalid"


def test_live_profile_requires_exported_key_and_names_the_variable():
    with pytest.raises(ConfigError) as excinfo:
        build_config(_live_doc(), Path("live.json"), env={})
    message = str(excinfo.value)
    assert "DEEPSEEK_API_KEY is not set in the environment" in message


def test_live_profile_requires_registered_spend_cap():
    doc = _live_doc()
    doc["budget"] = {"currency": "CNY", "max_total": None, "price_source": None}
    with pytest.raises(ConfigError) as excinfo:
        build_config(doc, Path("live.json"), env={"DEEPSEEK_API_KEY": "sk-test"})
    message = str(excinfo.value)
    assert "budget.max_total is required" in message
    assert "budget.price_source is required" in message


def test_live_config_reports_all_problems_at_once():
    doc = _live_doc()
    doc["models"] = {}
    doc["budget"] = {}
    with pytest.raises(ConfigError) as excinfo:
        build_config(doc, Path("live.json"), env={})
    # 2 models x (model id + key var) + 1 unset key ... all listed together
    assert len(excinfo.value.problems) >= 4


def test_invalid_spend_cap_is_reported_once():
    doc = _live_doc()
    doc["budget"]["max_total"] = 0
    with pytest.raises(ConfigError) as excinfo:
        build_config(doc, Path("live.json"), env={"DEEPSEEK_API_KEY": "sk-test"})
    hits = [p for p in excinfo.value.problems if "max_total" in p]
    assert len(hits) == 1, hits


def test_secret_value_never_appears_in_error_text():
    doc = _live_doc()
    doc["budget"]["max_total"] = None
    with pytest.raises(ConfigError) as excinfo:
        build_config(doc, Path("live.json"), env={"DEEPSEEK_API_KEY": "sk-do-not-print"})
    assert "sk-do-not-print" not in str(excinfo.value)


def test_unknown_field_is_rejected_with_the_field_name():
    doc = _offline_doc()
    doc["strategies"]["routingg"] = True
    with pytest.raises(ConfigError) as excinfo:
        build_config(doc, Path("cfg.json"), env={})
    assert "strategies.routingg is not a known field" in str(excinfo.value)


def test_bad_scalar_types_are_rejected():
    doc = _offline_doc()
    doc["limits"]["max_turns"] = 0
    doc["seed"] = "42"
    with pytest.raises(ConfigError) as excinfo:
        build_config(doc, Path("cfg.json"), env={})
    message = str(excinfo.value)
    assert "limits.max_turns must be a positive integer" in message
    assert "seed must be an integer" in message


def test_offline_profile_requires_a_script():
    doc = _offline_doc()
    doc.pop("offline")
    with pytest.raises(ConfigError) as excinfo:
        build_config(doc, Path("cfg.json"), env={})
    assert "offline.script must point at the scripted-model fixture" in str(excinfo.value)


def test_missing_file_is_a_config_error_with_a_hint():
    with pytest.raises(ConfigError) as excinfo:
        load_config(PROJECT_ROOT / "configs" / "does-not-exist.json")
    assert "file not found" in str(excinfo.value)
    assert "offline.json" in str(excinfo.value)


def test_broken_json_points_at_the_line(tmp_path):
    broken = tmp_path / "broken.json"
    broken.write_text('{"profile": "offline",}', encoding="utf-8")
    with pytest.raises(ConfigError) as excinfo:
        load_config(broken)
    assert "not valid JSON" in str(excinfo.value)


@pytest.mark.parametrize(
    "flags,expected",
    [
        ((False, False, False), "B"),
        ((True, False, False), "R"),
        ((False, True, False), "C"),
        ((False, False, True), "V"),
        ((True, True, True), "F"),
        ((True, True, False), "X"),
    ],
)
def test_arm_labels(flags, expected):
    doc = _offline_doc()
    doc["strategies"] = dict(zip(("routing", "context", "validator"), flags))
    assert build_config(doc, Path("cfg.json"), env={}).arm == expected


def test_live_example_file_is_shape_valid_but_not_ready():
    """The checked-in example must parse as a live doc; it just is not ready."""
    path = PROJECT_ROOT / "configs" / "live.example.json"
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data["profile"] == "live"
    with pytest.raises(ConfigError) as excinfo:
        build_config(copy.deepcopy(data), path, env={})
    message = str(excinfo.value)
    assert "DEEPSEEK_API_KEY is not set" in message
    assert "budget.max_total" in message
