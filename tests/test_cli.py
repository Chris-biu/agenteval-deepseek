"""CLI surface checks (M0.1)."""

from __future__ import annotations

import json
import subprocess
import sys

from agenteval.version import PROJECT_ROOT


def _run(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-m", "agenteval", *args],
        cwd=PROJECT_ROOT,
        capture_output=True,
        text=True,
        timeout=120,
    )


def test_doctor_json_is_machine_readable():
    proc = _run("doctor", "--json")
    assert proc.returncode == 0, proc.stderr
    payload = json.loads(proc.stdout)
    assert payload["report"]["config"]["profile"] == "offline"
    assert payload["report"]["config"]["valid"] is True
    assert payload["report"]["interpreter"]["package_in_project"] is True
    assert payload["errors"] == []


def test_doctor_rejects_live_example_without_credentials():
    proc = _run("doctor", "--config", "configs/live.example.json")
    assert proc.returncode == 1
    assert "verdict        failed" in proc.stdout
    assert "profile      <not loaded" in proc.stdout
    # one complaint per field, not one per check that reads the field
    assert proc.stdout.count("budget.max_total") == 1


def test_doctor_missing_config_is_readable():
    proc = _run("doctor", "--config", "configs/nope.json")
    assert proc.returncode == 1
    assert "file not found" in proc.stdout
