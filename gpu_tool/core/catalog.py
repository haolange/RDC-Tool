"""Code-owned operation discovery, independent of GPU/runtime startup.

``core/definitions`` is the only operation source; the
generated ``spec/tool_catalog.json`` is never read at runtime.
"""
from __future__ import annotations
from collections import Counter
from copy import deepcopy
import hashlib
import json
from types import MappingProxyType
from typing import Any, Mapping
from gpu_tool.core.definitions import OPERATIONS

SOURCE_PATH = "gpu_tool/core/definitions/"


def _index(operations: list[dict[str, Any]]) -> Mapping[str, dict[str, Any]]:
    index = {tool["name"]: tool for tool in operations}
    if len(index) != len(operations):
        raise RuntimeError("Duplicate public operation definition")
    return MappingProxyType(index)


OPERATION_INDEX: Mapping[str, dict[str, Any]] = _index(OPERATIONS)


def load_tool_catalog() -> list[dict[str, Any]]:
    """A caller-owned copy of every operation definition, for output."""
    return deepcopy(OPERATIONS)


def catalog_payload() -> dict[str, Any]:
    tools = load_tool_catalog()
    digest = hashlib.sha256(json.dumps(tools, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()
    return {"schema_version": "1", "source_path": SOURCE_PATH, "fingerprint": digest,
            "tool_count": len(tools), "groups": dict(Counter(t["group"] for t in tools)), "tools": tools}


def describe_operation(name: str) -> dict[str, Any]:
    try:
        return deepcopy(OPERATION_INDEX[name])
    except KeyError:
        raise ValueError(f"Unknown operation: {name}") from None


def validate_operation_arguments(name: str, arguments: dict[str, Any]) -> None:
    """Validate the same constraints exported through discovery before invoking a handler."""
    definition = describe_operation(name)

    def validate(value: Any, schema: dict[str, Any], path: str) -> None:
        def matches(candidate: dict[str, Any]) -> bool:
            try:
                validate(value, candidate, path)
            except ValueError:
                return False
            return True

        if "oneOf" in schema and sum(matches(candidate) for candidate in schema["oneOf"]) != 1:
            choices = " or ".join(" with ".join(candidate["required"]) for candidate in schema["oneOf"])
            raise ValueError(f"{path} takes exactly one of: {choices}")
        if "not" in schema and matches(schema["not"]):
            raise ValueError(f"{path} contains a forbidden argument combination")
        expected = schema.get("type")
        types = expected if isinstance(expected, list) else [expected] if expected else []
        checks = {"object": lambda: isinstance(value, dict), "array": lambda: isinstance(value, list),
                  "string": lambda: isinstance(value, str), "integer": lambda: isinstance(value, int) and not isinstance(value, bool),
                  "number": lambda: isinstance(value, (int, float)) and not isinstance(value, bool),
                  "boolean": lambda: isinstance(value, bool), "null": lambda: value is None}
        if types and not any(kind in checks and checks[kind]() for kind in types):
            raise ValueError(f"{path} must have type {expected}")
        if "enum" in schema and value not in schema["enum"]:
            raise ValueError(f"{path} must be one of {schema['enum']}")
        if isinstance(value, (str, list)):
            lower, upper = ("minLength", "maxLength") if isinstance(value, str) else ("minItems", "maxItems")
            if lower in schema and len(value) < schema[lower]:
                raise ValueError(f"{path} length must be >= {schema[lower]}")
            if upper in schema and len(value) > schema[upper]:
                raise ValueError(f"{path} length must be <= {schema[upper]}")
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            if "minimum" in schema and value < schema["minimum"]:
                raise ValueError(f"{path} must be >= {schema['minimum']}")
            if "maximum" in schema and value > schema["maximum"]:
                raise ValueError(f"{path} must be <= {schema['maximum']}")
        if isinstance(value, dict):
            properties = schema.get("properties", {})
            missing = [key for key in schema.get("required", []) if key not in value]
            if missing:
                raise ValueError(f"{path} missing required parameters: {', '.join(missing)}")
            if schema.get("additionalProperties") is False:
                unknown = sorted(set(value) - set(properties))
                if unknown:
                    raise ValueError(f"{path} unknown parameters: {', '.join(unknown)}; accepts: {', '.join(properties)}")
            for key, item in value.items():
                if key in properties:
                    validate(item, properties[key], f"{path}.{key}")
        if isinstance(value, list):
            for index, item in enumerate(value):
                validate(item, schema.get("items", {}), f"{path}[{index}]")
    validate(arguments, definition["input_schema"], name)
