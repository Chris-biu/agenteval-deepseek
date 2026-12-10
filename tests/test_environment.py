"""Environment facts that M0.1 must prove (interpreter, import path, upstream)."""

from __future__ import annotations

import subprocess
import sys

import pytest

from agenteval.version import (
    PROJECT_ROOT,
    UPSTREAM_COMMIT,
    UPSTREAM_TAG,
    interpreter_report,
    source_hash,
    upstream_status,
)


def test_python_is_supported():
    assert sys.version_info >= (3, 10), f"tau2-bench needs >=3.10, got {sys.version}"


def test_import_resolves_inside_this_project():
    report = interpreter_report()
    assert report["package_in_project"], (
        "agenteval resolved to "
        f"{report['package_file']}, which is outside {report['project_root']}"
    )
    assert str(report["package_file"]).endswith("agenteval\\__init__.py") or str(
        report["package_file"]
    ).endswith("agenteval/__init__.py")


def test_source_hash_is_stable_across_calls():
    first = source_hash()
    second = source_hash()
    assert first == second
    assert len(first) == 64


def test_upstream_checkout_matches_the_pin():
    status = upstream_status()
    if not status["present"]:
        pytest.skip("upstream checkout absent; M1.1 upstream verification stays pending")
    assert status["actual"] == UPSTREAM_COMMIT, (
        f"vendor/tau2-bench is at {status['actual']}, expected {UPSTREAM_TAG} "
        f"({UPSTREAM_COMMIT})"
    )


def test_upstream_pin_constant_is_a_full_sha():
    assert len(UPSTREAM_COMMIT) == 40
    assert all(c in "0123456789abcdef" for c in UPSTREAM_COMMIT)


def test_doctor_runs_without_any_api_key():
    env = {
        "PATH": "",
        "SYSTEMROOT": "C:\\Windows",
        "PYTHONPATH": str(PROJECT_ROOT / "src"),
    }
    proc = subprocess.run(
        [sys.executable, "-m", "agenteval", "doctor"],
        cwd=PROJECT_ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "verdict        ok" in proc.stdout
    assert "profile      offline" in proc.stdout


def test_module_entry_point_help():
    proc = subprocess.run(
        [sys.executable, "-m", "agenteval", "--help"],
        cwd=PROJECT_ROOT,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert proc.returncode == 0
    assert "doctor" in proc.stdout
