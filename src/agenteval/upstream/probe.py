"""Read-only access to the pinned upstream benchmark.

Everything here is a thin, documented call into `vendor/tau2-bench` at the
pinned commit. It exists so that the five entry points are exercised by a test
instead of only being described in prose.

Import is lazy: the offline profile must not require tau2 to be importable.
"""

from __future__ import annotations

import importlib
import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..errors import UpstreamUnavailable
from ..version import UPSTREAM_COMMIT, VENDOR_DIR

#: The five interfaces the plan requires to be located and demonstrated.
ENTRY_POINTS = (
    {
        "id": "retail_env",
        "role": "Retail environment construction and reset",
        "symbols": [
            "tau2.domains.retail.environment.get_environment",
            "tau2.environment.environment.Environment.set_state",
            "tau2.environment.environment.Environment.get_db_hash",
        ],
    },
    {
        "id": "policy_tools",
        "role": "Policy text and tool catalogue",
        "symbols": [
            "tau2.domains.retail.utils.RETAIL_POLICY_PATH",
            "tau2.domains.retail.tools.RetailTools",
            "tau2.environment.environment.Environment.get_tools",
        ],
    },
    {
        "id": "tasks",
        "role": "Task set and its split",
        "symbols": [
            "tau2.domains.retail.environment.get_tasks",
            "tau2.data_model.tasks.Task",
            "tau2.run.get_tasks",
        ],
    },
    {
        "id": "agent_step",
        "role": "Agent single-step interface",
        "symbols": [
            "tau2.agent.base.BaseAgent.generate_next_message",
            "tau2.agent.base.BaseAgent.get_init_state",
            "tau2.agent.llm_agent.LLMAgent",
        ],
    },
    {
        "id": "grader",
        "role": "Official grading",
        "symbols": [
            "tau2.evaluator.evaluator.evaluate_simulation",
            "tau2.evaluator.evaluator.EvaluationType",
        ],
    },
)


def _tau2():
    try:
        return importlib.import_module("tau2")
    except ModuleNotFoundError as exc:  # pragma: no cover - depends on install
        raise UpstreamUnavailable(
            "tau2 is not importable in this interpreter; install the pinned "
            f"checkout from {VENDOR_DIR} (see docs/UPSTREAM.md)"
        ) from exc


def _resolve(symbol: str) -> dict[str, Any]:
    """Import the longest importable module prefix, then walk the attributes.

    ``tau2.environment.environment.Environment`` must resolve as module
    ``tau2.environment.environment`` plus attribute ``Environment``, not as a
    module named ``...environment.Environment``.
    """
    parts = symbol.split(".")
    module = None
    split_at = 0
    for index in range(len(parts) - 1, 0, -1):
        candidate = ".".join(parts[:index])
        try:
            module = importlib.import_module(candidate)
        except ModuleNotFoundError as exc:
            if exc.name and candidate.startswith(exc.name):
                continue
            raise
        split_at = index
        break
    if module is None:
        raise UpstreamUnavailable(f"could not import any module prefix of {symbol}")

    target = module
    for part in parts[split_at:]:
        target = getattr(target, part)
    return {
        "symbol": symbol,
        "module": module.__name__,
        "module_file": getattr(module, "__file__", None),
        "kind": type(target).__name__,
        "resolved": True,
    }


def describe_entry_points() -> list[dict[str, Any]]:
    """Resolve every documented symbol and report where it lives."""
    _tau2()
    described = []
    for entry in ENTRY_POINTS:
        resolved = [_resolve(symbol) for symbol in entry["symbols"]]
        described.append({**entry, "resolved": resolved})
    return described


def load_tasks() -> list[Any]:
    from tau2.domains.retail.environment import get_tasks

    return get_tasks()


def get_task(task_id: str) -> Any:
    for task in load_tasks():
        if task.id == task_id:
            return task
    raise KeyError(f"task {task_id!r} is not in the retail task set")


def make_environment() -> Any:
    from tau2.registry import registry

    return registry.get_env_constructor("retail")()


def reset_environment(task: Any) -> Any:
    """Build a fresh environment and apply the task's initial state.

    This mirrors what ``Orchestrator.initialize`` does for the environment part,
    without starting a conversation, so a reset can be checked on its own.
    """
    env = make_environment()
    initial = task.initial_state
    env.set_state(
        initialization_data=initial.initialization_data if initial else None,
        initialization_actions=initial.initialization_actions if initial else None,
        message_history=[],
    )
    return env


def db_digest(env: Any) -> str:
    digest = env.get_db_hash()
    if not digest:
        raise UpstreamUnavailable("environment did not return a db hash")
    return digest


def reset_digest(task_id: str) -> dict[str, Any]:
    """Reset the same task twice and report both digests."""
    task = get_task(task_id)
    first = db_digest(reset_environment(task))
    second = db_digest(reset_environment(task))
    return {
        "task_id": task_id,
        "first": first,
        "second": second,
        "stable": first == second,
    }


def first_pending_order() -> str:
    """A stable order id used only to prove that a write moves the db hash."""
    from tau2.domains.retail.utils import RETAIL_DB_PATH

    db = json.loads(Path(RETAIL_DB_PATH).read_text(encoding="utf-8"))
    for order_id, order in db["orders"].items():
        if order.get("status") == "pending":
            return order_id
    raise UpstreamUnavailable("no pending order in the retail db")


def reset_after_write(task_id: str, order_id: str | None = None) -> dict[str, Any]:
    """Prove a reset restores the database after a real write.

    Every retail task in this version has an empty ``initial_state``, so a
    before/after comparison of two pristine resets is trivially equal. This
    check writes through the real tool, shows the digest moved, then resets and
    shows it came back.
    """
    task = get_task(task_id)
    env = reset_environment(task)
    pristine = db_digest(env)
    target = order_id or first_pending_order()
    env.use_tool(
        "cancel_pending_order", order_id=target, reason="no longer needed"
    )
    after_write = db_digest(env)
    restored = db_digest(reset_environment(task))
    return {
        "task_id": task_id,
        "order_id": target,
        "pristine": pristine,
        "after_write": after_write,
        "restored": restored,
        "write_changed_state": after_write != pristine,
        "reset_restored": restored == pristine,
    }


def policy_and_tools() -> dict[str, Any]:
    from tau2.domains.retail.utils import RETAIL_POLICY_PATH

    env = make_environment()
    tools = env.get_tools()
    try:  # retail has no user-side tools; the base class raises instead of returning []
        user_tools = env.get_user_tools() or []
    except ValueError:
        user_tools = []
    return {
        "policy_path": str(RETAIL_POLICY_PATH),
        "policy_chars": len(env.get_policy()),
        "tool_count": len(tools),
        "tool_names": [
            getattr(tool, "name", None) or tool.openai_schema["name"] for tool in tools
        ],
        "user_tool_count": len(user_tools),
    }


def task_index() -> dict[str, Any]:
    """Ids and group metadata only; never task content."""
    tasks = load_tasks()
    return {
        "count": len(tasks),
        "ids": sorted((task.id for task in tasks), key=lambda i: (int(i), i)),
        "task_file": str(VENDOR_DIR / "data" / "tau2" / "domains" / "retail" / "tasks.json"),
    }


def probe(task_id: str | None = None) -> dict[str, Any]:
    """One call that exercises the five entry points and returns facts."""
    from tau2.evaluator.evaluator import EvaluationType

    info: dict[str, Any] = {
        "upstream_commit": UPSTREAM_COMMIT,
        "entry_points": describe_entry_points(),
        "policy_tools": policy_and_tools(),
        "task_index": task_index(),
        "evaluation_types": [member.value for member in EvaluationType],
    }
    if task_id is not None:
        info["reset"] = reset_digest(task_id)
    return info


if __name__ == "__main__":  # pragma: no cover - manual probe
    print(json.dumps(probe(), indent=2, default=str))
