from __future__ import annotations

import ast
from pathlib import Path

import pytest

from gpu_tool.core import catalog
from gpu_tool.core.definitions import OPERATIONS

ROOT = Path(__file__).resolve().parents[1]


def _code_strings(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8-sig"))
    docstrings = {id(node.body[0].value) for node in ast.walk(tree)
                  if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
                  and node.body and isinstance(node.body[0], ast.Expr) and isinstance(node.body[0].value, ast.Constant)}
    return {node.value for node in ast.walk(tree)
            if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in docstrings}


def test_runtime_never_reads_the_generated_catalog():
    readers = [path.relative_to(ROOT).as_posix() for path in (ROOT / "gpu_tool").rglob("*.py")
               if any("tool_catalog.json" in text for text in _code_strings(path))]
    assert readers == []


def test_operation_index_is_the_code_owned_definitions_and_immutable():
    assert list(catalog.OPERATION_INDEX) == [tool["name"] for tool in OPERATIONS]
    with pytest.raises(TypeError):
        catalog.OPERATION_INDEX["fake.operation"] = {}  # type: ignore[index]


def test_describe_operation_returns_a_caller_owned_copy():
    copy = catalog.describe_operation("system.get_config")
    copy["description"] = "changed"
    assert catalog.OPERATION_INDEX["system.get_config"]["description"] != "changed"
    with pytest.raises(ValueError, match="Unknown operation"):
        catalog.describe_operation("missing.operation")
