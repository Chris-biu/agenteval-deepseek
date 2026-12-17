"""Credential hygiene: a secret value must never leave the environment."""

from __future__ import annotations

import json
import os
import subprocess
import sys

import pytest

from agenteval.config import load_config
from agenteval.version import PROJECT_ROOT

SECRET = "sk-test-9f8e7d6c5b4a3210-never-print-me"


def _live_config(tmp_path, **overrides):
    document = {
        "profile": "live",
        "seed": 42,
        "limits": {"max_turns": 10, "max_tool_calls": 20, "timeout_s": 30},
        "strategies": {"routing": False, "context": False, "validator": False},
        "models": {
            "agent": {
                "model": "openai/stub",
                "api_key_env": "SECRET_KEY",
                "base_url": "http://127.0.0.1:9/v1",
                "temperature": 0.0,
            },
            "user": {
                "model": "openai/stub",
                "api_key_env": "SECRET_KEY",
                "base_url": "http://127.0.0.1:9/v1",
                "temperature": 0.0,
            },
        },
        "budget": {
            "currency": "CNY",
            "max_total": 1.0,
            "price_source": "unit test",
            "prices": {"input_per_1k": 0.001, "output_per_1k": 0.002},
        },
    }
    document.update(overrides)
    path = tmp_path / "live.json"
    path.write_text(json.dumps(document), encoding="utf-8")
    return path


def test_the_secret_value_is_not_in_the_config_object(tmp_path, monkeypatch):
    monkeypatch.setenv("SECRET_KEY", SECRET)
    config = load_config(_live_config(tmp_path))
    assert SECRET not in json.dumps(config.summary(), default=str)
    assert SECRET not in repr(config)
    assert config.agent.readiness(dict(os.environ))["api_key_present"] is True


def test_doctor_prints_presence_not_the_value(tmp_path, monkeypatch):
    monkeypatch.setenv("SECRET_KEY", SECRET)
    env = dict(os.environ)
    env["SECRET_KEY"] = SECRET
    proc = subprocess.run(
        [sys.executable, "-m", "agenteval", "doctor", "--config", str(_live_config(tmp_path))],
        cwd=PROJECT_ROOT,
        capture_output=True,
        text=True,
        timeout=120,
        env=env,
    )
    assert SECRET not in proc.stdout
    assert SECRET not in proc.stderr
    assert "key_present=True" in proc.stdout or "ready=True" in proc.stdout


def test_a_rejected_config_does_not_echo_the_secret(tmp_path, monkeypatch):
    monkeypatch.setenv("SECRET_KEY", SECRET)
    broken = _live_config(tmp_path, budget={"currency": "CNY"})
    proc = subprocess.run(
        [sys.executable, "-m", "agenteval", "doctor", "--config", str(broken)],
        cwd=PROJECT_ROOT,
        capture_output=True,
        text=True,
        timeout=120,
        env={**os.environ, "SECRET_KEY": SECRET},
    )
    assert SECRET not in proc.stdout + proc.stderr
