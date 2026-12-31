"""What one kind of worker contributes to the shared operation execution."""

from __future__ import annotations

from types import ModuleType
from typing import Any, Dict, Mapping

from gpu_tool.core import envelope, oplog, settings, worker_state
from gpu_tool.runtime_paths import ensure_runtime_dirs


class OperationScope:
    """Surrounds one operation. A backend that tracks native state overrides the steps it needs."""

    async def prepare(self) -> None:
        """Make the context usable before the operation runs."""

    async def settle(self, payload: Dict[str, Any]) -> None:
        """Verify or complete the envelope before it is recorded and returned."""

    def close(self) -> None:
        """Release what the scope installed; runs on success, failure and cancellation."""


class WorkerRuntime:
    """The operations a worker serves, by namespace, and the state it owns while running."""

    def __init__(self, modules: Mapping[str, ModuleType]) -> None:
        self.modules = modules
        self._started = False

    async def startup(self) -> None:
        if not self._started:
            start_worker_state()
            self._started = True

    async def shutdown(self) -> None:
        """Release everything the worker holds; context records stay for the next worker."""
        self._started = False

    def identity(self) -> Dict[str, Any]:
        """Facts about the loaded native runtime, reported with every reply."""
        return {}

    def refusal(self, operation: str) -> str:
        """Why this worker must not run, or no longer vouches for, the operation; empty when it may."""
        return ""

    def has_capability(self, name: str) -> bool:
        return False

    def scope(self, operation: str, args: Dict[str, Any], context_id: str) -> OperationScope:
        return OperationScope()

    async def run(self, operation: str, args: Dict[str, Any]) -> envelope.Outcome:
        namespace, action = operation.split(".")
        return await self.modules[namespace].dispatch(action, args)


def start_worker_state() -> None:
    ensure_runtime_dirs()
    settings.load()
    worker_state.logs.clear()
    worker_state.context_states.clear()
    worker_state.context_snapshots.clear()
    oplog.record_log("info", "GPU Tool worker initialized")
