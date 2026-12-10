"""Version, upstream pin and source fingerprints.

The upstream commit is pinned here and in ``docs/UPSTREAM.md``. A checkout that
does not match is reported as a mismatch rather than silently accepted, because
tools, policy text and graders all move together with that commit.
"""

from __future__ import annotations

import hashlib
import sys
from pathlib import Path

__version__ = "0.1.0"

UPSTREAM_REPO = "https://github.com/sierra-research/tau2-bench.git"
UPSTREAM_TAG = "v0.2.0"
UPSTREAM_COMMIT = "f8de30c298689cbe0117d76a378e7315a17e5bd8"

#: Repository root: <root>/src/agenteval/version.py -> <root>
PROJECT_ROOT = Path(__file__).resolve().parents[2]
VENDOR_DIR = PROJECT_ROOT / "vendor" / "tau2-bench"


def read_git_head(repo: Path) -> str | None:
    """Return the commit a checkout points at, without invoking git.

    Handles a detached HEAD (what a tag clone produces) and a symbolic ref,
    including refs packed by ``git gc``.
    """
    git_dir = Path(repo) / ".git"
    if git_dir.is_file():  # worktree or submodule pointer
        text = git_dir.read_text(encoding="utf-8", errors="replace").strip()
        if text.startswith("gitdir:"):
            git_dir = (Path(repo) / text.split(":", 1)[1].strip()).resolve()
    head = git_dir / "HEAD"
    if not head.exists():
        return None
    content = head.read_text(encoding="utf-8", errors="replace").strip()
    if not content.startswith("ref:"):
        return content or None
    ref = content.split(":", 1)[1].strip()
    ref_file = git_dir / ref
    if ref_file.exists():
        return ref_file.read_text(encoding="utf-8", errors="replace").strip() or None
    packed = git_dir / "packed-refs"
    if packed.exists():
        for line in packed.read_text(encoding="utf-8", errors="replace").splitlines():
            line = line.strip()
            if not line or line.startswith("#"):
                continue
            parts = line.split()
            if len(parts) == 2 and parts[1] == ref:
                return parts[0]
    return None


def upstream_status(vendor_dir: Path | None = None) -> dict[str, object]:
    """Compare the local checkout against the pin."""
    path = Path(vendor_dir) if vendor_dir is not None else VENDOR_DIR
    present = path.exists()
    sha = read_git_head(path) if present else None
    return {
        "path": str(path),
        "present": present,
        "expected": UPSTREAM_COMMIT,
        "actual": sha,
        "match": sha == UPSTREAM_COMMIT,
        "tag": UPSTREAM_TAG,
    }


def source_hash(root: Path | None = None) -> str:
    """Stable fingerprint of this project's own source tree.

    Only ``src/agenteval/**/*.py`` and ``pyproject.toml`` are hashed, in sorted
    path order, so the value does not depend on mtimes or on the checkout
    location. Traces record this so a result can be tied to a code revision.
    """
    base = Path(root) if root is not None else PROJECT_ROOT
    files: list[Path] = sorted((base / "src" / "agenteval").rglob("*.py"))
    manifest = base / "pyproject.toml"
    if manifest.exists():
        files.append(manifest)
    digest = hashlib.sha256()
    for file in files:
        rel = file.relative_to(base).as_posix()
        digest.update(rel.encode("utf-8"))
        digest.update(b"\0")
        digest.update(file.read_bytes())
        digest.update(b"\0")
    return digest.hexdigest()


def interpreter_report() -> dict[str, object]:
    """Where this process's imports actually come from."""
    import agenteval

    pkg = Path(agenteval.__file__).resolve()
    return {
        "executable": sys.executable,
        "python_version": ".".join(str(p) for p in sys.version_info[:3]),
        "package_file": str(pkg),
        "package_in_project": PROJECT_ROOT in pkg.parents,
        "project_root": str(PROJECT_ROOT),
    }
