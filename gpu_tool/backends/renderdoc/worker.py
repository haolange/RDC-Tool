"""The RenderDoc worker: loads the native library, holds replay sessions and serves the operations on them."""

from __future__ import annotations

from types import MappingProxyType
from typing import Any, Dict

from gpu_tool.backends.renderdoc import live_state, preview_sync, remote_target, replay_access, session_recovery
from gpu_tool.backends.renderdoc.operations import (
    buffer,
    capture,
    event,
    export,
    mesh,
    metric,
    pipeline,
    renderdoc,
    resource,
    session,
    shader,
    shader_debug,
    system,
    texture,
    vfs,
)
from gpu_tool.context_snapshot import normalize_context_id
from gpu_tool.core import dispatch, envelope, oplog, worker_state
from gpu_tool.core.catalog import OPERATION_INDEX
from gpu_tool.core.operations import artifact
from gpu_tool.core.worker_runtime import OperationScope, WorkerRuntime, start_worker_state
from gpu_tool.native.renderdoc import renderdoc_api, runtime_identity
from gpu_tool.native.renderdoc.event_graph import EventGraphService
from gpu_tool.native.renderdoc.library import bootstrap_renderdoc_runtime
from gpu_tool.native.renderdoc.patch_engine import PatchEngine
from gpu_tool.native.renderdoc.perf_service import PerfService
from gpu_tool.native.renderdoc.pipeline_service import PipelineService
from gpu_tool.native.renderdoc.render_service import RenderService
from gpu_tool.native.renderdoc.session_manager import SessionManager
from gpu_tool.runtime_paths import binaries_root, binding_module_name, pymodules_dir

# Operations that open, close or synchronise the preview themselves.
_PREVIEW_MANAGED_OPERATIONS = frozenset({
    "session.open_preview",
    "session.close_preview",
    "session.observe",
    "session.get_replay_events",
    "capture.open_replay",
    "event.set_active",
    "capture.set_frame",
    "session.get_context",
    "session.select_session",
    "session.resume",
})
# Releasing native resources stays available when the loaded library is not the configured one.
_CLEANUP_OPERATIONS = frozenset({"system.shutdown", "capture.close_replay", "renderdoc.disconnect"})


class _ReplayScope(OperationScope):
    """Recovers the context's sessions, proves what a rejected operation left untouched and keeps the preview current."""

    def __init__(self, operation: str, args: Dict[str, Any], context_id: str) -> None:
        self._operation = operation
        self._context_id = context_id
        self._parent = renderdoc_api.CURRENT_EFFECT_SCOPE.get()
        self._evidence = replay_access._event_rejection_snapshot(str(args.get("session_id") or ""))
        self._token = renderdoc_api.CURRENT_EFFECT_SCOPE.set(self._evidence)

    async def prepare(self) -> None:
        if self._context_id not in live_state._runtime.hydrated_contexts:
            replay_access._event_effect_attempted()
        await session_recovery.ensure_context_ready(self._context_id)

    async def settle(self, payload: Dict[str, Any]) -> None:
        error = payload.get("error")
        if not payload.get("ok") and isinstance(error, dict):
            checked = replay_access._qualify_claimed_preservation(
                envelope.failure(error.get("message", ""), code=error.get("code", "runtime_error"),
                                 category=error.get("category", "runtime"), details=error.get("details") or {}),
                self._evidence, self._evidence.get("session_id", ""))
            error.update(code=checked.code, category=checked.category, message=checked.message, details=checked.details)
        if payload.get("ok") and self._operation not in _PREVIEW_MANAGED_OPERATIONS:
            await preview_sync._auto_sync_preview_if_enabled(self._context_id)

    def close(self) -> None:
        if self._parent is not None and self._evidence.get("effects_attempted"):
            self._parent["effects_attempted"] = True
        renderdoc_api.CURRENT_EFFECT_SCOPE.reset(self._token)


class RenderDocRuntime(WorkerRuntime):
    async def startup(self) -> None:
        if live_state._runtime_bootstrapped:
            return
        start_worker_state()
        bootstrap = bootstrap_renderdoc_runtime(probe_import=False)
        binding_path = bootstrap.pymodules_dir / binding_module_name()
        if not binding_path.is_file():
            oplog.record_log("warning", f"renderdoc runtime missing: {binding_path}")
        for item in bootstrap.loader_errors:
            oplog.record_log("warning", f"renderdoc bootstrap warning: {item}")

        live_state._session_manager = SessionManager()
        live_state._event_graph_service = EventGraphService()
        live_state._render_service = RenderService()
        live_state._pipeline_service = PipelineService()
        live_state._perf_service = PerfService()
        live_state._patch_engine = PatchEngine()
        live_state._runtime.hydrated_contexts.clear()
        live_state._runtime_bootstrapped = True

    async def shutdown(self) -> None:
        if not live_state._runtime_bootstrapped:
            return
        context_ids = sorted(
            {normalize_context_id(item) for item in worker_state.context_states}
            | {normalize_context_id(item) for item in worker_state.context_snapshots}
            | {normalize_context_id(item) for item in live_state._runtime.previews}
            | {worker_state.current_context_id()}
        )
        for context_id in context_ids:
            preview = preview_sync._preview_state_value(context_id)
            await preview_sync._close_preview_binding(context_id)
            if preview.get("enabled"):
                preview_sync._store_preview_state(context_id, preview_sync._preview_update_payload(
                    context_id, preview, enabled=True, state_name="stale", last_error=""))
        for debug_id in list(live_state._runtime.shader_debugs):
            handle = live_state._runtime.shader_debugs.pop(debug_id)
            try:
                live_state._session_manager.get_controller(handle.session_id).FreeTrace(handle.trace)
            except Exception:
                pass
        if live_state._session_manager is not None:
            if live_state._patch_engine is not None:
                for session_id in list(live_state._runtime.replays):
                    try:
                        await live_state._patch_engine.revert_all(session_id, live_state._session_manager)
                    except Exception:
                        pass
            live_state._runtime.shader_replacements.clear()
            live_state._runtime.restored_shader_sessions.clear()
            for info in list(live_state._session_manager.list_sessions()):
                try:
                    await live_state._session_manager.close_session(info.session_id)
                except Exception:
                    pass
        for remote_id in list(live_state._runtime.remotes):
            handle = live_state._runtime.remotes.pop(remote_id)
            try:
                await renderdoc_api._offload(remote_target._disconnect_remote_handle_sync, handle)
            except Exception:
                pass
        live_state._runtime.session_owned_remotes.clear()
        live_state._runtime.consumed_remotes.clear()
        live_state._runtime.previews.clear()
        live_state._runtime.hydrated_contexts.clear()
        worker_state.context_snapshots.clear()
        worker_state.context_states.clear()
        live_state._runtime_bootstrapped = False
        oplog.record_log("info", "GPU Tool worker shutdown complete")

    def identity(self) -> Dict[str, Any]:
        binaries = binaries_root()
        return {
            "binaries_dir": str(binaries.resolve()),
            "pymodules_dir": str(pymodules_dir().resolve()),
            "source_manifest": str((binaries / "manifest.runtime.json").resolve()),
            "loaded_runtime": runtime_identity.loaded_runtime_identity(binaries, pymodules_dir()),
        }

    def refusal(self, operation: str) -> str:
        if operation in _CLEANUP_OPERATIONS:
            return ""
        loaded = runtime_identity.loaded_runtime_identity(binaries_root(), pymodules_dir())
        return "Loaded RenderDoc paths differ from the configured runtime" if loaded["status"] == "mismatch" else ""

    def has_capability(self, name: str) -> bool:
        return live_state._runtime.enable_remote if name == "remote" else True

    def scope(self, operation: str, args: Dict[str, Any], context_id: str) -> OperationScope:
        return _ReplayScope(operation, args, context_id)

    async def run(self, operation: str, args: Dict[str, Any]) -> envelope.Outcome:
        if "lifecycle" in (OPERATION_INDEX[operation].get("effects") or ()):
            return await super().run(operation, args)
        async with replay_access._replay_operation_health(operation):
            return await super().run(operation, args)


RUNTIME = RenderDocRuntime(MappingProxyType({
    module.__name__.rsplit(".", 1)[1]: module
    for module in (artifact, buffer, capture, event, export, mesh, metric, pipeline, renderdoc, resource, session,
                   shader, shader_debug, system, texture, vfs)
}))


async def dispatch_operation(operation: str, args: Dict[str, Any] | None = None, **call: Any) -> Dict[str, Any]:
    """Run an operation in this worker; `vfs.*` re-enters it for the reads it is made of."""
    return await dispatch.dispatch_operation(RUNTIME, operation, args, **call)
