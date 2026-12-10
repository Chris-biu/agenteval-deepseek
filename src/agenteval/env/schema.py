"""A small, auditable validator for tool arguments.

Only the JSON Schema subset the Retail tools use is supported. Anything the
validator does not understand is rejected instead of ignored, so a schema typo
cannot silently disable a check.
"""

from __future__ import annotations

from typing import Any, Mapping

SUPPORTED_TYPES = {"string", "integer", "number", "boolean", "object", "array"}


def _type_ok(value: Any, expected: str) -> bool:
    if expected == "string":
        return isinstance(value, str)
    if expected == "integer":
        return isinstance(value, int) and not isinstance(value, bool)
    if expected == "number":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if expected == "boolean":
        return isinstance(value, bool)
    if expected == "object":
        return isinstance(value, dict)
    if expected == "array":
        return isinstance(value, list)
    return False


def _describe(value: Any) -> str:
    if value is None:
        return "null"
    return {
        str: "string",
        int: "integer",
        float: "number",
        bool: "boolean",
        dict: "object",
        list: "array",
    }.get(type(value), type(value).__name__)


def validate_arguments(schema: Mapping[str, Any], arguments: Any) -> list[str]:
    """Return a list of human-readable problems; empty means valid."""
    problems: list[str] = []
    if not isinstance(schema, dict) or schema.get("type") != "object":
        return ["tool schema is not an object schema"]
    if not isinstance(arguments, dict):
        return [f"arguments must be an object, got {_describe(arguments)}"]

    properties: dict[str, Any] = schema.get("properties", {})
    for name, spec in properties.items():
        if not isinstance(spec, dict) or spec.get("type") not in SUPPORTED_TYPES:
            problems.append(f"schema for {name!r} has an unsupported type")
    required = schema.get("required", [])
    for name in required:
        if name not in arguments:
            problems.append(f"missing required argument {name!r}")

    if schema.get("additionalProperties", False) is False:
        for name in arguments:
            if name not in properties:
                problems.append(
                    f"unexpected argument {name!r} (allowed: {', '.join(sorted(properties)) or 'none'})"
                )

    for name, value in arguments.items():
        spec = properties.get(name)
        if not isinstance(spec, dict):
            continue
        expected = spec.get("type")
        if expected and not _type_ok(value, expected):
            problems.append(
                f"argument {name!r} must be {expected}, got {_describe(value)}"
            )
            continue
        enum = spec.get("enum")
        if enum is not None and value not in enum:
            problems.append(
                f"argument {name!r} must be one of {', '.join(map(str, enum))} (got {value!r})"
            )
    return problems
