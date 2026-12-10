"""M0.2: the offline demo writes a complete, parseable trace."""

from __future__ import annotations

import json
import subprocess
import sys

from agenteval.version import PROJECT_ROOT


def _demo(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-m", "agenteval", "demo", *args],
        cwd=PROJECT_ROOT,
        capture_output=True,
        text=True,
        timeout=180,
    )


def test_demo_writes_header_events_and_result(tmp_path):
    out = tmp_path / "run"
    proc = _demo("--offline", "--out", str(out), "--run-id", "test-demo")
    assert proc.returncode == 0, proc.stderr
    assert "termination    user_stop" in proc.stdout
    assert "writes=1" in proc.stdout

    records = [
        json.loads(line)
        for line in (out / "trace.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    header, events, result = records[0], records[1:-1], records[-1]

    assert header["kind"] == "header"
    assert header["run_id"] == "test-demo"
    assert header["arm"] == "B"
    assert header["upstream_commit"] == "f8de30c298689cbe0117d76a378e7315a17e5bd8"
    assert len(header["source_hash"]) == 64

    assert result["kind"] == "result"
    assert result["termination"] == "user_stop"
    assert result["writes"] == 1

    assert [record["event"] for record in events] == list(range(1, len(events) + 1))
    assert {record["role"] for record in events} == {"user", "assistant", "tool"}

    tool_records = [record for record in events if record["role"] == "tool"]
    assert all("tool_call_id" in record for record in tool_records)
    request_ids = {
        call["id"] for record in events for call in record.get("tool_calls", [])
    }
    assert {record["tool_call_id"] for record in tool_records} <= request_ids


def test_demo_also_writes_state_snapshots(tmp_path):
    out = tmp_path / "run"
    assert _demo("--offline", "--out", str(out)).returncode == 0

    before = json.loads((out / "state_before.json").read_text(encoding="utf-8"))
    after = json.loads((out / "state_after.json").read_text(encoding="utf-8"))
    summary = json.loads((out / "summary.json").read_text(encoding="utf-8"))

    assert before["orders"]["ord-B"]["status"] == "pending"
    assert after["orders"]["ord-B"]["status"] == "cancelled"
    assert after["orders"]["ord-A"] == before["orders"]["ord-A"]
    assert summary["termination"] == "user_stop"
    assert summary["writes"] == 1


def test_demo_refuses_a_live_config():
    proc = _demo("--offline", "--config", "configs/live.example.json")
    assert proc.returncode == 2
    assert "profile=live" in proc.stderr or "not set" in proc.stderr


def test_demo_requires_the_offline_flag():
    proc = _demo()
    assert proc.returncode == 2
    assert "offline" in proc.stderr


def test_demo_json_summary_is_machine_readable(tmp_path):
    proc = _demo("--offline", "--json", "--out", str(tmp_path / "run"))
    assert proc.returncode == 0, proc.stderr
    payload = json.loads(proc.stdout)
    assert payload["termination"] == "user_stop"
    assert payload["state_after"]["orders"]["ord-B"]["write_count"] == 1
    assert payload["fixture_name"] == "order_cancel"
