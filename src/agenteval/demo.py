"""Offline demo: replay a scripted episode and write a trace to disk.

This is the run a reader can reproduce without a model, a key or a network. It
uses the same driver, validation, dispatch and trace writer as a live run; only
the decision source is a script.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .agent.scripted import ScriptedModel, load_episode
from .config import Config, check_offline_script
from .env.practice import PRACTICE_POLICY, PracticeRetailEnv
from .errors import AgentEvalError
from .loop.driver import EpisodeLimits, EpisodeResult, run_episode
from .tracing.jsonl import TraceWriter
from .tracing.render import render_state_diff, render_transcript
from .version import PROJECT_ROOT, UPSTREAM_COMMIT, __version__, source_hash


class DemoError(AgentEvalError):
    code = "demo_failed"


@dataclass
class DemoOutcome:
    run_id: str
    run_dir: Path
    trace_path: Path
    fixture: str
    fixture_name: str
    result: EpisodeResult
    transcript: str
    state_diff: str

    def summary(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "run_dir": str(self.run_dir),
            "trace_path": str(self.trace_path),
            "fixture": self.fixture,
            "fixture_name": self.fixture_name,
            **self.result.summary(),
        }


def _run_id(prefix: str = "demo") -> str:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    return f"{prefix}-{stamp}"


def run_offline_demo(
    config: Config,
    fixture: str | Path | None = None,
    out_dir: str | Path | None = None,
    run_id: str | None = None,
) -> DemoOutcome:
    if not config.is_offline:
        raise DemoError(
            f"the offline demo needs profile=offline, config has profile={config.profile}"
        )

    fixture_path = Path(fixture) if fixture else check_offline_script(config)
    if not fixture_path.is_absolute():
        fixture_path = PROJECT_ROOT / fixture_path
    if not fixture_path.exists():
        raise DemoError(f"fixture not found: {fixture_path}")

    script = load_episode(fixture_path)
    env = PracticeRetailEnv.default()
    model = ScriptedModel.from_script(script)

    run = run_id or _run_id()
    run_dir = Path(out_dir) if out_dir else PROJECT_ROOT / "runs" / run
    if not run_dir.is_absolute():
        run_dir = PROJECT_ROOT / run_dir
    run_dir.mkdir(parents=True, exist_ok=True)
    trace_path = run_dir / "trace.jsonl"

    limits = EpisodeLimits.from_config(config.limits)
    fixture_label = (
        str(fixture_path.relative_to(PROJECT_ROOT))
        if fixture_path.is_relative_to(PROJECT_ROOT)
        else str(fixture_path)
    )
    meta = {
        "run_id": run,
        "arm": config.arm,
        "profile": config.profile,
        "fixture": fixture_label,
        "fixture_name": script.name,
        "policy_sha256": _sha_text(PRACTICE_POLICY),
        "agenteval_version": __version__,
        "source_hash": source_hash(),
        "upstream_commit": UPSTREAM_COMMIT,
        "limits": {"max_turns": limits.max_turns, "max_tool_calls": limits.max_tool_calls},
        "seed": config.seed,
    }

    with TraceWriter(trace_path, meta) as writer:
        result = run_episode(
            env=env,
            user_turns=script.user,
            model=model,
            limits=limits,
            policy=PRACTICE_POLICY,
            on_event=writer.event,
        )
        writer.result(result.summary())

    (run_dir / "state_before.json").write_text(
        json.dumps(result.state_before, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    (run_dir / "state_after.json").write_text(
        json.dumps(result.state_after, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    (run_dir / "summary.json").write_text(
        json.dumps(
            {
                **result.summary(),
                "fixture": meta["fixture"],
                "fixture_name": script.name,
                "dispatch_log": result.dispatch_log,
                "confirmation_history": env.ledger.history,
            },
            indent=2,
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )

    return DemoOutcome(
        run_id=run,
        run_dir=run_dir,
        trace_path=trace_path,
        fixture=fixture_label,
        fixture_name=script.name,
        result=result,
        transcript=render_transcript(result.history),
        state_diff=render_state_diff(result.state_before, result.state_after),
    )


def _sha_text(text: str) -> str:
    import hashlib

    return hashlib.sha256(text.encode("utf-8")).hexdigest()
