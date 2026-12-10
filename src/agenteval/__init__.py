"""AgentEval: a tool-calling agent evaluation harness for tau2-bench Retail.

Built as an independent implementation for the agentsaunfa project. Upstream
provides the environment, tools, policy, tasks and graders; this package
provides the decision loop, adapters, strategies and evaluation tooling.
"""

from .version import UPSTREAM_COMMIT, UPSTREAM_TAG, __version__

__all__ = ["__version__", "UPSTREAM_COMMIT", "UPSTREAM_TAG"]
