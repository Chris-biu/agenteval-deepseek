"""Command line entry point.

Only ``doctor`` is implemented at M0.1. Later milestones add ``demo``,
``run``, ``resume``, ``replay``, ``report`` and ``compare``; each one is wired
in when its milestone lands so that no documented command is a stub.
"""

from __future__ import annotations

import argparse
import json
import sys
from typing import Any, Sequence

from . import __version__
from .config import DEFAULT_CONFIG_PATH, Config, load_config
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


def main(argv: Sequence[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    try:
        if args.command == "doctor":
            return cmd_doctor(args)
    except AgentEvalError as exc:
        print(f"error[{exc.code}]: {exc}", file=sys.stderr)
        return 2
    parser.error(f"unknown command {args.command}")
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
