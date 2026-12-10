"""M2.2: first-divergence attribution and the baseline report."""

from __future__ import annotations

import pytest

from agenteval.config import load_config
from agenteval.eval.attribute import CAUSES, attribute_episode
from agenteval.eval.baseline import build_baseline, render_baseline
from agenteval.version import PROJECT_ROOT

from conftest import run_fixture


@pytest.fixture(scope="module")
def config():
    return load_config(PROJECT_ROOT / "configs" / "offline.json")


def test_false_success_is_attributed_to_the_claim_not_the_state():
    _, _, result = run_fixture("order_false_success")
    finding = attribute_episode(result, source="order_false_success", failed=True)

    assert finding.cause == "rule_violation"
    assert finding.module == "V"
    assert finding.role == "assistant"
    # the claim is event 6: assistant messages 2, 4 and the claim at 6
    assert finding.event == 6
    assert "cancelled" in finding.actual
    assert "ord-A" in finding.available  # the confirmation that was ignored
    assert finding.confidence == "medium"


def test_transport_fault_is_not_blamed_on_the_agent():
    _, _, result = run_fixture("order_failed_before_write")
    finding = attribute_episode(result, source="order_failed_before_write", failed=True)

    assert finding.cause == "environment_exception"
    assert finding.module == "none"
    assert finding.confidence == "high"
    assert "transport" in finding.actual


def test_lost_receipt_with_unreadable_state_is_an_environment_fault():
    _, _, result = run_fixture("order_undetermined")
    finding = attribute_episode(result, source="order_undetermined", failed=True)
    assert finding.cause == "environment_exception"
    assert finding.downstream.startswith("termination=")


def test_limit_termination_is_attributed_to_the_termination():
    _, _, result = run_fixture("order_turn_limit")
    finding = attribute_episode(result, source="order_turn_limit", failed=True)
    assert finding.cause == "premature_termination"
    assert "max_turns" in finding.actual


def test_a_passing_episode_has_no_divergence():
    _, _, result = run_fixture("order_cancel")
    finding = attribute_episode(result, source="order_cancel", failed=False)
    assert finding.cause == "none"
    assert finding.event is None


def test_the_earliest_divergence_wins():
    """Two errors in one episode: the first one is the cause."""
    _, _, result = run_fixture("order_bad_args")
    finding = attribute_episode(result, source="order_bad_args", failed=True)
    # the first visible problem is the invalid argument at event 5
    assert finding.event == 5
    assert finding.cause == "parameter_entity_error"


def test_every_cause_is_from_the_declared_taxonomy():
    for name in (
        "order_false_success",
        "order_failed_before_write",
        "order_undetermined",
        "order_turn_limit",
        "order_bad_args",
    ):
        _, _, result = run_fixture(name)
        finding = attribute_episode(result, source=name, failed=True)
        assert finding.cause in CAUSES or finding.cause == "none"


def test_baseline_report_has_the_required_sections(config):
    data = build_baseline(config)
    markdown = render_baseline(data)

    assert data["corpus_size"] == 11
    assert data["failures"] == 4
    assert "Status: model baseline pending" in markdown
    assert "## 1. Arms" in markdown
    assert "## 3. Failure distribution" in markdown
    assert "## 4. Hypotheses, one per module" in markdown
    assert "## 5. Development order" in markdown
    assert "## 6. What is not yet observed" in markdown


def test_baseline_order_follows_coverage_then_vrc(config):
    data = build_baseline(config)
    coverage = {item["module"]: item["covers"] for item in data["hypotheses"]}
    order = data["order"]
    assert set(order) == {"V", "R", "C"}
    # sorted by descending coverage, ties by V, R, C
    assert coverage[order[0]] >= coverage[order[1]] >= coverage[order[2]]
    for left, right in zip(order, order[1:]):
        if coverage[left] == coverage[right]:
            assert ("V", "R", "C").index(left) < ("V", "R", "C").index(right)


def test_baseline_marks_unobserved_modules_as_pending(config):
    data = build_baseline(config)
    by_module = {item["module"]: item for item in data["hypotheses"]}
    assert by_module["V"]["status"] == "observed"
    assert by_module["R"]["status"] == "pending"
    assert by_module["C"]["status"] == "pending"
    markdown = render_baseline(data)
    assert markdown.count("not yet observed — to be tested") == 2


def test_baseline_arm_numbers_come_from_the_runs(config):
    data = build_baseline(config)
    arms = {arm["run_id"]: arm for arm in data["arms"]}
    assert arms["m2.1-dev-oracle"]["success"] == 12
    assert arms["m2.1-dev-silent"]["success"] == 0
    assert all(arm["online_verified"] is False for arm in data["arms"])
