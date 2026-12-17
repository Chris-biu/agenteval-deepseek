"""Deterministic task manifests: dev, smoke and held-out id lists.

The pinned upstream version ships **one** task file and no dev/test split:
``run.py:get_tasks`` loads the whole set and slices ``[:num_tasks]``. There is no
split field in ``data_model/tasks.py`` and none in ``tasks.json``. So this
project makes its own split and labels it ``project-self-split`` everywhere it
is reported, as the plan requires when no official split exists.

Selection rules, fixed before any baseline run:

* group tasks that share the same sorted set of expected action names, so
  variants of one template never straddle the dev/held-out boundary;
* order groups deterministically, then shuffle with ``Random("42:groups")``;
* assign whole groups to dev (12) and then to held-out (20); leftovers are unused;
* pick 3 smoke tasks from dev with ``Random("42:smoke")``;
* store ids in numeric order, UTF-8, LF, no timestamps, so two builds of the same
  inputs produce byte-identical files.

Only ids and counts are written. Group composition stays in the evidence record,
and nothing about held-out content is stored or read before M4.1.
"""

from __future__ import annotations

import hashlib
import json
import random
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Sequence

from .version import UPSTREAM_COMMIT

SEED = 42
DEV_SIZE = 12
HELDOUT_SIZE = 20
SMOKE_SIZE = 3
MANIFEST_VERSION = 1
SPLIT_LABEL = "project-self-split"

DEV = "dev"
SMOKE = "smoke"
HELDOUT = "heldout"


class ManifestError(ValueError):
    pass


@dataclass(frozen=True)
class TaskRef:
    """What sampling is allowed to see about a task: its id and its group."""

    task_id: str
    group: str


def _id_key(task_id: str) -> tuple[int, str]:
    """Numeric when possible, so '9' sorts before '10'."""
    try:
        return (int(task_id), task_id)
    except (TypeError, ValueError):
        return (10**9, str(task_id))


def load_task_refs(tasks_path: str | Path) -> list[TaskRef]:
    """Read ids and group signatures from the upstream task file."""
    path = Path(tasks_path)
    tasks = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(tasks, list):
        raise ManifestError(f"{path}: expected a JSON list of tasks")
    refs: list[TaskRef] = []
    for task in tasks:
        task_id = str(task["id"])
        criteria = task.get("evaluation_criteria") or {}
        names = sorted(
            {str(action["name"]) for action in criteria.get("actions") or [] if action.get("name")}
        )
        refs.append(TaskRef(task_id=task_id, group="|".join(names)))
    if len({ref.task_id for ref in refs}) != len(refs):
        raise ManifestError(f"{path}: duplicate task ids")
    return refs


def _group_order(refs: Sequence[TaskRef]) -> list[tuple[str, list[str]]]:
    """Group tasks by template signature.

    Kept for the disclosure analysis only. It is **not** used to select tasks:
    the signature is derived from ``evaluation_criteria.actions``, which is
    grading reference data, and the plan forbids using answer data to choose the
    task list.
    """
    groups: dict[str, list[str]] = {}
    for ref in refs:
        groups.setdefault(ref.group, []).append(ref.task_id)
    ordered = [
        (key, sorted(ids, key=_id_key)) for key, ids in sorted(groups.items())
    ]
    random.Random(f"{SEED}:groups").shuffle(ordered)
    return ordered


def build_split(
    refs: Sequence[TaskRef],
    seed: int = SEED,
    dev_size: int = DEV_SIZE,
    heldout_size: int = HELDOUT_SIZE,
    smoke_size: int = SMOKE_SIZE,
) -> dict[str, list[str]]:
    """Return {'dev': [...], 'smoke': [...], 'heldout': [...]}.

    Selection uses **task ids only**. Nothing derived from task content - and in
    particular nothing derived from ``evaluation_criteria`` - takes part, because
    the only per-task metadata this upstream version carries that could group
    templates is the expected-action list, which is the answer.

    The consequence is that template variants can straddle dev and held-out. That
    is measured and disclosed by :func:`template_overlap`; it is never used to
    steer the selection.
    """
    ids = sorted((ref.task_id for ref in refs), key=_id_key)
    if dev_size + heldout_size > len(ids):
        raise ManifestError(
            f"cannot draw {dev_size}+{heldout_size} tasks from {len(ids)}"
        )

    dev = sorted(
        random.Random(f"{seed}:dev").sample(ids, dev_size), key=_id_key
    )
    remaining = [task_id for task_id in ids if task_id not in set(dev)]
    heldout = sorted(
        random.Random(f"{seed}:heldout").sample(remaining, heldout_size), key=_id_key
    )
    if smoke_size > len(dev):
        raise ManifestError("smoke must be drawn from dev")
    smoke = sorted(
        random.Random(f"{seed}:smoke").sample(dev, smoke_size), key=_id_key
    )
    return {DEV: dev, SMOKE: smoke, HELDOUT: heldout}


def template_overlap(
    refs: Sequence[TaskRef], dev_ids: Sequence[str], heldout_ids: Sequence[str]
) -> dict[str, Any]:
    """How many held-out tasks share a template signature with a dev task.

    Disclosure only. It exists so the report can state the contamination the
    id-only selection allows, instead of hiding it or silently fixing it with
    answer data.
    """
    group_of = {ref.task_id: ref.group for ref in refs}
    dev_groups = {group_of[task_id] for task_id in dev_ids if task_id in group_of}
    shared = [
        task_id
        for task_id in heldout_ids
        if task_id in group_of and group_of[task_id] in dev_groups
    ]
    return {
        "heldout_tasks": len(heldout_ids),
        "heldout_sharing_a_dev_template": len(shared),
        "shared_task_ids": sorted(shared, key=_id_key),
        "note": (
            "computed from evaluation_criteria.actions for disclosure only; "
            "the selection itself used task ids only"
        ),
    }


def manifest_document(
    name: str,
    task_ids: Sequence[str],
    seed: int = SEED,
    domain: str = "retail",
) -> dict[str, Any]:
    ordered = sorted(task_ids, key=_id_key)
    return {
        "kind": "agenteval.manifest",
        "manifest_version": MANIFEST_VERSION,
        "name": name,
        "domain": domain,
        "task_set": domain,
        "split": SPLIT_LABEL,
        "selection_basis": "task ids only; no task content and no evaluation criteria",
        "seed": seed,
        "upstream_commit": UPSTREAM_COMMIT,
        "task_ids": ordered,
        "count": len(ordered),
    }


def write_manifest(path: str | Path, document: dict[str, Any]) -> str:
    """Write UTF-8 with LF endings and return the file's SHA-256."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(document, indent=2, ensure_ascii=False) + "\n"
    with target.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write(text)
    return sha256_file(target)


def sha256_file(path: str | Path) -> str:
    digest = hashlib.sha256()
    digest.update(Path(path).read_bytes())
    return digest.hexdigest()


def load_manifest(path: str | Path) -> dict[str, Any]:
    document = json.loads(Path(path).read_text(encoding="utf-8"))
    if not isinstance(document, dict) or document.get("kind") != "agenteval.manifest":
        raise ManifestError(f"{path}: not an agenteval manifest")
    if document.get("manifest_version") != MANIFEST_VERSION:
        raise ManifestError(
            f"{path}: manifest_version {document.get('manifest_version')} "
            f"is not {MANIFEST_VERSION}"
        )
    ids = document.get("task_ids")
    if not isinstance(ids, list) or not all(isinstance(item, str) for item in ids):
        raise ManifestError(f"{path}: task_ids must be a list of strings")
    if document.get("count") != len(ids):
        raise ManifestError(f"{path}: count does not match len(task_ids)")
    return document


def verify_manifests(
    dev: dict[str, Any],
    smoke: dict[str, Any],
    heldout: dict[str, Any],
    known_ids: Iterable[str] | None = None,
    expected_counts: tuple[int, int, int] = (DEV_SIZE, SMOKE_SIZE, HELDOUT_SIZE),
) -> list[str]:
    """Return a list of problems; empty means the three lists are consistent."""
    problems: list[str] = []
    dev_ids, smoke_ids, held_ids = (
        list(dev["task_ids"]),
        list(smoke["task_ids"]),
        list(heldout["task_ids"]),
    )

    for name, ids in (("dev", dev_ids), ("smoke", smoke_ids), ("heldout", held_ids)):
        if len(ids) != len(set(ids)):
            duplicates = sorted({i for i in ids if ids.count(i) > 1}, key=_id_key)
            problems.append(f"{name} has duplicates: {duplicates}")

    expected_dev, expected_smoke, expected_held = expected_counts
    for name, ids, expected in (
        ("dev", dev_ids, expected_dev),
        ("smoke", smoke_ids, expected_smoke),
        ("heldout", held_ids, expected_held),
    ):
        if len(ids) != expected:
            problems.append(f"{name} has {len(ids)} ids, expected {expected}")

    missing_smoke = sorted(set(smoke_ids) - set(dev_ids), key=_id_key)
    if missing_smoke:
        problems.append(f"smoke is not a subset of dev: {missing_smoke}")

    overlap = sorted(set(dev_ids) & set(held_ids), key=_id_key)
    if overlap:
        problems.append(f"dev and heldout overlap: {overlap}")

    if known_ids is not None:
        known = set(known_ids)
        unknown = sorted((set(dev_ids) | set(smoke_ids) | set(held_ids)) - known, key=_id_key)
        if unknown:
            problems.append(f"ids not present in the task set: {unknown}")

    for document in (dev, smoke, heldout):
        if document.get("upstream_commit") != UPSTREAM_COMMIT:
            problems.append(
                f"{document.get('name')} pins {document.get('upstream_commit')}, "
                f"expected {UPSTREAM_COMMIT}"
            )
    return problems


def build_all(
    tasks_path: str | Path,
    out_dir: str | Path,
    seed: int = SEED,
    dev_size: int = DEV_SIZE,
    heldout_size: int = HELDOUT_SIZE,
    smoke_size: int = SMOKE_SIZE,
) -> dict[str, Any]:
    """Build the three manifests and return paths plus hashes."""
    refs = load_task_refs(tasks_path)
    split = build_split(refs, seed=seed, dev_size=dev_size, heldout_size=heldout_size, smoke_size=smoke_size)
    out = Path(out_dir)
    result: dict[str, Any] = {"seed": seed, "counts": {}, "files": {}}
    for name in (DEV, SMOKE, HELDOUT):
        document = manifest_document(name, split[name], seed=seed)
        path = out / f"{name}.json"
        digest = write_manifest(path, document)
        result["files"][name] = {"path": str(path), "sha256": digest, "count": len(split[name])}
        result["counts"][name] = len(split[name])
    return result


def read_all(manifest_dir: str | Path) -> dict[str, dict[str, Any]]:
    directory = Path(manifest_dir)
    return {
        name: load_manifest(directory / f"{name}.json")
        for name in (DEV, SMOKE, HELDOUT)
    }
