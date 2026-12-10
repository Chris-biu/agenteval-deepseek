#!/usr/bin/env python3
"""Create this project's environment from scratch.

Deliberately a Python script rather than a shell script: the project lives in a
directory whose name contains a space, and quoting that correctly differs
between PowerShell, cmd and bash. Running this file with any Python >= 3.10
gives the same result on all three.

Steps
  1. verify the interpreter is supported
  2. create ``.venv`` if absent
  3. install the pinned dependency set from ``requirements.lock``
  4. clone the upstream benchmark at the pinned commit if it is absent
  5. install upstream and this project editable into ``.venv``
  6. run ``python -m agenteval doctor``

Use ``--dry-run`` to print the plan without touching the disk.
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VENV = ROOT / ".venv"
VENDOR = ROOT / "vendor" / "tau2-bench"
LOCK = ROOT / "requirements.lock"
MIN_PYTHON = (3, 10)


def read_pin() -> tuple[str, str]:
    """Read tag and commit from src/agenteval/version.py without importing it."""
    text = (ROOT / "src" / "agenteval" / "version.py").read_text(encoding="utf-8")
    tag = re.search(r'UPSTREAM_TAG\s*=\s*"([^"]+)"', text)
    commit = re.search(r'UPSTREAM_COMMIT\s*=\s*"([^"]+)"', text)
    if not tag or not commit:
        raise SystemExit("could not read the upstream pin from version.py")
    return tag.group(1), commit.group(1)


def venv_python() -> Path:
    return VENV / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")


def run(cmd: list[str], dry: bool) -> None:
    printable = " ".join(str(part) for part in cmd)
    print(f"+ {printable}")
    if dry:
        return
    subprocess.run(cmd, check=True)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dry-run", action="store_true", help="print steps only")
    parser.add_argument(
        "--skip-upstream", action="store_true", help="offline work: no clone, no tau2"
    )
    args = parser.parse_args()
    dry = args.dry_run

    if sys.version_info < MIN_PYTHON:
        print(f"need Python >= {MIN_PYTHON[0]}.{MIN_PYTHON[1]}, got {sys.version.split()[0]}")
        return 2

    tag, commit = read_pin()
    print(f"project root : {ROOT}")
    print(f"interpreter  : {sys.executable} ({sys.version.split()[0]})")
    print(f"upstream pin : {tag} {commit}")

    if not LOCK.exists():
        print(f"missing {LOCK.name}; generate it with: pip freeze --exclude-editable")
        return 2

    if not VENV.exists():
        run([sys.executable, "-m", "venv", str(VENV)], dry)
    python = venv_python()

    run([str(python), "-m", "pip", "install", "--upgrade", "pip"], dry)
    run([str(python), "-m", "pip", "install", "-r", str(LOCK)], dry)

    if args.skip_upstream:
        print("skipping upstream checkout (--skip-upstream)")
    elif VENDOR.exists():
        print(f"upstream checkout present: {VENDOR} (verify with doctor)")
    else:
        run(
            [
                "git",
                "clone",
                "--branch",
                tag,
                "--single-branch",
                "https://github.com/sierra-research/tau2-bench.git",
                str(VENDOR),
            ],
            dry,
        )
        run(["git", "-C", str(VENDOR), "rev-parse", "HEAD"], dry)

    run([str(python), "-m", "pip", "install", "-e", str(ROOT)], dry)
    if not args.skip_upstream:
        run([str(python), "-m", "pip", "install", "-e", str(VENDOR)], dry)

    run([str(python), "-m", "pytest", "-q"], dry)
    run([str(python), "-m", "agenteval", "doctor"], dry)
    print("bootstrap complete")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
