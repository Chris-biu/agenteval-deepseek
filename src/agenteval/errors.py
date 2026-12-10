"""Project error types.

Every error that a user or an operator is expected to read carries a short
machine-readable ``code`` plus a human sentence that names what to fix.
"""

from __future__ import annotations


class AgentEvalError(Exception):
    """Base class for errors this project raises on purpose."""

    code = "agenteval_error"


class ConfigError(AgentEvalError):
    """A configuration file cannot be used as written."""

    code = "config_invalid"

    def __init__(self, path: str, problems: list[str], hint: str | None = None):
        self.path = str(path)
        self.problems = list(problems)
        self.hint = hint
        super().__init__(self.render())

    def render(self) -> str:
        lines = [f"config rejected: {self.path}"]
        lines.extend(f"  - {p}" for p in self.problems)
        if self.hint:
            lines.append(f"hint: {self.hint}")
        return "\n".join(lines)


class ToolError(AgentEvalError):
    """A tool could not run. Visible to the agent as a tool result."""

    code = "tool_error"


class ToolValidationError(ToolError):
    """Arguments failed validation before dispatch."""

    code = "tool_invalid_arguments"

    def __init__(self, tool: str, problems: list[str]):
        self.tool = tool
        self.problems = list(problems)
        super().__init__(f"{tool}: " + "; ".join(problems))


class BudgetExceeded(AgentEvalError):
    code = "budget_exceeded"


class UpstreamUnavailable(AgentEvalError):
    """The pinned upstream checkout is missing or at the wrong commit."""

    code = "upstream_unavailable"
