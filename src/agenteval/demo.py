"""Offline demo: replay a scripted episode and write a trace to disk.

This is the run a reader can reproduce without a model, a key or a network. It
uses the same driver, validation, dispatcher and trace writer as a live run;
only the decision source is a script.

When the fixture declares faults, the injector breaks the matching calls and the
episode has to cope. When it declares an expectation, the episode is graded and
the verdict is written next to the trace.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .agent.scripted import EpisodeScript, ScriptedModel, load_episode
from .config import Config, check_offline_script
from .env.practice import PRACTICE_POLICY, PracticeRetailEnv
from .errors import AgentEvalError
from .eval.grade import Expectation, Verdict, grade_episode
from .loop.dispatch import ToolDispatcher
from .loop.driver import EpisodeLimits, EpisodeResult, run_episode
from .loop.faults import FaultInjector
from .loop.recovery import RecoveryReport, recover_unknown_writes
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
    verdict: Verdict | None = None
    recovery: RecoveryReport | None = None
    fault_log: list[dict[str, Any]] = field(default_factory=list)

    @property
    def passed(self) -> bool | None:
        return None if self.verdict is None else self.verdict.passed

    def summary(self) -> dict[str, Any]:
        return {
            "run_id": self.run_id,
            "run_dir": str(self.run_dir),
            "trace_path": str(self.trace_path),
            "fixture": self.fixture,
            "fixture_name": self.fixture_name,
            **self.result.summary(),
            "faults": self.fault_log,
            "recovery": self.recovery.to_dict() if self.recovery else None,
            "verdict": self.verdict.to_dict() if self.verdict else None,
        }


def _run_id(prefix: str = "demo") -> str:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    return f"{prefix}-{stamp}"


def execute_script(
    config: Config, script: EpisodeScript
) -> tuple[PracticeRetailEnv, EpisodeResult, RecoveryReport | None, Verdict | None, FaultInjector]:
    """Run one fixture in memory: no files, no trace.

    Shared by the demo (which then writes everything to disk) and by the
    baseline analysis (which only needs the transcript and the verdict), so both
    interpret a fixture exactly the same way.
    """
    env = PracticeRetailEnv.default()
    model = ScriptedModel.from_script(script)
    injector = FaultInjector.from_fixture(script.faults)
    dispatcher = ToolDispatcher(env, env.tool_specs(), injector=injector)

    limits = EpisodeLimits.from_config(config.limits)
    if script.limits:
        limits = EpisodeLimits(
            max_turns=int(script.limits.get("max_turns", limits.max_turns)),
            max_tool_calls=int(script.limits.get("max_tool_calls", limits.max_tool_calls)),
        )

    result = run_episode(
        env=env,
        user_turns=script.user,
        model=model,
        limits=limits,
        policy=PRACTICE_POLICY,
        dispatcher=dispatcher,
    )
    recovery = (
        recover_unknown_writes(env, result.unknown_writes, call=dispatcher.dispatch)
        if result.unknown_writes
        else None
    )
    expectation = Expectation.from_dict(script.expect)
    verdict = (
        grade_episode(result, expectation, recovery=recovery)
        if expectation is not None
        else None
    )
    return env, result, recovery, verdict, injector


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

    script: EpisodeScript = load_episode(fixture_path)
    env, result, recovery, verdict, injector = execute_script(config, script)
    injector_log = injector.log

    run = run_id or _run_id()
    run_dir = Path(out_dir) if out_dir else PROJECT_ROOT / "runs" / run
    if not run_dir.is_absolute():
        run_dir = PROJECT_ROOT / run_dir
    run_dir.mkdir(parents=True, exist_ok=True)
    trace_path = run_dir / "trace.jsonl"

    limits = EpisodeLimits.from_config(config.limits)
    if script.limits:
        limits = EpisodeLimits(
            max_turns=int(script.limits.get("max_turns", limits.max_turns)),
            max_tool_calls=int(script.limits.get("max_tool_calls", limits.max_tool_calls)),
        )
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
        "faults": script.faults,
    }

    with TraceWriter(trace_path, meta) as writer:
        for message in result.history:
            writer.event(message)
        writer.result(
            {
                **result.summary(),
                "faults": injector_log,
                "recovery": recovery.to_dict() if recovery else None,
                "verdict": verdict.to_dict() if verdict else None,
            }
        )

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
                "fixture": fixture_label,
                "fixture_name": script.name,
                "dispatch_log": result.dispatch_log,
                "confirmation_history": env.ledger.history,
                "faults": injector_log,
                "recovery": recovery.to_dict() if recovery else None,
                "verdict": verdict.to_dict() if verdict else None,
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
        verdict=verdict,
        recovery=recovery,
        fault_log=injector_log,
    )


def _sha_text(text: str) -> str:
    import hashlib

    return hashlib.sha256(text.encode("utf-8")).hexdigest()
