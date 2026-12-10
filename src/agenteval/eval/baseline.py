"""Build ``reports/baseline.md``: what failed, where, and what to fix first.

Two honest limits are stated in the report itself:

* there is no model baseline yet (live runs are blocked), so the arm numbers are
  offline plumbing runs and the failure corpus is the practice fixtures;
* attribution is a first pass with rules, not a human reading of a real
  trajectory. Every finding keeps its event number and evidence so the owner can
  check it, and anything the rules cannot place is marked undetermined.

The development order is derived, not assumed: modules are ranked by how many
observed failures they would plausibly prevent, and ties fall back to V, R, C.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ..agent.scripted import load_episode
from ..config import Config
from ..demo import execute_script
from ..version import PROJECT_ROOT, UPSTREAM_COMMIT, source_hash
from .attribute import Finding, attribute_episode
from .report import build_report
from .runner import RunPlan
from .store import RunStore

FIXTURE_DIR = PROJECT_ROOT / "fixtures"


@dataclass
class Hypothesis:
    module: str
    status: str
    observation: str
    change: str
    expected: str
    risk: str
    covers: int = 0
    covered_by: list[str] = field(default_factory=list)


HYPOTHESES = {
    "V": Hypothesis(
        module="V",
        status="observed",
        observation=(
            "One corpus failure is a completion claim with no write (`order_false_success`). Two "
            "other fixtures exercise the same rule from the safe side: a write whose confirmation "
            "named a different order, and a write after a retraction, were both refused by the "
            "practice environment. Upstream tools do not enforce that rule, so on the official "
            "path those two would have written."
        ),
        change=(
            "Before dispatch, check identity, target state, and a confirmation bound to "
            "action + entity + key parameters; return the specific missing item instead of "
            "silently refusing."
        ),
        expected=(
            "Fewer rule violations (claimed success, wrong target); no effect on tasks that "
            "never write; a small latency cost per write."
        ),
        risk=(
            "Over-blocking: a legitimate confirmation phrased differently than the checker "
            "expects turns a correct task into a failure. Must be tracked as a regression."
        ),
    ),
    "R": Hypothesis(
        module="R",
        status="pending",
        observation=(
            "No observed failure is attributable to tool selection: the corpus never requested a "
            "wrong tool. The catalogue is 15 tools and the policy names them explicitly."
        ),
        change=(
            "Index tools by function, score by term match plus stage bonus, keep top-K and always "
            "add the tool the current stage requires; fall back to the full catalogue on a low score."
        ),
        expected="Input tokens fall; success unchanged or slightly better on long catalogues.",
        risk=(
            "A necessary tool drops out of the candidate set and the turn stalls; the fallback "
            "path must be proven before the arm is trusted."
        ),
    ),
    "C": Hypothesis(
        module="C",
        status="pending",
        observation=(
            "No observed failure is attributable to lost context; the longest fixture is 20 "
            "events. Which tasks are token-heavy is unknown until a live run."
        ),
        change=(
            "Send the full policy plus a structured state (verified user, target order, user "
            "constraints, pending action, confirmation and its source event) and the last four "
            "turns, keeping tool calls and results paired."
        ),
        expected="Early constraints survive long conversations; short tasks cost a little more.",
        risk=(
            "Extra input tokens on every task, and a stale structured field could mislead more "
            "than the full history would."
        ),
    ),
}

MODULE_ORDER = ("V", "R", "C")


def _arm_summary(run_id: str) -> dict[str, Any] | None:
    store = RunStore(PROJECT_ROOT / "runs" / run_id)
    if not store.plan_path.exists():
        return None
    plan = RunPlan.from_dict(store.load_plan())
    report = build_report(store, plan)
    return {
        "run_id": run_id,
        "arm": plan.arm,
        "mode": plan.mode,
        "planned": report["planned"],
        "completed": report["completed"],
        "missing": report["missing"],
        "success": report["success"],
        "online_verified": report["online_verified"],
    }


def build_baseline(config: Config, arm_run_ids: list[str] | None = None) -> dict[str, Any]:
    arms = []
    for run_id in arm_run_ids or ["m2.1-dev-oracle", "m2.1-dev-silent"]:
        summary = _arm_summary(run_id)
        if summary is not None:
            arms.append(summary)

    corpus: list[dict[str, Any]] = []
    for path in sorted(FIXTURE_DIR.glob("*.json")):
        script = load_episode(path)
        _, result, _, verdict, _ = execute_script(config, script)
        passed = True if verdict is None else verdict.passed
        finding: Finding = attribute_episode(result, source=script.name, failed=not passed)
        corpus.append(
            {
                "fixture": script.name,
                "passed": passed,
                "reasons": [] if verdict is None else verdict.reasons,
                "finding": finding.to_dict(),
            }
        )

    failures = [entry for entry in corpus if not entry["passed"]]
    distribution: dict[str, int] = {}
    for entry in failures:
        distribution[entry["finding"]["cause"]] = (
            distribution.get(entry["finding"]["cause"], 0) + 1
        )

    coverage = {module: 0 for module in MODULE_ORDER}
    covered_by = {module: [] for module in MODULE_ORDER}
    for entry in failures:
        module = entry["finding"]["module"]
        if module in coverage:
            coverage[module] += 1
            covered_by[module].append(entry["fixture"])

    hypotheses = []
    for module in MODULE_ORDER:
        hypothesis = HYPOTHESES[module]
        hypotheses.append(
            {
                "module": module,
                "status": hypothesis.status,
                "observation": hypothesis.observation,
                "change": hypothesis.change,
                "expected": hypothesis.expected,
                "risk": hypothesis.risk,
                "covers": coverage[module],
                "covered_by": covered_by[module],
            }
        )

    order = sorted(
        MODULE_ORDER, key=lambda module: (-coverage[module], MODULE_ORDER.index(module))
    )

    return {
        "generated_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "upstream_commit": UPSTREAM_COMMIT,
        "source_hash": source_hash(),
        "arms": arms,
        "corpus": corpus,
        "corpus_size": len(corpus),
        "failures": len(failures),
        "distribution": distribution,
        "hypotheses": hypotheses,
        "order": order,
        "online_verified": any(arm.get("online_verified") for arm in arms),
    }


def render_baseline(data: dict[str, Any]) -> str:
    lines = [
        "# Baseline report",
        "",
        f"Generated {data['generated_utc']} · upstream `{data['upstream_commit'][:12]}` · "
        f"source `{data['source_hash'][:12]}`",
        "",
        "> **Status: model baseline pending.** Live runs are blocked on model id, credential and",
        "> spend cap (`docs/LIVE-STATUS.md`). The arm numbers below are offline plumbing runs and",
        "> the failure corpus is the practice fixtures, not a model's failures. Attribution is a",
        "> first pass with rules and must be spot-checked by the owner.",
        "",
        "## 1. Arms",
        "",
        "| Run | Arm | Mode | Planned | Completed | Missing | Success | Online verified |",
        "| --- | --- | --- | --- | --- | --- | --- | --- |",
    ]
    for arm in data["arms"]:
        lines.append(
            f"| `{arm['run_id']}` | {arm['arm']} | {arm['mode']} | {arm['planned']} | "
            f"{arm['completed']} | {arm['missing']} | {arm['success']}/{arm['planned']} | "
            f"{'yes' if arm['online_verified'] else 'no'} |"
        )
    if not data["arms"]:
        lines.append("| — | — | — | — | — | — | — | — |")

    lines.extend(
        [
            "",
            f"## 2. Failure corpus ({data['failures']} failed of {data['corpus_size']} fixtures)",
            "",
            "| Fixture | Cause | Module | Event | Actual | Alternative | Confidence |",
            "| --- | --- | --- | --- | --- | --- | --- |",
        ]
    )
    for entry in data["corpus"]:
        if entry["passed"]:
            continue
        finding = entry["finding"]
        actual = finding["actual"].replace("|", "\\|")
        lines.append(
            f"| `{entry['fixture']}` | {finding['cause']} | {finding['module']} | "
            f"{finding['event']} | {actual} | {finding['alternative']} | {finding['confidence']} |"
        )

    lines.extend(["", "### First divergence, in detail", ""])
    for entry in data["corpus"]:
        if entry["passed"]:
            continue
        finding = entry["finding"]
        lines.extend(
            [
                f"**`{entry['fixture']}`** — {finding['cause']} at event {finding['event']}",
                "",
                f"- What was available then: {finding['available']}",
                f"- What happened: {finding['actual']}",
                f"- A feasible alternative: {finding['alternative']}",
                f"- Downstream: {finding['downstream']}",
                "",
            ]
        )

    lines.extend(
        [
            "## 3. Failure distribution",
            "",
            "| Cause | Count |",
            "| --- | --- |",
        ]
    )
    for cause, count in sorted(data["distribution"].items(), key=lambda item: -item[1]):
        lines.append(f"| {cause} | {count} |")
    if not data["distribution"]:
        lines.append("| — | 0 |")

    lines.extend(["", "## 4. Hypotheses, one per module", ""])
    for hypothesis in data["hypotheses"]:
        status = (
            "observed in the corpus"
            if hypothesis["status"] == "observed"
            else "**not yet observed — to be tested**"
        )
        covered = ", ".join(f"`{name}`" for name in hypothesis["covered_by"]) or "none"
        lines.extend(
            [
                f"### {hypothesis['module']} — {status}",
                "",
                f"- **Observed evidence**: {hypothesis['observation']}",
                f"- **Planned change**: {hypothesis['change']}",
                f"- **Expected change**: {hypothesis['expected']}",
                f"- **What could get worse**: {hypothesis['risk']}",
                f"- **Failures this would plausibly prevent**: {hypothesis['covers']} ({covered})",
                "",
            ]
        )

    lines.extend(
        [
            "## 5. Development order",
            "",
            "Ranked by the number of observed failures each module would plausibly prevent; ties",
            "fall back to V, R, C. Counts come from the table above, so the order can be checked.",
            "",
        ]
    )
    for index, module in enumerate(data["order"], start=1):
        hypothesis = next(item for item in data["hypotheses"] if item["module"] == module)
        lines.append(f"{index}. **{module}** — covers {hypothesis['covers']} observed failure(s)")
    lines.extend(
        [
            "",
            "Note: V ranks first because it is the only module with observed coverage. R and C are",
            "tied at zero and are therefore ordered by the fallback rule, not by evidence. Their",
            "hypotheses stay falsifiable: each states what would have to appear in a trajectory for",
            "the module to be worth keeping.",
            "",
            "## 6. What is not yet observed",
            "",
            "- No model trajectory exists, so tool mis-selection, lost constraints and token-heavy",
            "  tasks are unmeasured. They are marked *to be tested*, not assumed absent.",
            "- The two infrastructure faults (`environment_exception`) are excluded from module",
            "  coverage: a transport failure is not an agent decision.",
            "- Nothing here is a success rate. The only success numbers are the offline arms, and",
            "  they measure plumbing, not capability.",
        ]
    )
    return "\n".join(lines) + "\n"


def write_baseline(config: Config, out: str | Path | None = None) -> tuple[Path, dict[str, Any]]:
    data = build_baseline(config)
    markdown = render_baseline(data)
    target = Path(out) if out else PROJECT_ROOT / "reports" / "baseline.md"
    if not target.is_absolute():
        target = PROJECT_ROOT / target
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(markdown, encoding="utf-8", newline="\n")
    (target.parent / "baseline.json").write_text(
        json.dumps(data, indent=2, ensure_ascii=False, default=str), encoding="utf-8"
    )
    return target, data
