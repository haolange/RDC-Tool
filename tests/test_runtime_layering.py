"""Structure of gpu_tool: every layer depends only on layers below it, and routing covers the catalog exactly."""
from __future__ import annotations

import ast
import inspect
from pathlib import Path

import pytest

from gpu_tool.backends import tools, workers
from gpu_tool.backends.operations import device, metric, nvidia, trace
from gpu_tool.backends.renderdoc import worker as renderdoc_worker
from gpu_tool.core.definitions import OPERATIONS
from gpu_tool.core.operations import session, system

ROOT = Path(__file__).resolve().parents[1] / "gpu_tool"
# From the public surface down. Whatever is not listed is a base module that anything may use.
LAYERS = [{"cli", "cli_batch", "cli_native", "cli_run", "sdk"}, {"daemon"}, {"backends"}, {"native"}, {"host"}, {"core"}]
BASE = len(LAYERS)
# The replay services restore and probe each other; this is the one cycle allowed.
REPLAY_SERVICES = {"replay_access", "session_recovery", "shader_patches", "truth_matrix", "visual_target"}


def _sources() -> list[Path]:
    return [path for path in sorted(ROOT.rglob("*.py")) if "__pycache__" not in path.parts]


def _module(path: Path) -> str:
    parts = path.relative_to(ROOT.parent).with_suffix("").parts
    return ".".join(parts[:-1] if parts[-1] == "__init__" else parts)


MODULES = {_module(path): path for path in _sources()}


def _imports(path: Path, *, module_level: bool = False) -> set[str]:
    """Every gpu_tool module and every other top-level module a source file imports."""
    tree = ast.parse(path.read_text(encoding="utf-8-sig"))
    found = set()
    for node in tree.body if module_level else ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            source = node.module or ""
            submodules = {f"{source}.{alias.name}" for alias in node.names} & set(MODULES)
            found |= submodules
            if not submodules or len(submodules) < len(node.names):
                found.add(source)
        elif isinstance(node, ast.Import):
            found |= {alias.name for alias in node.names}
    return found - {"gpu_tool"}


def _layer(module: str) -> int:
    area = module.split(".")[1]
    return next((index for index, areas in enumerate(LAYERS) if area in areas), BASE)


def _in(area: str) -> list[tuple[str, set[str]]]:
    return [(module, _imports(path)) for module, path in MODULES.items() if module.startswith(f"gpu_tool.{area}")]


@pytest.mark.parametrize("module", [module for module in MODULES if module != "gpu_tool"])
def test_imports_point_down(module):
    upward = {name for name in _imports(MODULES[module])
              if name.startswith("gpu_tool.") and _layer(name) < _layer(module)}
    assert not upward, f"{module} imports {sorted(upward)}"


def test_hosts_and_the_daemon_know_no_vendor():
    for module, imports in [*_in("host"), *_in("daemon.")]:
        vendor = {name for name in imports if name.startswith(("gpu_tool.native", "gpu_tool.backends."))}
        assert vendor <= {"gpu_tool.backends.workers"}, module


def test_native_access_stays_usable_without_the_unified_model():
    for module, imports in _in("native"):
        unified = {name for name in imports if name.startswith("gpu_tool.core")}
        assert unified <= {"gpu_tool.errors", "gpu_tool.coerce"}, module


def test_only_native_access_hosts_and_the_platform_touch_processes_and_libraries():
    for module, imports in [*_in("backends"), *_in("core")]:
        assert not imports & {"ctypes", "multiprocessing", "subprocess"}, module


def _cycles(graph: dict[str, set[str]]) -> list[set[str]]:
    index: dict[str, int] = {}
    low: dict[str, int] = {}
    stack: list[str] = []
    found: list[set[str]] = []

    def visit(node: str) -> None:
        index[node] = low[node] = len(index)
        stack.append(node)
        for target in graph[node]:
            if target not in index:
                visit(target)
                low[node] = min(low[node], low[target])
            elif target in stack:
                low[node] = min(low[node], index[target])
        if low[node] == index[node]:
            component = set()
            while True:
                member = stack.pop()
                component.add(member)
                if member == node:
                    break
            if len(component) > 1:
                found.append(component)

    for node in graph:
        if node not in index:
            visit(node)
    return found


def test_only_the_replay_services_form_a_cycle():
    # Imports inside a function are deliberate re-entries.
    graph = {module: _imports(path, module_level=True) & set(MODULES) for module, path in MODULES.items()}
    packages = {module for module, path in MODULES.items() if path.name == "__init__.py"}
    graph = {module: targets - packages for module, targets in graph.items() if module not in packages}
    assert _cycles(graph) == [{f"gpu_tool.backends.renderdoc.{name}" for name in REPLAY_SERVICES}]


def test_services_never_import_operations():
    for module, imports in [*_in("backends"), *_in("core")]:
        if ".operations" in module or module in {"gpu_tool.backends.renderdoc.worker", "gpu_tool.backends.tools"}:
            continue
        assert not {name for name in imports if ".operations." in name}, module


def _handled_actions(module) -> set[str]:
    handled = set()
    for node in ast.walk(ast.parse(Path(module.__file__).read_text(encoding="utf-8"))):
        if isinstance(node, ast.Compare) and isinstance(node.left, ast.Name) and node.left.id == "action":
            for op, value in zip(node.ops, node.comparators):
                if isinstance(op, ast.Eq) and isinstance(value, ast.Constant):
                    handled.add(value.value)
                elif isinstance(op, ast.In) and isinstance(value, (ast.Set, ast.Tuple, ast.List)):
                    handled |= {item.value for item in value.elts if isinstance(item, ast.Constant)}
    return handled


def _catalog() -> dict[str, set[str]]:
    catalog: dict[str, set[str]] = {}
    for operation in OPERATIONS:
        namespace, action = operation["name"].split(".")
        catalog.setdefault(namespace, set()).add(action)
    return catalog


def test_each_namespace_handles_exactly_its_catalog_actions():
    # Some of RenderDoc's modules handle what needs a replay and delegate the rest to the shared module.
    shared = {"device": device, "metric": metric, "nvidia": nvidia, "session": session, "system": system, "trace": trace}
    catalog = _catalog()
    modules = {**tools.RUNTIME.modules, **renderdoc_worker.RUNTIME.modules}
    assert set(modules) == set(catalog)
    for namespace, module in modules.items():
        assert inspect.iscoroutinefunction(module.dispatch), module.__name__
        handled = _handled_actions(module) | (_handled_actions(shared[namespace]) if namespace in shared else set())
        assert handled == catalog[namespace], namespace


@pytest.mark.parametrize("missing", ["", "no library"])
def test_every_operation_is_routed_to_a_worker_that_handles_it(monkeypatch, missing):
    monkeypatch.setattr(workers, "renderdoc_missing", lambda: missing)
    handled = {namespace: _handled_actions(module) for namespace, module in tools.RUNTIME.modules.items()}
    replays = set(renderdoc_worker.RUNTIME.modules)
    refused = set()
    for operation in OPERATIONS:
        namespace, action = operation["name"].split(".")
        try:
            spec = workers.route(operation["name"])
        except workers.BackendUnavailable:
            refused.add(operation["name"])
            continue
        assert namespace in replays if spec is workers.RENDERDOC else action in handled[namespace], operation["name"]
        assert not (missing and spec is workers.RENDERDOC), operation["name"]
    assert bool(refused) is bool(missing)
    assert not {name for name in refused if name.startswith("artifact.")}
