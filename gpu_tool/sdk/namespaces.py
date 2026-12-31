"""``gpu.<namespace>.<action>``: functions made from the operation definitions, never written by hand."""

from __future__ import annotations

import difflib
import inspect
from typing import Any, Callable, Dict, List

from gpu_tool.core.catalog import OPERATION_INDEX

_ANNOTATIONS = {"string": str, "integer": int, "number": float, "boolean": bool, "object": dict, "array": list}


def _index() -> Dict[str, List[str]]:
    found: Dict[str, List[str]] = {}
    for name in OPERATION_INDEX:
        namespace, action = name.split(".", 1)
        found.setdefault(namespace, []).append(action)
    return found


NAMESPACES = _index()


def unknown_name(owner: str, kind: str, name: str, known: List[str]) -> str:
    close = difflib.get_close_matches(name, known, n=3, cutoff=0.5)
    hint = f"; did you mean {', '.join(close)}?" if close else f"; see dir({owner})"
    return f"{owner} has no {kind} {name!r}{hint}"


def _signature(schema: Dict[str, Any]) -> inspect.Signature:
    required = set(schema.get("required", ()))
    # Required parameters first; an omitted optional one is shown as `...`.
    names = sorted(schema.get("properties", {}), key=lambda name: name not in required)
    return inspect.Signature([inspect.Parameter(
        name, inspect.Parameter.KEYWORD_ONLY,
        default=inspect.Parameter.empty if name in required else ...,
        annotation=_ANNOTATIONS.get(str(schema["properties"][name].get("type")), inspect.Parameter.empty),
    ) for name in names])


def _documentation(definition: Dict[str, Any]) -> str:
    schema = definition["input_schema"]
    required = set(schema.get("required", ()))
    lines = [definition["description"], "", f"Operation: {definition['name']}"]
    if schema.get("properties"):
        lines += ["", "Arguments:"]
        for name, item in schema["properties"].items():
            traits = [str(item.get("type") or "any"), "required" if name in required else "optional"]
            if "enum" in item:
                traits.append("one of " + ", ".join(map(str, item["enum"])))
            lines.append(f"  {name} ({'; '.join(traits)}): {item.get('description', '')}".rstrip(": "))
    lines += ["", "Returns:", "  " + definition["returns_raw"].replace("<br>", "\n  ")]
    return "\n".join(lines)


class Namespace:
    """The operations of one namespace as keyword-only functions."""

    def __init__(self, call: Callable[..., Any], namespace: str) -> None:
        self._call = call
        self._namespace = namespace

    def __getattr__(self, action: str) -> Callable[..., Any]:
        if action.startswith("_"):
            raise AttributeError(action)
        operation = f"{self._namespace}.{action}"
        definition = OPERATION_INDEX.get(operation)
        if definition is None:
            raise AttributeError(unknown_name(f"gpu.{self._namespace}", "operation", action,
                                              NAMESPACES[self._namespace]))
        call = self._call

        def bound(**arguments: Any) -> Any:
            return call(operation, **arguments)

        bound.__name__ = action
        bound.__qualname__ = operation
        bound.__doc__ = _documentation(definition)
        bound.__signature__ = _signature(definition["input_schema"])  # type: ignore[attr-defined]
        setattr(self, action, bound)
        return bound

    def __dir__(self) -> List[str]:
        return list(NAMESPACES[self._namespace])

    def __repr__(self) -> str:
        return f"<gpu.{self._namespace} operations: {', '.join(NAMESPACES[self._namespace])}>"
