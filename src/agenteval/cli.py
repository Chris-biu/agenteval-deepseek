"""Command line entry point.

Only ``doctor`` is implemented at M0.1. Later milestones add ``demo``,
``run``, ``resume``, ``replay``, ``report`` and ``compare``; each one is wired
in when its milestone lands so that no documented command is a stub.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Sequence

from . import __version__
from .config import DEFAULT_CONFIG_PATH, Config, load_config
from .demo import run_offline_demo
from .errors import AgentEvalError, ConfigError
from .version import (
    PROJECT_ROOT,
    interpreter_report,
    source_hash,
    upstream_status,
)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="agenteval",
        description="Evaluate a tool-calling agent on tau2-bench Retail.",
    )
    parser.add_argument("--version", action="version", version=f"agenteval {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    doctor = sub.add_parser(
        "doctor",
        help="check interpreter, upstream pin, source hash and config",
    )
    doctor.add_argument(
        "--config",
        default=str(DEFAULT_CONFIG_PATH),
        help="config file to validate (default: configs/offline.json)",
    )
    doctor.add_argument("--json", action="store_true", help="machine-readable output")

    demo = sub.add_parser(
        "demo",
        help="replay a scripted episode offline and write a trace",
    )
    demo.add_argument(
        "--offline",
        action="store_true",
        help="use the scripted model double (the only supported mode at M0.2)",
    )
    demo.add_argument(
        "--config",
        default=str(DEFAULT_CONFIG_PATH),
        help="config file; must be profile=offline (default: configs/offline.json)",
    )
    demo.add_argument(
        "--fixture",
        default=None,
        help="episode fixture (default: offline.script from the config)",
    )
    demo.add_argument("--out", default=None, help="output directory (default: runs/<run-id>)")
    demo.add_argument("--run-id", default=None, help="override the generated run id")
    demo.add_argument("--json", action="store_true", help="machine-readable summary")

    manifests = sub.add_parser(
        "manifests", help="build or verify the dev/smoke/heldout id lists"
    )
    manifests_sub = manifests.add_subparsers(dest="manifests_command", required=True)
    build = manifests_sub.add_parser("build", help="regenerate the three manifests")
    build.add_argument("--tasks", default=None, help="upstream retail tasks.json")
    build.add_argument("--out", default=None, help="output directory")
    build.add_argument("--seed", type=int, default=42)
    verify = manifests_sub.add_parser("verify", help="check the three manifests agree")
    verify.add_argument("--dir", default=None, help="directory holding the manifests")
    verify.add_argument("--tasks", default=None, help="upstream retail tasks.json")

    probe = sub.add_parser(
        "probe", help="resolve the five upstream entry points and check a reset"
    )
    probe.add_argument("--task-id", default=None, help="also reset this task twice")
    probe.add_argument("--json", action="store_true")

    smoke = sub.add_parser(
        "smoke", help="run tasks through the official orchestrator and grader"
    )
    smoke.add_argument("--mode", choices=("oracle", "silent", "live"), default="oracle")
    smoke.add_argument("--tasks", default=None, help="comma separated ids (default: smoke.json)")
    smoke.add_argument("--run-id", default=None)
    smoke.add_argument("--out", default=None)
    smoke.add_argument("--config", default=str(DEFAULT_CONFIG_PATH))
    smoke.add_argument("--json", action="store_true")
    return parser


def _collect_doctor(config_path: str) -> tuple[dict[str, Any], list[str], list[str]]:
    """Return (report, errors, warnings)."""
    errors: list[str] = []
    warnings: list[str] = []

    interp = interpreter_report()
    if not interp["package_in_project"]:
        errors.append(
            "agenteval is imported from outside this project: "
            f"{interp['package_file']} (project root {PROJECT_ROOT})"
        )

    upstream = upstream_status()
    if not upstream["present"]:
        warnings.append(
            "upstream checkout missing at vendor/tau2-bench; "
            "M1.1 stays pending until it is cloned at the pinned commit"
        )
    elif not upstream["match"]:
        errors.append(
            "upstream checkout is at "
            f"{upstream['actual']} but this project pins {upstream['expected']}"
        )

    config: Config | None = None
    try:
        config = load_config(config_path)
    except ConfigError as exc:
        errors.extend(exc.problems)

    report: dict[str, Any] = {
        "project": {
            "version": __version__,
            "root": str(PROJECT_ROOT),
            "source_hash": source_hash(),
        },
        "interpreter": interp,
        "upstream": upstream,
        "config": (
            {**config.summary(), "valid": True}
            if config
            else {"config_path": str(config_path), "valid": False}
        ),
        "models": config.model_readiness() if config else {},
    }
    return report, errors, warnings


def _print_doctor(report: dict[str, Any], errors: list[str], warnings: list[str]) -> None:
    project = report["project"]
    interp = report["interpreter"]
    upstream = report["upstream"]
    config = report["config"]

    print(f"agenteval {project['version']}  source {project['source_hash'][:12]}")
    print(f"project root   {project['root']}")
    print(f"python         {interp['python_version']}  {interp['executable']}")
    print(f"package        {interp['package_file']}")
    print(f"  in project   {'yes' if interp['package_in_project'] else 'NO'}")

    if not upstream["present"]:
        print(f"upstream       missing ({upstream['path']})")
    else:
        verdict = "match" if upstream["match"] else "MISMATCH"
        print(f"upstream       {upstream['actual']}  {verdict}")
        print(f"  pinned       {upstream['expected']} ({upstream['tag']})")

    print(f"config         {config.get('config_path')}")
    if not config.get("valid"):
        print("  profile      <not loaded: config is invalid, see errors below>")
        models = {}
    else:
        print(f"  profile      {config.get('profile')}")
        print(f"  arm          {config.get('arm')}  {config.get('strategies')}")
        limits = config.get("limits", {})
        if limits:
            print(
                "  limits       max_turns={max_turns} max_tool_calls={max_tool_calls} "
                "timeout_s={timeout_s}".format(**limits)
            )
        budget = config.get("budget", {})
        if budget:
            print(
                "  budget       {currency} cap={max_total} source={price_source}".format(
                    **budget
                )
            )
        models = report.get("models", {})
    for role in ("agent", "user"):
        spec = models.get(role)
        if not spec:
            continue
        print(
            f"  {role:<12} model={spec['model']} key_env={spec['api_key_env']} "
            f"key_present={spec['api_key_present']} ready={spec['ready']}"
        )

    for warning in warnings:
        print(f"warning: {warning}")
    for error in errors:
        print(f"error: {error}")
    print("verdict        " + ("ok" if not errors else "failed"))


def cmd_doctor(args: argparse.Namespace) -> int:
    report, errors, warnings = _collect_doctor(args.config)
    if args.json:
        print(json.dumps({"report": report, "errors": errors, "warnings": warnings}, indent=2))
    else:
        _print_doctor(report, errors, warnings)
    return 0 if not errors else 1


def cmd_demo(args: argparse.Namespace) -> int:
    if not args.offline:
        print(
            "demo currently supports --offline only; live episodes arrive with the "
            "batch runner (M2.1)",
            file=sys.stderr,
        )
        return 2
    config = load_config(args.config)
    outcome = run_offline_demo(
        config, fixture=args.fixture, out_dir=args.out, run_id=args.run_id
    )
    exit_code = 1 if outcome.passed is False else 0
    if args.json:
        print(json.dumps(outcome.summary(), indent=2, ensure_ascii=False))
        return exit_code

    result = outcome.result
    print(f"run            {outcome.run_id}")
    print(f"fixture        {outcome.fixture}  ({outcome.fixture_name})")
    print(f"profile        {config.profile}   arm {config.arm}")
    print("--- transcript " + "-" * 50)
    print(outcome.transcript)
    print("--- state " + "-" * 55)
    print(outcome.state_diff)

    if outcome.fault_log:
        print("--- injected faults " + "-" * 46)
        for entry in outcome.fault_log:
            print(
                "  {call_id} {mode}: executed={executed} committed={committed}".format(
                    **entry
                )
            )

    if outcome.recovery is not None:
        print("--- recovery " + "-" * 52)
        for entry in outcome.recovery.entries:
            observed = entry.observed_status or "unknown"
            print(
                f"  {entry.call_id} -> {entry.status} "
                f"(observed {observed} via {entry.evidence_call_id})"
            )
            if entry.note:
                print(f"    note: {entry.note}")

    if outcome.verdict is not None:
        print("--- verdict " + "-" * 53)
        print("  " + ("PASS" if outcome.verdict.passed else "FAIL"))
        for reason in outcome.verdict.reasons:
            print(f"    - {reason}")

    print("--- result " + "-" * 54)
    print(
        f"termination    {result.termination}   turns={result.turns} "
        f"tool_calls={result.tool_calls} writes={result.writes}"
    )
    for note in result.notes:
        print(f"note           {note}")
    print(f"trace          {outcome.trace_path}")
    print(f"summary        {outcome.run_dir / 'summary.json'}")
    return exit_code


def _retail_tasks_path(override: str | None) -> Path:
    if override:
        return Path(override)
    return PROJECT_ROOT / "vendor" / "tau2-bench" / "data" / "tau2" / "domains" / "retail" / "tasks.json"


def cmd_manifests(args: argparse.Namespace) -> int:
    from .manifests import build_all, read_all, verify_manifests

    tasks_path = _retail_tasks_path(getattr(args, "tasks", None))
    if args.manifests_command == "build":
        out = Path(args.out) if args.out else PROJECT_ROOT / "manifests"
        if not tasks_path.exists():
            print(f"error: task file not found: {tasks_path}", file=sys.stderr)
            return 2
        result = build_all(tasks_path, out, seed=args.seed)
        for name, info in result["files"].items():
            print(f"{name:<8} {info['count']:>3} ids  sha256 {info['sha256']}  {info['path']}")
        return 0

    directory = Path(args.dir) if args.dir else PROJECT_ROOT / "manifests"
    documents = read_all(directory)
    known = None
    if tasks_path.exists():
        from .manifests import load_task_refs

        known = [ref.task_id for ref in load_task_refs(tasks_path)]
    problems = verify_manifests(
        documents["dev"], documents["smoke"], documents["heldout"], known_ids=known
    )
    for name, document in documents.items():
        print(f"{name:<8} {document['count']:>3} ids  {document['task_ids']}")
    if problems:
        for problem in problems:
            print(f"error: {problem}")
        print("verdict        failed")
        return 1
    print("verdict        ok (no duplicates, smoke within dev, dev disjoint from heldout)")
    return 0


def cmd_probe(args: argparse.Namespace) -> int:
    from .upstream.probe import probe

    info = probe(task_id=args.task_id)
    if args.json:
        print(json.dumps(info, indent=2, default=str))
        return 0

    print(f"upstream       {info['upstream_commit']}")
    print("--- entry points " + "-" * 48)
    for entry in info["entry_points"]:
        print(f"  {entry['id']}: {entry['role']}")
        for symbol in entry["resolved"]:
            rel = Path(symbol["module_file"]).relative_to(PROJECT_ROOT) if symbol["module_file"] else "?"
            print(f"    {symbol['symbol']}  ({rel})")
    tools = info["policy_tools"]
    print("--- policy and tools " + "-" * 44)
    print(f"  policy chars {tools['policy_chars']}  tools {tools['tool_count']}  user tools {tools['user_tool_count']}")
    print(f"  {', '.join(tools['tool_names'])}")
    print("--- tasks " + "-" * 54)
    print(f"  {info['task_index']['count']} tasks  ids {info['task_index']['ids'][:5]} ...")
    print(f"  evaluation types {', '.join(info['evaluation_types'])}")
    if "reset" in info:
        reset = info["reset"]
        print("--- reset " + "-" * 54)
        print(f"  task {reset['task_id']}  first {reset['first']}")
        print(f"            second {reset['second']}  stable={reset['stable']}")
    return 0


def cmd_smoke(args: argparse.Namespace) -> int:
    from .eval.smoke import run_smoke
    from .manifests import read_all

    config = load_config(args.config)
    if args.tasks:
        task_ids = [item.strip() for item in args.tasks.split(",") if item.strip()]
    else:
        task_ids = read_all(PROJECT_ROOT / "manifests")["smoke"]["task_ids"]

    outcome = run_smoke(
        config, task_ids, mode=args.mode, run_id=args.run_id, out_dir=args.out
    )
    if args.json:
        print(json.dumps(outcome.summary(), indent=2, ensure_ascii=False))
        return 0

    print(f"run            {outcome.run_id}")
    print(f"mode           {outcome.mode}   online_verified={outcome.online_verified}")
    print("--- tasks " + "-" * 55)
    for record in outcome.records:
        breakdown = record["reward_info"].get("reward_breakdown") or {}
        parts = " ".join(f"{key}={value}" for key, value in breakdown.items())
        leak = "clean" if not record["leak_problems"] else record["leak_problems"]
        print(
            f"  task {record['task_id']:>3}  reward={record['reward']:.2f}  "
            f"term={record['termination']}  tools={record['tool_calls']}  "
            f"errors={record['tool_errors']}  leak={leak}  [{parts}]"
        )
    print(f"summary        {outcome.run_dir / 'summary.json'}")
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "doctor":
            return cmd_doctor(args)
        if args.command == "demo":
            return cmd_demo(args)
        if args.command == "manifests":
            return cmd_manifests(args)
        if args.command == "probe":
            return cmd_probe(args)
        if args.command == "smoke":
            return cmd_smoke(args)
    except AgentEvalError as exc:
        print(f"error[{exc.code}]: {exc}", file=sys.stderr)
        return 2
    parser.error(f"unknown command {args.command}")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
