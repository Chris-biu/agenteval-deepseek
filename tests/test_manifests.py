"""M1.1: the three id lists are deterministic, disjoint and verifiable."""

from __future__ import annotations

import json

import pytest

from agenteval.manifests import (
    DEV_SIZE,
    HELDOUT_SIZE,
    SEED,
    SMOKE_SIZE,
    ManifestError,
    build_all,
    build_split,
    load_manifest,
    load_task_refs,
    manifest_document,
    read_all,
    sha256_file,
    verify_manifests,
    write_manifest,
)
from agenteval.version import PROJECT_ROOT, UPSTREAM_COMMIT

TASKS = PROJECT_ROOT / "vendor" / "tau2-bench" / "data" / "tau2" / "domains" / "retail" / "tasks.json"

pytestmark = pytest.mark.skipif(not TASKS.exists(), reason="upstream task file absent")


@pytest.fixture(scope="module")
def refs():
    return load_task_refs(TASKS)


def test_counts_are_the_documented_defaults(refs):
    split = build_split(refs)
    assert len(split["dev"]) == DEV_SIZE == 12
    assert len(split["smoke"]) == SMOKE_SIZE == 3
    assert len(split["heldout"]) == HELDOUT_SIZE == 20


def test_split_is_deterministic(refs):
    assert build_split(refs) == build_split(refs)


def test_no_duplicates_and_no_overlap(refs):
    split = build_split(refs)
    for name in ("dev", "smoke", "heldout"):
        assert len(split[name]) == len(set(split[name]))
    assert set(split["smoke"]) <= set(split["dev"])
    assert not (set(split["dev"]) & set(split["heldout"]))


def test_selection_uses_ids_only(refs):
    """No task content, and specifically no evaluation criteria, steers the split."""
    from agenteval.manifests import build_split

    # the same ids in a different input order must give the same split
    shuffled = list(reversed(refs))
    assert build_split(refs) == build_split(shuffled)

    # a task's group signature cannot change the result: only its id matters
    stripped = [type(ref)(task_id=ref.task_id, group="") for ref in refs]
    assert build_split(stripped) == build_split(refs)


def test_template_overlap_is_measured_for_disclosure(refs):
    """The id-only basis can split a template; the split must disclose that."""
    from agenteval.manifests import build_split, template_overlap

    split = build_split(refs)
    overlap = template_overlap(refs, split["dev"], split["heldout"])
    assert overlap["heldout_tasks"] == 20
    assert 0 <= overlap["heldout_sharing_a_dev_template"] <= 20
    assert "disclosure only" in overlap["note"]
    assert set(overlap["shared_task_ids"]) <= set(split["heldout"])


def test_ids_are_stored_in_numeric_order(refs):
    split = build_split(refs)
    for name in ("dev", "smoke", "heldout"):
        values = [int(item) for item in split[name]]
        assert values == sorted(values)


def test_writing_twice_produces_the_same_bytes(tmp_path, refs):
    split = build_split(refs)
    document = manifest_document("dev", split["dev"])
    first = tmp_path / "a.json"
    second = tmp_path / "b.json"
    hash_a = write_manifest(first, document)
    hash_b = write_manifest(second, document)
    assert hash_a == hash_b
    assert first.read_bytes() == second.read_bytes()
    assert hash_a == sha256_file(first)


def test_written_manifest_round_trips(tmp_path, refs):
    split = build_split(refs)
    path = tmp_path / "dev.json"
    write_manifest(path, manifest_document("dev", split["dev"]))
    document = load_manifest(path)
    assert document["task_ids"] == split["dev"]
    assert document["count"] == 12
    assert document["seed"] == SEED
    assert document["split"] == "project-self-split"
    assert document["upstream_commit"] == UPSTREAM_COMMIT


def test_manifest_is_utf8_with_lf_and_no_timestamp(tmp_path, refs):
    path = tmp_path / "dev.json"
    write_manifest(path, manifest_document("dev", build_split(refs)["dev"]))
    raw = path.read_bytes()
    assert b"\r\n" not in raw
    assert raw.endswith(b"\n")
    assert b"created" not in raw


def test_verify_accepts_the_real_manifests():
    documents = read_all(PROJECT_ROOT / "manifests")
    known = [ref.task_id for ref in load_task_refs(TASKS)]
    assert verify_manifests(documents["dev"], documents["smoke"], documents["heldout"], known) == []


def test_verify_catches_a_duplicate():
    dev = {"name": "dev", "upstream_commit": UPSTREAM_COMMIT, "task_ids": [str(i) for i in range(12)]}
    dev["task_ids"][-1] = "0"
    smoke = {"name": "smoke", "upstream_commit": UPSTREAM_COMMIT, "task_ids": ["0", "1", "2"]}
    held = {"name": "heldout", "upstream_commit": UPSTREAM_COMMIT, "task_ids": [str(i) for i in range(100, 120)]}
    problems = verify_manifests(dev, smoke, held)
    assert any("duplicates" in problem for problem in problems)


def test_verify_catches_smoke_outside_dev_and_overlap():
    dev = {"name": "dev", "upstream_commit": UPSTREAM_COMMIT, "task_ids": [str(i) for i in range(12)]}
    smoke = {"name": "smoke", "upstream_commit": UPSTREAM_COMMIT, "task_ids": ["90", "91", "92"]}
    held = {"name": "heldout", "upstream_commit": UPSTREAM_COMMIT, "task_ids": [str(i) for i in range(11, 31)]}
    problems = verify_manifests(dev, smoke, held)
    assert any("smoke is not a subset of dev" in problem for problem in problems)
    assert any("dev and heldout overlap" in problem for problem in problems)


def test_verify_catches_wrong_counts_and_unknown_ids():
    dev = {"name": "dev", "upstream_commit": UPSTREAM_COMMIT, "task_ids": ["0", "1"]}
    smoke = {"name": "smoke", "upstream_commit": UPSTREAM_COMMIT, "task_ids": ["0"]}
    held = {"name": "heldout", "upstream_commit": UPSTREAM_COMMIT, "task_ids": ["999"]}
    problems = verify_manifests(dev, smoke, held, known_ids={"0", "1"})
    assert any("dev has 2 ids, expected 12" in problem for problem in problems)
    assert any("ids not present in the task set" in problem for problem in problems)


def test_verify_catches_a_wrong_upstream_pin():
    dev = {"name": "dev", "upstream_commit": "deadbeef", "task_ids": [str(i) for i in range(12)]}
    smoke = {"name": "smoke", "upstream_commit": "deadbeef", "task_ids": ["0", "1", "2"]}
    held = {"name": "heldout", "upstream_commit": "deadbeef", "task_ids": [str(i) for i in range(100, 120)]}
    problems = verify_manifests(dev, smoke, held)
    assert any("pins deadbeef" in problem for problem in problems)


def test_build_all_reports_matching_hashes(tmp_path):
    first = build_all(TASKS, tmp_path / "one")
    second = build_all(TASKS, tmp_path / "two")
    for name in ("dev", "smoke", "heldout"):
        assert first["files"][name]["sha256"] == second["files"][name]["sha256"]
        assert first["files"][name]["count"] == second["files"][name]["count"]


def test_checked_in_manifests_match_a_fresh_build(tmp_path):
    fresh = build_all(TASKS, tmp_path / "fresh")
    for name in ("dev", "smoke", "heldout"):
        on_disk = PROJECT_ROOT / "manifests" / f"{name}.json"
        assert sha256_file(on_disk) == fresh["files"][name]["sha256"], (
            f"manifests/{name}.json differs from a fresh build; regenerate or record the change"
        )


def test_load_rejects_a_foreign_document(tmp_path):
    path = tmp_path / "x.json"
    path.write_text(json.dumps({"kind": "something-else", "task_ids": []}), encoding="utf-8")
    with pytest.raises(ManifestError, match="not an agenteval manifest"):
        load_manifest(path)
