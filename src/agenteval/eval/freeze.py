"""Freeze record: everything a result depends on, in one file.

Written before the experiment matrix runs, so a later report can be checked
against what was frozen rather than against what the code happens to be now.
"""

from __future__ import annotations

import hashlib
import json
import subprocess
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ..config import load_config
from ..version import PROJECT_ROOT, UPSTREAM_COMMIT, __version__, source_hash
from .runner import config_digest

MANIFEST_DIR = PROJECT_ROOT / "manifests"
ARM_DIR = PROJECT_ROOT / "configs" / "arms"
ARM_NAMES = ("b", "r", "c", "v", "f")


def _sha256(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _git_head() -> str | None:
    try:
        output = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=PROJECT_ROOT,
            capture_output=True,
            text=True,
            timeout=30,
        )
        return output.stdout.strip() or None if output.returncode == 0 else None
    except Exception:
        return None


def build_freeze(
    arm_dir: Path | None = None,
    manifest_dir: Path | None = None,
    trials: int = 1,
) -> dict[str, Any]:
    arms_path = arm_dir or ARM_DIR
    manifests_path = manifest_dir or MANIFEST_DIR
    manifests = {}
    for name in ("dev", "smoke", "heldout"):
        path = manifests_path / f"{name}.json"
        document = json.loads(path.read_text(encoding="utf-8"))
        manifests[name] = {
            "path": str(path.relative_to(PROJECT_ROOT)),
            "count": document["count"],
            "sha256": _sha256(path),
            "task_ids": document["task_ids"],
        }

    arms = {}
    for name in ARM_NAMES:
        path = arms_path / f"{name}.json"
        config = load_config(path)
        arms[config.arm] = {
            "config": str(path.relative_to(PROJECT_ROOT)),
            "config_sha256": _sha256(path),
            "strategies": config.strategies.as_dict(),
            "routing": {"k": config.routing.k, "threshold": config.routing.threshold},
            "context": {"window": config.context.window},
            "digest_with_dev": config_digest(path, config.arm, "oracle", manifests["dev"]["sha256"]),
        }

    return {
        "kind": "agenteval.freeze",
        "created_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "agenteval_version": __version__,
        "source_hash": source_hash(),
        "git_head": _git_head(),
        "upstream_commit": UPSTREAM_COMMIT,
        "manifests": manifests,
        "arms": arms,
        "protocol": {
            "trials_per_task": trials,
            "seed": 42,
            "dev_tasks": manifests["dev"]["count"],
            "heldout_tasks": manifests["heldout"]["count"],
            "planned_first_round": len(arms) * manifests["heldout"]["count"] * trials,
            "heldout_sealed": True,
            "note": (
                "the held-out list stays sealed until a model is registered; the "
                "matrix below was produced on the dev list with the offline executors"
            ),
        },
    }


def write_freeze(path: str | Path | None = None, trials: int = 1) -> tuple[Path, dict[str, Any]]:
    data = build_freeze(trials=trials)
    target = Path(path) if path else MANIFEST_DIR / "FREEZE.json"
    if not target.is_absolute():
        target = PROJECT_ROOT / target
    target.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    return target, data
