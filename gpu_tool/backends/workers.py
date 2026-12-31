"""Which worker process serves an operation, and whether this host can run that worker.

One worker exists per vendor library that has to be loaded into a process, so a
crash inside one library never reaches the others; everything that loads none
shares the tools worker.
"""

from __future__ import annotations

from gpu_tool.core.catalog import OPERATION_INDEX
from gpu_tool.errors import CoreError
from gpu_tool.host.worker_process import WorkerSpec
from gpu_tool.native.renderdoc.runtime_identity import native_manifest_status
from gpu_tool.runtime_paths import binding_module_name, pymodules_dir, renderdoc_unsupported_reason, tools_root


class BackendUnavailable(RuntimeError):
    """This host cannot run the worker the operation needs; nothing was started."""

    code = "backend_unavailable"
    category = "capability"

    def __init__(self, backend: str, message: str) -> None:
        super().__init__(message)
        self.backend = backend


def renderdoc_missing() -> str:
    """Why this host has no RenderDoc library to load; empty when it has one."""
    unsupported = renderdoc_unsupported_reason()
    if unsupported:
        return unsupported
    binding = pymodules_dir() / binding_module_name()
    return "" if binding.is_file() else f"RenderDoc is not installed for this host: {binding} does not exist"


def session_needs_renderdoc(session_id: str) -> CoreError:
    """Replay sessions live in the RenderDoc worker; asked for one, any other worker answers with this."""
    return CoreError(code=BackendUnavailable.code, category=BackendUnavailable.category, details={"session_id": session_id},
                     message=f"This operation needs RenderDoc for a replay session. {renderdoc_missing()}".rstrip())


def _verify_renderdoc() -> None:
    native = native_manifest_status(tools_root())
    if native["status"] == "invalid":
        raise RuntimeError(f"Native runtime integrity failed before worker startup: {native['reason']}")


RENDERDOC = WorkerSpec("renderdoc", "gpu_tool.backends.renderdoc.worker", holds_sessions=True, verify=_verify_renderdoc)
TOOLS = WorkerSpec("tools", "gpu_tool.backends.tools")
WORKERS = (RENDERDOC, TOOLS)

# Records about live sessions belong to the worker that holds them; without one the tools worker keeps them.
_SESSION_RECORD_OPERATIONS = frozenset({
    "session.get_context", "session.create_context", "session.list_contexts", "session.update_context",
    "session.list_sessions", "session.clear_context", "system.get_runtime_metrics", "system.healthcheck",
})


def route(operation: str) -> WorkerSpec:
    """The worker for an operation; an unknown one goes to the tools worker, which reports it."""
    definition = OPERATION_INDEX.get(operation)
    backends = definition["backends"] if definition else []
    if RENDERDOC.name not in backends and operation not in _SESSION_RECORD_OPERATIONS:
        return TOOLS
    missing = renderdoc_missing()
    if not missing:
        return RENDERDOC
    if backends != [RENDERDOC.name]:
        return TOOLS
    raise BackendUnavailable(RENDERDOC.name, f"{operation} needs RenderDoc. {missing}")
