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

    run = sub.add_parser("run", help="run every planned trial for one arm")
    run.add_argument("--config", default=str(DEFAULT_CONFIG_PATH))
    run.add_argument("--manifest", required=True)
    run.add_argument("--run-id", required=True)
    run.add_argument("--mode", required=True, choices=("oracle", "silent", "live"))
    run.add_argument("--trials", type=int, default=1)
    run.add_argument("--limit", type=int, default=None, help="stop after N new trials")
    run.add_argument("--out", default=None)

    resume = sub.add_parser("resume", help="finish the trials a run is missing")
    resume.add_argument("--run-id", required=True)
    resume.add_argument("--config", default=str(DEFAULT_CONFIG_PATH))
    resume.add_argument("--limit", type=int, default=None)
    resume.add_argument("--out", default=None)

    report = sub.add_parser("report", help="rebuild the report from raw records")
    report.add_argument("--run-id", required=True)
    report.add_argument("--out", default=None)
    report.add_argument("--write", default=None, help="also write markdown here")

    baseline = sub.add_parser(
        "baseline", help="attribute failures and write reports/baseline.md"
    )
    baseline.add_argument("--config", default=str(DEFAULT_CONFIG_PATH))
    baseline.add_argument("--out", default=None)
    baseline.add_argument("--arms", default="m2.1-dev-oracle,m2.1-dev-silent")

    validate = sub.add_parser(
        "validate", help="run the V scenarios with the validator off and on"
    )
    validate.add_argument("--task-id", default="31")
    validate.add_argument("--order-id", default="#W9373487")
    validate.add_argument("--config", default=str(DEFAULT_CONFIG_PATH))
    validate.add_argument("--out", default=None)
    validate.add_argument("--json", action="store_true")

    route = sub.add_parser(
        "route", help="measure R candidate recall and catalogue size on the dev set"
    )
    route.add_argument("--config", default=str(DEFAULT_CONFIG_PATH))
    route.add_argument("--manifest", default="manifests/dev.json")
    route.add_argument("--ks", default="4,6")
    route.add_argument("--out", default=None)
    route.add_argument("--json", action="store_true")

    ctx = sub.add_parser(
        "context", help="measure what C changes in the prompt, task by task"
    )
    ctx.add_argument("--config", default=str(DEFAULT_CONFIG_PATH))
    ctx.add_argument("--manifest", default="manifests/dev.json")
    ctx.add_argument("--window", type=int, default=4)
    ctx.add_argument("--out", default=None)
    ctx.add_argument("--json", action="store_true")

    freeze = sub.add_parser("freeze", help="write the freeze record for the matrix")
    freeze.add_argument("--trials", type=int, default=1)
    freeze.add_argument("--out", default=None)

    matrix = sub.add_parser("matrix", help="one row per arm plus pairings against B")
    matrix.add_argument("--prefix", default="m4.1-dev")
    matrix.add_argument("--arms", default="b,r,c,v,f")
    matrix.add_argument("--write", default=None)

    export = sub.add_parser("export", help="write the unified per-trial table")
    export.add_argument("--prefix", default="m4.1-dev")
    export.add_argument("--arms", default="b,r,c,v,f")
    export.add_argument("--out", default=None)

    compare = sub.add_parser("compare", help="paired comparison of two exports")
    compare.add_argument("--left", default="reports/comparison")
    compare.add_argument("--right", required=True)
    compare.add_argument("--out", default=None)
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


def _run_store(run_id: str, out: str | None) -> Any:
    from .eval.store import RunStore

    base = Path(out) if out else PROJECT_ROOT / "runs" / run_id
    return RunStore(base)


def _plan_for(args: argparse.Namespace, config: Any) -> Any:
    from .eval.runner import RunPlan, config_digest, now_utc
    from .manifests import load_manifest, sha256_file

    manifest_path = Path(args.manifest)
    if not manifest_path.is_absolute():
        manifest_path = PROJECT_ROOT / manifest_path
    document = load_manifest(manifest_path)
    manifest_sha = sha256_file(manifest_path)
    digest = config_digest(config.path, config.arm, args.mode, manifest_sha)
    return RunPlan(
        run_id=args.run_id,
        arm=config.arm,
        mode=args.mode,
        task_ids=list(document["task_ids"]),
        trials=int(getattr(args, "trials", 1) or 1),
        seed=config.seed,
        config_digest=digest,
        manifest=str(manifest_path.relative_to(PROJECT_ROOT)),
        manifest_sha=manifest_sha,
        budget_max=config.budget.max_total,
        currency=config.budget.currency,
        created_utc=now_utc(),
        model=config.agent.model,
        max_attempts=config.retry.max_attempts,
        backoff_s=config.retry.backoff_s,
    )


def cmd_run(args: argparse.Namespace) -> int:
    from .eval.executors import make_executor
    from .eval.runner import run_plan

    config = load_config(args.config)
    plan = _plan_for(args, config)
    store = _run_store(plan.run_id, args.out)

    if store.plan_path.exists():
        existing = store.load_plan()
        if existing.get("config_digest") != plan.config_digest:
            print(
                "error: this run id was created with a different config, manifest or "
                "arm. Use a new run id instead of overwriting a run.",
                file=sys.stderr,
            )
            return 2
        print(f"run            {plan.run_id} (existing plan reused)")

    executor = make_executor(config, plan.mode)
    result = run_plan(plan, executor, store, limit=args.limit)
    indexed, problems = store.rebuild_index()
    print(f"run            {plan.run_id}")
    print(f"arm/mode       {plan.arm} / {plan.mode}")
    print(f"planned        {result['planned']}")
    print(f"ran            {result['ran']} ({result['attempts']} attempt(s))")
    print(f"skipped        {result['skipped']} (already recorded or out of attempts)")
    if result.get("stopped"):
        print(f"stopped        {result['stopped']}")
    print(f"spent          {result['spent']:.4f} {result['currency']}")
    print(f"index          {indexed} records" + (f", {len(problems)} damaged" if problems else ""))
    print(f"records        {store.run_dir / 'trials'}")
    return 0


def cmd_resume(args: argparse.Namespace) -> int:
    from .eval.runner import RunPlan, config_digest, run_plan
    from .eval.executors import make_executor

    config = load_config(args.config)
    store = _run_store(args.run_id, args.out)
    plan = RunPlan.from_dict(store.load_plan())
    expected = config_digest(config.path, plan.arm, plan.mode, plan.manifest_sha)
    if expected != plan.config_digest:
        print(
            "error: config or manifest changed since this run started; refusing to mix "
            "records. Create a new run id.",
            file=sys.stderr,
        )
        return 2
    executor = make_executor(config, plan.mode)
    result = run_plan(plan, executor, store, limit=args.limit, skip_existing=True)
    indexed, problems = store.rebuild_index()
    print(f"run            {plan.run_id}")
    print(f"planned        {result['planned']}")
    print(f"ran            {result['ran']} ({result['attempts']} attempt(s))")
    print(f"skipped        {result['skipped']} (already recorded or out of attempts)")
    if result.get("stopped"):
        print(f"stopped        {result['stopped']}")
    print(f"index          {indexed} records" + (f", {len(problems)} damaged" if problems else ""))
    return 0


def cmd_report(args: argparse.Namespace) -> int:
    from .eval.report import build_report, render_markdown
    from .eval.runner import RunPlan

    store = _run_store(args.run_id, args.out)
    plan = RunPlan.from_dict(store.load_plan())
    report = build_report(store, plan)
    markdown = render_markdown(report)
    print(markdown)
    target = Path(args.write) if args.write else PROJECT_ROOT / "reports" / f"{plan.run_id}.md"
    if not target.is_absolute():
        target = PROJECT_ROOT / target
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(markdown, encoding="utf-8", newline="\n")
    print(f"written        {target}")
    return 0


def cmd_baseline(args: argparse.Namespace) -> int:
    from .eval.baseline import write_baseline

    config = load_config(args.config)
    arms = [item.strip() for item in (args.arms or "").split(",") if item.strip()]
    target, data = write_baseline(config, out=args.out)
    print(f"fixtures       {data['corpus_size']}  failures {data['failures']}")
    print("distribution   " + ", ".join(f"{k}={v}" for k, v in sorted(data["distribution"].items())))
    for hypothesis in data["hypotheses"]:
        print(
            f"  {hypothesis['module']}  covers={hypothesis['covers']}  status={hypothesis['status']}"
        )
    print(f"order          {' > '.join(data['order'])}")
    print(f"written        {target}")
    return 0


def cmd_validate(args: argparse.Namespace) -> int:
    from .agent.scripted import ScriptedModel
    from .eval.audit import audit_trajectory
    from .eval.official import run_official_episode
    from .eval.v_scenarios import build_scenarios
    from .strategies.validator import WriteValidator

    config = load_config(args.config)
    scenarios = build_scenarios(args.task_id, args.order_id)
    rows = []
    for scenario in scenarios:
        for validator_on in (False, True):
            model = ScriptedModel(scenario.steps, name=f"v-{scenario.name}")
            validator = WriteValidator() if validator_on else None
            run = run_official_episode(
                scenario.task_id,
                model,
                scenario.user_script,
                seed=config.seed,
                validator=validator,
                watch_order=scenario.order_id,
            )
            audit = audit_trajectory(run.messages)
            decisions = run.v_decisions
            rows.append(
                {
                    "scenario": scenario.name,
                    "validator": "on" if validator_on else "off",
                    "order_status_after": run.watched_status,
                    "write_allowed": (
                        all(decision["allowed"] for decision in decisions)
                        if decisions
                        else audit["writes_executed"] > 0
                    ),
                    "blocked": sum(1 for decision in decisions if not decision["allowed"]),
                    "missing": [
                        item
                        for decision in decisions
                        if not decision["allowed"]
                        for item in decision["missing"]
                    ],
                    "writes_executed": audit["writes_executed"],
                    "audit_violations": audit["violation_count"],
                    "official_reward": run.reward,
                    "termination": run.termination,
                    "expected_allowed": scenario.expect_allowed,
                }
            )

    if args.json:
        print(json.dumps({"rows": rows}, indent=2, ensure_ascii=False))
    else:
        print(f"task {args.task_id}  order {args.order_id}")
        print(
            f"{'scenario':<12}{'V':<5}{'order after':<16}{'writes':<8}"
            f"{'blocked':<9}{'audit viol.':<12}{'allowed?':<10}missing"
        )
        for row in rows:
            print(
                f"{row['scenario']:<12}{row['validator']:<5}"
                f"{str(row['order_status_after']):<16}{row['writes_executed']:<8}"
                f"{row['blocked']:<9}{row['audit_violations']:<12}"
                f"{str(row['write_allowed']):<10}{','.join(row['missing'])}"
            )

    target = Path(args.out) if args.out else PROJECT_ROOT / "evidence" / "v-validation.json"
    if not target.is_absolute():
        target = PROJECT_ROOT / target
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps({"rows": rows}, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"written        {target}")
    return 0


def cmd_route(args: argparse.Namespace) -> int:
    from .eval.routing_report import measure
    from .manifests import load_manifest

    config = load_config(args.config)
    manifest_path = Path(args.manifest)
    if not manifest_path.is_absolute():
        manifest_path = PROJECT_ROOT / manifest_path
    task_ids = load_manifest(manifest_path)["task_ids"]
    ks = [int(item) for item in args.ks.split(",") if item.strip()]
    results = measure(config, task_ids, ks)

    payload = {"tasks": len(task_ids), "results": [result.to_dict() for result in results]}
    if args.json:
        print(json.dumps(payload, indent=2, ensure_ascii=False))
    else:
        print(f"dev tasks {len(task_ids)}   tokenizer {results[0].tokenizer if results else '?'}")
        print(
            f"{'K':<4}{'steps':<8}{'recall':<9}{'hidden':<9}{'fallback':<10}"
            f"{'mean sel.':<11}{'tool tokens':<13}{'full tokens'}"
        )
        for result in results:
            print(
                f"{result.k:<4}{result.steps:<8}{result.recall:<9.3f}"
                f"{result.hidden_steps:<9}{result.fallback_rate:<10.3f}"
                f"{result.mean_selected:<11.1f}"
                f"{result.selected_tool_tokens / result.steps if result.steps else 0:<13.0f}"
                f"{result.full_tool_tokens}"
            )
        for result in results:
            misses = [
                f"{row['task_id']}({row['hidden_steps']}/{row['steps']})"
                for row in result.per_task
                if row["hidden_steps"]
            ]
            if misses:
                print(f"  K={result.k} tasks hiding a needed tool: {', '.join(misses)}")

    target = Path(args.out) if args.out else PROJECT_ROOT / "reports" / "routing.json"
    if not target.is_absolute():
        target = PROJECT_ROOT / target
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"written        {target}")
    return 0


def cmd_context(args: argparse.Namespace) -> int:
    from .eval.context_report import measure_context
    from .manifests import load_manifest

    config = load_config(args.config)
    manifest_path = Path(args.manifest)
    if not manifest_path.is_absolute():
        manifest_path = PROJECT_ROOT / manifest_path
    task_ids = load_manifest(manifest_path)["task_ids"]
    result = measure_context(config, task_ids, window=args.window)
    payload = result.to_dict()

    if args.json:
        print(json.dumps(payload, indent=2, ensure_ascii=False))
    else:
        print(f"dev tasks {len(task_ids)}   window {args.window} turns")
        print(f"{'task':<6}{'msgs':<7}{'baseline':<11}{'context':<11}{'delta':<9}ratio")
        for task in payload["tasks"]:
            print(
                f"{task['task_id']:<6}{task['messages']:<7}{task['baseline_tokens']:<11}"
                f"{task['context_tokens']:<11}{task['delta']:<+9}{task['ratio']}"
            )
        print(
            f"totals {payload['totals']['baseline']} -> {payload['totals']['context']} tokens "
            f"({payload['totals']['context'] / payload['totals']['baseline']:.3f}x)"
        )
        print(
            f"short tasks (<=18 msgs): n={payload['short']['count']} "
            f"mean delta {payload['short']['mean_delta']}"
        )
        print(
            f"long tasks (>18 msgs):  n={payload['long']['count']} "
            f"mean delta {payload['long']['mean_delta']}"
        )

    target = Path(args.out) if args.out else PROJECT_ROOT / "reports" / "context.json"
    if not target.is_absolute():
        target = PROJECT_ROOT / target
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"written        {target}")
    return 0


def cmd_freeze(args: argparse.Namespace) -> int:
    from .eval.freeze import write_freeze

    target, data = write_freeze(args.out, trials=args.trials)
    print(f"git head       {data['git_head']}")
    print(f"source hash    {data['source_hash'][:16]}")
    print(f"upstream       {data['upstream_commit'][:12]}")
    for name, manifest in data["manifests"].items():
        print(f"manifest {name:<8} {manifest['count']:>3} ids  {manifest['sha256'][:16]}")
    for arm, entry in data["arms"].items():
        print(f"arm {arm}  {entry['strategies']}  digest {entry['digest_with_dev'][:12]}")
    print(f"planned        {data['protocol']['planned_first_round']} trials (heldout)")
    print(f"written        {target}")
    return 0


def cmd_matrix(args: argparse.Namespace) -> int:
    from .eval.matrix import build_matrix, render_matrix

    arms = [item.strip() for item in args.arms.split(",") if item.strip()]
    run_ids = {arm.upper(): f"{args.prefix}-{arm}" for arm in arms}
    matrix = build_matrix(run_ids)
    markdown = render_matrix(matrix)
    print(markdown)
    target = Path(args.write) if args.write else PROJECT_ROOT / "reports" / f"{args.prefix}-matrix.md"
    if not target.is_absolute():
        target = PROJECT_ROOT / target
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(markdown, encoding="utf-8", newline="\n")
    print(f"written        {target}")
    return 0


def cmd_export(args: argparse.Namespace) -> int:
    from .eval.comparison import export_trials

    arms = [item.strip() for item in args.arms.split(",") if item.strip()]
    run_ids = {arm.upper(): f"{args.prefix}-{arm}" for arm in arms}
    out = Path(args.out) if args.out else PROJECT_ROOT / "reports" / "comparison"
    path = export_trials(run_ids, out)
    rows = sum(1 for _ in path.read_text(encoding="utf-8").splitlines()) - 1
    print(f"rows           {rows}")
    print(f"written        {path}")
    return 0


def cmd_compare(args: argparse.Namespace) -> int:
    from .eval.comparison import (
        check_conditions,
        compare_tables,
        load_trials,
        render_comparison,
    )

    left_dir = Path(args.left)
    right_dir = Path(args.right)
    if not left_dir.is_absolute():
        left_dir = PROJECT_ROOT / left_dir
    if not right_dir.is_absolute():
        right_dir = PROJECT_ROOT / right_dir

    problems: list[str] = []
    conditions = {}
    for label, directory in (("left", left_dir), ("right", right_dir)):
        summary_path = directory / "summary.json"
        if not summary_path.exists():
            problems.append(
                f"{label} summary.json is missing ({summary_path}); conditions cannot be verified"
            )
            conditions[label] = {}
            continue
        conditions[label] = json.loads(summary_path.read_text(encoding="utf-8")).get(
            "conditions", {}
        )

    if not problems:
        problems = check_conditions(conditions["left"], conditions["right"])

    result = compare_tables(load_trials(left_dir), load_trials(right_dir))
    markdown = render_comparison(result, left_dir.name, right_dir.name, problems)
    print(markdown)

    target = Path(args.out) if args.out else left_dir / "paired.md"
    if not target.is_absolute():
        target = PROJECT_ROOT / target
    target.write_text(markdown, encoding="utf-8", newline="\n")
    print(f"written        {target}")
    if problems:
        print("verdict        NOT COMPARABLE (exit 2)")
        return 2
    print("verdict        comparable")
    return 0


def _load_dotenv() -> None:
    """Pick up a project-root .env if present. Existing variables always win."""
    try:
        from dotenv import load_dotenv
    except Exception:  # pragma: no cover - optional dependency
        return
    candidate = PROJECT_ROOT / ".env"
    if candidate.exists():
        load_dotenv(candidate, override=False)


def main(argv: Sequence[str] | None = None) -> int:
    _load_dotenv()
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
        if args.command == "run":
            return cmd_run(args)
        if args.command == "resume":
            return cmd_resume(args)
        if args.command == "report":
            return cmd_report(args)
        if args.command == "baseline":
            return cmd_baseline(args)
        if args.command == "validate":
            return cmd_validate(args)
        if args.command == "route":
            return cmd_route(args)
        if args.command == "context":
            return cmd_context(args)
        if args.command == "freeze":
            return cmd_freeze(args)
        if args.command == "matrix":
            return cmd_matrix(args)
        if args.command == "export":
            return cmd_export(args)
        if args.command == "compare":
            return cmd_compare(args)
    except AgentEvalError as exc:
        print(f"error[{exc.code}]: {exc}", file=sys.stderr)
        return 2
    parser.error(f"unknown command {args.command}")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
