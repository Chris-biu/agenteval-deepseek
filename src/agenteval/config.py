"""Configuration loading, validation and profile separation.

Two profiles exist and they never share a code path by accident:

``offline``
    A scripted model double drives the agent loop. No network, no credential,
    no cost. Used by the test suite, the demo and every replay.

``live``
    A real model endpoint drives the agent. Requires model ids, the *names* of
    the credential variables, and a registered spend cap. Missing pieces are
    reported together in one readable error instead of failing at call time.

Secrets are never read into the config object. Only the variable name and a
boolean "is it set" are kept, so a config dump is safe to log or attach to a
trace.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping

from .errors import ConfigError
from .version import PROJECT_ROOT

PROFILES = ("offline", "live")
STRATEGY_KEYS = ("routing", "context", "validator")
LIMIT_KEYS = ("max_turns", "max_tool_calls", "timeout_s")
TOP_LEVEL_KEYS = (
    "profile",
    "seed",
    "limits",
    "strategies",
    "models",
    "budget",
    "offline",
    "routing",
    "context",
    "retry",
)
RETRY_KEYS = ("max_attempts", "model_retries", "backoff_s")
ROUTING_KEYS = ("k", "threshold")
CONTEXT_KEYS = ("window",)
MODEL_KEYS = ("model", "api_key_env", "base_url", "temperature")
BUDGET_KEYS = ("currency", "max_total", "price_source", "prices")
PRICE_KEYS = ("input_per_1k", "output_per_1k")
OFFLINE_KEYS = ("script",)

DEFAULT_CONFIG_PATH = PROJECT_ROOT / "configs" / "offline.json"


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def _is_positive_number(value: Any) -> bool:
    return _is_number(value) and value > 0


def _is_positive_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def _is_text(value: Any) -> bool:
    return isinstance(value, str) and value.strip() != ""


def _reject_unknown(
    mapping: Mapping[str, Any], allowed: tuple[str, ...], where: str, problems: list[str]
) -> None:
    for key in mapping:
        if key not in allowed:
            problems.append(
                f"{where}.{key} is not a known field (allowed: {', '.join(allowed)})"
            )


@dataclass(frozen=True)
class ModelSpec:
    """One model role. ``model`` is the provider-qualified id, e.g. ``deepseek-chat``."""

    role: str
    model: str | None = None
    api_key_env: str | None = None
    base_url: str | None = None
    temperature: float = 0.0

    def readiness(self, env: Mapping[str, str]) -> dict[str, Any]:
        """Describe readiness without revealing any secret value."""
        key_set = bool(self.api_key_env and env.get(self.api_key_env))
        return {
            "role": self.role,
            "model": self.model,
            "api_key_env": self.api_key_env,
            "api_key_present": key_set,
            "base_url": self.base_url,
            "temperature": self.temperature,
            "ready": bool(self.model) and key_set,
        }


@dataclass(frozen=True)
class Limits:
    max_turns: int = 30
    max_tool_calls: int = 60
    timeout_s: float = 120.0


@dataclass(frozen=True)
class Strategies:
    routing: bool = False
    context: bool = False
    validator: bool = False

    @property
    def arm(self) -> str:
        """Arm label used by the experiment matrix (B/R/C/V/F)."""
        key = (self.routing, self.context, self.validator)
        return {
            (False, False, False): "B",
            (True, False, False): "R",
            (False, True, False): "C",
            (False, False, True): "V",
            (True, True, True): "F",
        }.get(key, "X")

    def as_dict(self) -> dict[str, bool]:
        return {
            "routing": self.routing,
            "context": self.context,
            "validator": self.validator,
        }


@dataclass(frozen=True)
class RoutingSettings:
    """Parameters of the R strategy, kept in the config so the digest covers them."""

    k: int = 6
    threshold: float = 1.0


@dataclass(frozen=True)
class ContextSettings:
    """Parameters of the C strategy."""

    window: int = 4


@dataclass(frozen=True)
class Prices:
    """Per-1k-token prices. Both must be set or cost stays unknown."""

    input_per_1k: float | None = None
    output_per_1k: float | None = None

    @property
    def known(self) -> bool:
        return self.input_per_1k is not None and self.output_per_1k is not None

    def cost(self, input_tokens: int | None, output_tokens: int | None) -> float | None:
        if not self.known or input_tokens is None or output_tokens is None:
            return None
        return round(
            input_tokens / 1000 * float(self.input_per_1k)
            + output_tokens / 1000 * float(self.output_per_1k),
            6,
        )


@dataclass(frozen=True)
class RetryPolicy:
    """How often a trial is retried and how patient the model client is.

    ``max_attempts`` applies to the whole trial and only to infrastructure
    failures: a business failure is an answer, not a fault, and is never retried.
    """

    max_attempts: int = 1
    model_retries: int = 0
    backoff_s: float = 1.0


@dataclass(frozen=True)
class Budget:
    currency: str = "CNY"
    max_total: float | None = None
    price_source: str | None = None
    prices: Prices = field(default_factory=Prices)


@dataclass(frozen=True)
class Config:
    path: Path
    profile: str
    seed: int = 42
    limits: Limits = field(default_factory=Limits)
    strategies: Strategies = field(default_factory=Strategies)
    agent: ModelSpec = field(default_factory=lambda: ModelSpec("agent"))
    user: ModelSpec = field(default_factory=lambda: ModelSpec("user"))
    budget: Budget = field(default_factory=Budget)
    routing: RoutingSettings = field(default_factory=RoutingSettings)
    context: ContextSettings = field(default_factory=ContextSettings)
    retry: RetryPolicy = field(default_factory=RetryPolicy)
    offline_script: Path | None = None
    raw: dict[str, Any] = field(default_factory=dict)

    @property
    def is_offline(self) -> bool:
        return self.profile == "offline"

    @property
    def is_live(self) -> bool:
        return self.profile == "live"

    @property
    def arm(self) -> str:
        return self.strategies.arm

    def resolve(self, relative: str | Path) -> Path:
        """Resolve a config-relative path against the project root."""
        candidate = Path(relative)
        return candidate if candidate.is_absolute() else (PROJECT_ROOT / candidate)

    def model_readiness(self, env: Mapping[str, str] | None = None) -> dict[str, Any]:
        environment = os.environ if env is None else env
        return {
            "profile": self.profile,
            "agent": self.agent.readiness(environment),
            "user": self.user.readiness(environment),
        }

    def summary(self) -> dict[str, Any]:
        """Credential-free view used by ``doctor`` and by trace headers."""
        return {
            "config_path": str(self.path),
            "profile": self.profile,
            "seed": self.seed,
            "arm": self.arm,
            "strategies": self.strategies.as_dict(),
            "limits": {
                "max_turns": self.limits.max_turns,
                "max_tool_calls": self.limits.max_tool_calls,
                "timeout_s": self.limits.timeout_s,
            },
            "budget": {
                "currency": self.budget.currency,
                "max_total": self.budget.max_total,
                "price_source": self.budget.price_source,
                "prices": {
                    "input_per_1k": self.budget.prices.input_per_1k,
                    "output_per_1k": self.budget.prices.output_per_1k,
                },
            },
            "retry": {
                "max_attempts": self.retry.max_attempts,
                "model_retries": self.retry.model_retries,
                "backoff_s": self.retry.backoff_s,
            },
            "routing": {"k": self.routing.k, "threshold": self.routing.threshold},
            "context": {"window": self.context.window},
            "offline_script": str(self.offline_script) if self.offline_script else None,
        }


def _parse_model(role: str, data: Any, problems: list[str]) -> ModelSpec:
    if data is None:
        return ModelSpec(role)
    if not isinstance(data, dict):
        problems.append(f"models.{role} must be an object")
        return ModelSpec(role)
    _reject_unknown(data, MODEL_KEYS, f"models.{role}", problems)

    model = data.get("model")
    if model is not None and not _is_text(model):
        problems.append(f"models.{role}.model must be a non-empty string or null")
        model = None

    api_key_env = data.get("api_key_env")
    if api_key_env is not None and not _is_text(api_key_env):
        problems.append(f"models.{role}.api_key_env must be a variable name or null")
        api_key_env = None

    base_url = data.get("base_url")
    if base_url is not None and not _is_text(base_url):
        problems.append(f"models.{role}.base_url must be a URL string or null")
        base_url = None

    temperature = data.get("temperature", 0.0)
    if not _is_number(temperature):
        problems.append(f"models.{role}.temperature must be a number")
        temperature = 0.0

    return ModelSpec(
        role=role,
        model=model,
        api_key_env=api_key_env,
        base_url=base_url,
        temperature=float(temperature),
    )


def _parse_limits(data: Any, problems: list[str]) -> Limits:
    if data is None:
        return Limits()
    if not isinstance(data, dict):
        problems.append("limits must be an object")
        return Limits()
    _reject_unknown(data, LIMIT_KEYS, "limits", problems)

    max_turns = data.get("max_turns", 30)
    if not _is_positive_int(max_turns):
        problems.append("limits.max_turns must be a positive integer")
        max_turns = 30

    max_tool_calls = data.get("max_tool_calls", 60)
    if not _is_positive_int(max_tool_calls):
        problems.append("limits.max_tool_calls must be a positive integer")
        max_tool_calls = 60

    timeout_s = data.get("timeout_s", 120.0)
    if not _is_positive_number(timeout_s):
        problems.append("limits.timeout_s must be a positive number")
        timeout_s = 120.0

    return Limits(
        max_turns=max_turns, max_tool_calls=max_tool_calls, timeout_s=float(timeout_s)
    )


def _parse_strategies(data: Any, problems: list[str]) -> Strategies:
    if data is None:
        return Strategies()
    if not isinstance(data, dict):
        problems.append("strategies must be an object")
        return Strategies()
    _reject_unknown(data, STRATEGY_KEYS, "strategies", problems)
    values: dict[str, bool] = {}
    for key in STRATEGY_KEYS:
        value = data.get(key, False)
        if not isinstance(value, bool):
            problems.append(f"strategies.{key} must be true or false")
            value = False
        values[key] = value
    return Strategies(**values)


def _parse_retry(data: Any, problems: list[str]) -> RetryPolicy:
    if data is None:
        return RetryPolicy()
    if not isinstance(data, dict):
        problems.append("retry must be an object")
        return RetryPolicy()
    _reject_unknown(data, RETRY_KEYS, "retry", problems)
    max_attempts = data.get("max_attempts", 1)
    if not _is_positive_int(max_attempts):
        problems.append("retry.max_attempts must be a positive integer")
        max_attempts = 1
    model_retries = data.get("model_retries", 0)
    if not isinstance(model_retries, int) or isinstance(model_retries, bool) or model_retries < 0:
        problems.append("retry.model_retries must be a non-negative integer")
        model_retries = 0
    backoff_s = data.get("backoff_s", 1.0)
    if not _is_number(backoff_s) or backoff_s < 0:
        problems.append("retry.backoff_s must be a non-negative number")
        backoff_s = 1.0
    return RetryPolicy(
        max_attempts=max_attempts, model_retries=model_retries, backoff_s=float(backoff_s)
    )


def _parse_routing(data: Any, problems: list[str]) -> RoutingSettings:
    if data is None:
        return RoutingSettings()
    if not isinstance(data, dict):
        problems.append("routing must be an object")
        return RoutingSettings()
    _reject_unknown(data, ROUTING_KEYS, "routing", problems)
    k = data.get("k", 6)
    if not _is_positive_int(k):
        problems.append("routing.k must be a positive integer")
        k = 6
    threshold = data.get("threshold", 1.0)
    if not _is_number(threshold):
        problems.append("routing.threshold must be a number")
        threshold = 1.0
    return RoutingSettings(k=k, threshold=float(threshold))


def _parse_context(data: Any, problems: list[str]) -> ContextSettings:
    if data is None:
        return ContextSettings()
    if not isinstance(data, dict):
        problems.append("context must be an object")
        return ContextSettings()
    _reject_unknown(data, CONTEXT_KEYS, "context", problems)
    window = data.get("window", 4)
    if not _is_positive_int(window):
        problems.append("context.window must be a positive integer")
        window = 4
    return ContextSettings(window=window)


def _parse_budget(data: Any, problems: list[str]) -> Budget:
    if data is None:
        return Budget()
    if not isinstance(data, dict):
        problems.append("budget must be an object")
        return Budget()
    _reject_unknown(data, BUDGET_KEYS, "budget", problems)

    currency = data.get("currency", "CNY")
    if not _is_text(currency):
        problems.append("budget.currency must be a currency code such as CNY")
        currency = "CNY"

    max_total = data.get("max_total")
    if max_total is not None and not _is_positive_number(max_total):
        problems.append("budget.max_total must be a positive number or null")
        max_total = None

    price_source = data.get("price_source")
    if price_source is not None and not _is_text(price_source):
        problems.append("budget.price_source must be text or null")
        price_source = None

    prices_doc = data.get("prices")
    prices = Prices()
    if prices_doc is not None:
        if not isinstance(prices_doc, dict):
            problems.append("budget.prices must be an object")
        else:
            _reject_unknown(prices_doc, PRICE_KEYS, "budget.prices", problems)
            input_price = prices_doc.get("input_per_1k")
            output_price = prices_doc.get("output_per_1k")
            if not _is_positive_number(input_price):
                problems.append("budget.prices.input_per_1k must be a positive number")
                input_price = None
            if not _is_positive_number(output_price):
                problems.append("budget.prices.output_per_1k must be a positive number")
                output_price = None
            prices = Prices(
                input_per_1k=float(input_price) if input_price is not None else None,
                output_per_1k=float(output_price) if output_price is not None else None,
            )

    return Budget(
        currency=currency,
        max_total=max_total,
        price_source=price_source,
        prices=prices,
    )


def build_config(data: Any, path: Path, env: Mapping[str, str] | None = None) -> Config:
    """Validate a decoded JSON document and build a :class:`Config`."""
    environment = os.environ if env is None else env
    problems: list[str] = []

    if not isinstance(data, dict):
        raise ConfigError(
            path,
            ["top level must be a JSON object"],
            hint="see configs/offline.json for the expected shape",
        )

    _reject_unknown(data, TOP_LEVEL_KEYS, "<root>", problems)

    profile = data.get("profile")
    if profile not in PROFILES:
        problems.append(
            f"profile must be one of {', '.join(PROFILES)} (got {profile!r})"
        )
        profile = "offline"

    seed = data.get("seed", 42)
    if not isinstance(seed, int) or isinstance(seed, bool):
        problems.append("seed must be an integer")
        seed = 42

    limits = _parse_limits(data.get("limits"), problems)
    strategies = _parse_strategies(data.get("strategies"), problems)

    models = data.get("models", {})
    if models is None:
        models = {}
    if not isinstance(models, dict):
        problems.append("models must be an object with 'agent' and 'user'")
        models = {}
    _reject_unknown(models, ("agent", "user"), "models", problems)
    agent = _parse_model("agent", models.get("agent"), problems)
    user = _parse_model("user", models.get("user"), problems)

    routing = _parse_routing(data.get("routing"), problems)
    context = _parse_context(data.get("context"), problems)
    retry = _parse_retry(data.get("retry"), problems)

    budget_doc = data.get("budget")
    budget = _parse_budget(budget_doc, problems)
    # A field that was supplied but malformed already has its own message; do
    # not repeat it as "required" in the live checks below.
    budget_given = isinstance(budget_doc, dict)
    max_total_given = budget_given and budget_doc.get("max_total") is not None
    price_source_given = budget_given and budget_doc.get("price_source") is not None

    offline_script: Path | None = None
    if profile == "offline":
        offline = data.get("offline", {})
        if not isinstance(offline, dict):
            problems.append("offline must be an object")
            offline = {}
        _reject_unknown(offline, OFFLINE_KEYS, "offline", problems)
        script = offline.get("script")
        if not _is_text(script):
            problems.append(
                "offline.script must point at the scripted-model fixture "
                "(for example fixtures/order_cancel.json)"
            )
        else:
            offline_script = (PROJECT_ROOT / script) if not Path(script).is_absolute() else Path(script)

    if profile == "live":
        for spec in (agent, user):
            if not spec.model:
                problems.append(
                    f"models.{spec.role}.model is required when profile=live "
                    "(the offline double is only used when profile=offline)"
                )
            if not spec.api_key_env:
                problems.append(
                    f"models.{spec.role}.api_key_env must name the environment "
                    "variable that holds this role's credential"
                )
            elif not environment.get(spec.api_key_env):
                problems.append(
                    f"models.{spec.role}.api_key_env={spec.api_key_env} is not set "
                    "in the environment (value is never logged)"
                )
        if budget.max_total is None and not max_total_given:
            problems.append(
                "budget.max_total is required when profile=live: register the spend "
                "cap before any paid call"
            )
        if not budget.price_source and not price_source_given:
            problems.append(
                "budget.price_source is required when profile=live "
                "(where the per-token price came from)"
            )
        if not budget.prices.known:
            problems.append(
                "budget.prices.input_per_1k and output_per_1k are required when "
                "profile=live: without them cost is unknown and the cap cannot be enforced"
            )

    config = Config(
        path=Path(path),
        profile=profile,
        seed=seed,
        limits=limits,
        strategies=strategies,
        agent=agent,
        user=user,
        budget=budget,
        routing=routing,
        context=context,
        retry=retry,
        offline_script=offline_script,
        raw=data if isinstance(data, dict) else {},
    )

    if problems:
        hint = (
            "offline runs need only profile+offline.script and no credentials; "
            "live runs need model ids, api_key_env names that are exported, and a spend cap"
        )
        raise ConfigError(path, problems, hint=hint)
    return config


def load_config(path: str | Path, env: Mapping[str, str] | None = None) -> Config:
    """Read and validate a config file."""
    config_path = Path(path)
    if not config_path.is_absolute():
        config_path = PROJECT_ROOT / config_path
    if not config_path.exists():
        raise ConfigError(
            config_path,
            ["file not found"],
            hint=f"try {DEFAULT_CONFIG_PATH.relative_to(PROJECT_ROOT).as_posix()}",
        )
    try:
        data = json.loads(config_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ConfigError(
            config_path, [f"not valid JSON: {exc.msg} at line {exc.lineno}"]
        ) from exc
    return build_config(data, config_path, env=env)


def check_offline_script(config: Config) -> Path:
    """Return the fixture path, raising a readable error if it is missing.

    Kept separate from :func:`load_config` so a config can be validated before
    its fixtures exist, which is what the environment tests need.
    """
    if config.offline_script is None:
        raise ConfigError(
            config.path,
            ["profile=offline but offline.script is unset"],
            hint="point offline.script at a scripted-model fixture",
        )
    if not config.offline_script.exists():
        raise ConfigError(
            config.path,
            [f"offline.script not found: {config.offline_script}"],
            hint="fixtures are listed in docs/FIXTURES.md",
        )
    return config.offline_script
