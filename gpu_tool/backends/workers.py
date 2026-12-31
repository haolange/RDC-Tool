"""Which worker process serves an operation, and whether this host can run that worker.

One worker exists per vendor library that has to be loaded into a process, so a
crash inside one library never reaches the others; everything that loads none
shares the tools worker.
"""

from __future__ import annotations

from gpu_tool.host.worker_process import WorkerSpec
from gpu_tool.native.renderdoc.runtime_identity import native_manifest_status
from gpu_tool.runtime_paths import binding_module_name, pymodules_dir, tools_root


class BackendUnavailable(RuntimeError):
    """This host cannot run the worker the operation needs; nothing was started."""

    code = "backend_unavailable"
    category = "capability"

    def __init__(self, backend: str, message: str) -> None:
        super().__init__(message)
        self.backend = backend


def renderdoc_missing() -> str:
    """Why this host has no RenderDoc library to load; empty when it has one."""
    binding = pymodules_dir() / binding_module_name()
    return "" if binding.is_file() else f"RenderDoc is not installed for this host: {binding} does not exist"


def _verify_renderdoc() -> None:
    native = native_manifest_status(tools_root())
    if native["status"] == "invalid":
        raise RuntimeError(f"Native runtime integrity failed before worker startup: {native['reason']}")


RENDERDOC = WorkerSpec("renderdoc", "gpu_tool.backends.renderdoc.worker", holds_sessions=True, verify=_verify_renderdoc)
TOOLS = WorkerSpec("tools", "gpu_tool.backends.tools")
WORKERS = (RENDERDOC, TOOLS)

_RENDERDOC_NAMESPACES = frozenset({
    "buffer", "capture", "event", "export", "graph", "mesh", "metric", "pipeline", "renderdoc", "resource", "session", "shader",
    "shader_debug", "texture", "vfs",
})
# The system operations that report on or change the RenderDoc runtime itself.
_RENDERDOC_SYSTEM = frozenset({
    "system.init", "system.shutdown", "system.get_version", "system.get_capabilities", "system.get_runtime_metrics",
    "system.healthcheck",
})
# Operations on the context record keep working on a host without RenderDoc.
_CONTEXT_OPERATIONS = frozenset({
    "session.get_context", "session.create_context", "session.list_contexts", "session.update_context",
    "session.list_sessions", "session.clear_context", "system.get_runtime_metrics", "system.healthcheck",
})


def route(operation: str) -> WorkerSpec:
    if operation.partition(".")[0] not in _RENDERDOC_NAMESPACES and operation not in _RENDERDOC_SYSTEM:
        return TOOLS
    missing = renderdoc_missing()
    if not missing:
        return RENDERDOC
    if operation in _CONTEXT_OPERATIONS:
        return TOOLS
    raise BackendUnavailable(RENDERDOC.name, f"{operation} needs RenderDoc. {missing}")
