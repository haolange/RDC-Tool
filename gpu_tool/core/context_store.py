"""Context state and snapshot records as every worker of a context reads and writes them.

The files are the shared truth: operations of one context run one at a time, but
in whichever worker owns them, so a worker drops its cached copy when another
process replaced the file since (``refresh``). A backend with live handles
registers ``live_view`` to project them over the recorded snapshot.
"""

from __future__ import annotations

import copy
from pathlib import Path
from typing import Any, Callable, Dict, Optional, Sequence

from gpu_tool import context_snapshot, daemon_state
from gpu_tool.context_snapshot import (
    context_snapshot_path,
    default_context_snapshot,
    merge_recent_artifacts,
    normalize_context_id,
    normalize_context_snapshot,
    normalize_preview_state,
    save_context_snapshot,
)
from gpu_tool.core import settings, worker_state
from gpu_tool.errors import CoreError
from gpu_tool.runtime_state import (
    clear_context_state,
    context_state_path,
    default_context_state,
    list_context_ids,
    load_context_state,
    save_context_state,
)

LiveView = Callable[[Dict[str, Any], Dict[str, Any], str], Dict[str, Any]]
live_view: Optional[LiveView] = None
_seen_files: Dict[Path, tuple[int, int, int] | None] = {}


def _context(context_id: Optional[str]) -> str:
    return normalize_context_id(context_id or worker_state.current_context_id())


def normalize_backend(value: Any, *, default: str = "local") -> str:
    backend = str(value or default).strip().lower()
    return backend if backend in {"local", "remote"} else default


def _file_version(path: Path) -> tuple[int, int, int] | None:
    try:
        stat = path.stat()
    except FileNotFoundError:
        return None
    return stat.st_ino, stat.st_mtime_ns, stat.st_size


def _note_file(path: Path) -> None:
    _seen_files[path] = _file_version(path)


def refresh(context_id: Optional[str] = None) -> None:
    """Reload the records whose file another process has replaced since this worker last read or wrote it."""
    ctx = _context(context_id)

    def replaced(path: Path) -> bool:
        return path in _seen_files and _seen_files[path] != _file_version(path)

    if replaced(context_state_path(ctx)):
        worker_state.context_states.pop(ctx, None)
        if context_state_path(ctx).is_file():
            context_state(ctx)
    if replaced(context_snapshot_path(ctx)):
        worker_state.context_snapshots.pop(ctx, None)
        worker_state.context_snapshots[ctx] = _recorded_snapshot(ctx)


def occupying_context_ids() -> set[str]:
    return {normalize_context_id(item) for item in daemon_state.list_occupying_context_ids()}


def ensure_capacity(context_id: Optional[str] = None) -> None:
    ctx = _context(context_id)
    if context_state_path(ctx).is_file() or ctx in worker_state.context_states:
        return
    max_contexts = int(settings.runtime_limits()["max_contexts"])
    occupying = occupying_context_ids()
    if ctx in occupying or len(occupying) < max_contexts:
        return
    raise CoreError(
        code="context_limit_exceeded",
        message=f"Context limit exceeded for {ctx}",
        category="runtime",
        details={
            "context_id": ctx,
            "max_contexts": max_contexts,
            "occupying_contexts": sorted(occupying),
            "known_contexts": sorted({normalize_context_id(item) for item in list_context_ids()}),
        },
    )


def context_state(context_id: Optional[str] = None) -> Dict[str, Any]:
    ctx = _context(context_id)
    state = worker_state.context_states.get(ctx)
    if not isinstance(state, dict):
        path = context_state_path(ctx)
        if path.is_file():
            _note_file(path)
            state = load_context_state(ctx, limits=settings.runtime_limits())
        else:
            ensure_capacity(ctx)
            state = default_context_state(ctx, limits=settings.runtime_limits())
    state["limits"] = {**dict(state.get("limits") or {}), **settings.runtime_limits()}
    worker_state.context_states[ctx] = state
    return state


def store_state(state: Dict[str, Any], context_id: Optional[str] = None) -> Dict[str, Any]:
    ctx = _context(context_id)
    saved = save_context_state(state, ctx, limits=settings.runtime_limits())
    _note_file(context_state_path(ctx))
    worker_state.context_states[ctx] = saved
    return saved


def update_config(overrides: Dict[str, Any], context_id: Optional[str] = None) -> Dict[str, Any]:
    """Apply configuration to this worker and record it for the context's other workers and restarts."""
    applied = settings.apply(overrides)
    state = context_state(context_id)
    merged = dict(state.get("config_overrides") or {})
    for key, value in overrides.items():
        merged[key] = {**merged.get(key, {}), **value} if isinstance(value, dict) else value
    state["config_overrides"] = merged
    worker_state.config_overrides = copy.deepcopy(store_state(state, context_id)["config_overrides"])
    return applied


def sync_config(context_id: Optional[str] = None) -> None:
    """Follow the context's recorded configuration when another worker changed or cleared it."""
    recorded = context_state(context_id).get("config_overrides") or {}
    if recorded != worker_state.config_overrides:
        settings.load()
        settings.apply(recorded)
        worker_state.config_overrides = copy.deepcopy(recorded)


def sync_metrics(context_id: Optional[str] = None) -> Dict[str, Any]:
    ctx = _context(context_id)
    state = context_state(ctx)
    metrics = dict(state.get("metrics") or {})
    metrics["active_session_count"] = len([item for item in state.get("sessions", {}).values() if isinstance(item, dict)])
    metrics["active_capture_count"] = len([item for item in state.get("captures", {}).values() if isinstance(item, dict)])
    state["metrics"] = metrics
    return store_state(state, ctx)


def select_session(state: Dict[str, Any], session_id: str = "", *, capture_file_id: str = "") -> Dict[str, Any]:
    """Point the state at the wanted session and capture, falling back to one it still records."""
    sessions = state.get("sessions", {})
    captures = state.get("captures", {})
    chosen_session_id = str(session_id or state.get("current_session_id") or "").strip()
    chosen_capture_id = str(capture_file_id or state.get("current_capture_file_id") or "").strip()
    if chosen_session_id and chosen_session_id not in sessions:
        chosen_session_id = ""
    if not chosen_session_id and sessions:
        chosen_session_id = next(iter(sessions.keys()))
    if chosen_capture_id and chosen_capture_id not in captures:
        chosen_capture_id = ""
    if chosen_session_id and not chosen_capture_id:
        chosen_capture_id = str((sessions.get(chosen_session_id) or {}).get("capture_file_id") or "")
    if not chosen_capture_id and captures:
        chosen_capture_id = next(iter(captures.keys()))
    state["current_session_id"] = chosen_session_id
    state["current_capture_file_id"] = chosen_capture_id
    selected_session = sessions.get(chosen_session_id) if isinstance(sessions, dict) and chosen_session_id else None
    if isinstance(selected_session, dict):
        state["backend"] = normalize_backend(selected_session.get("backend_type"),
                                             default=str(state.get("backend") or "local"))
    return state


def _infer_backend(snapshot: Dict[str, Any], state: Dict[str, Any]) -> str:
    backend = normalize_backend(state.get("backend"), default="")
    if backend:
        return backend
    runtime_payload = snapshot.get("runtime") if isinstance(snapshot.get("runtime"), dict) else {}
    remote_payload = snapshot.get("remote") if isinstance(snapshot.get("remote"), dict) else {}
    if str(runtime_payload.get("backend_type") or "").strip() == "remote":
        return "remote"
    if str(remote_payload.get("state") or "none").strip() != "none":
        return "remote"
    return "local"


def _project_backend(snapshot: Dict[str, Any], state: Dict[str, Any]) -> None:
    snapshot["backend"] = state["backend"] = _infer_backend(snapshot, state)


def _recorded_snapshot(ctx: str) -> Dict[str, Any]:
    recorded = worker_state.context_snapshots.get(ctx)
    if not isinstance(recorded, dict):
        _note_file(context_snapshot_path(ctx))
        recorded = context_snapshot.load_context_snapshot(ctx, retention=settings.snapshot_retention())
    return normalize_context_snapshot(recorded, ctx, retention=settings.snapshot_retention())


def snapshot(context_id: Optional[str] = None) -> Dict[str, Any]:
    """The context snapshot, seen through this worker's live handles when it has any."""
    ctx = _context(context_id)
    current = _recorded_snapshot(ctx)
    state = context_state(ctx)
    if live_view is not None:
        current = live_view(current, state, ctx)
    _project_backend(current, state)
    store_state(state, ctx)
    worker_state.context_snapshots[ctx] = current
    return current


def store_snapshot(snapshot: Dict[str, Any], context_id: Optional[str] = None) -> Dict[str, Any]:
    ctx = _context(context_id)
    normalized = save_context_snapshot(snapshot, ctx, retention=settings.snapshot_retention())
    _note_file(context_snapshot_path(ctx))
    worker_state.context_snapshots[ctx] = normalized
    return normalized


def sync_snapshot_from_state(context_id: Optional[str] = None) -> Dict[str, Any]:
    """Rewrite the snapshot's current session, capture and preview from the state records."""
    ctx = _context(context_id)
    state = select_session(context_state(ctx))
    sessions = state.get("sessions", {})
    captures = state.get("captures", {})
    current_session = sessions.get(state.get("current_session_id")) if isinstance(sessions, dict) else None
    current_capture = captures.get(state.get("current_capture_file_id")) if isinstance(captures, dict) else None
    current = _recorded_snapshot(ctx)
    if isinstance(current_session, dict):
        current["runtime"].update(
            {
                "session_id": str(current_session.get("session_id") or ""),
                "capture_file_id": str(current_session.get("capture_file_id") or ""),
                "frame_index": int(current_session.get("frame_index") or 0),
                "active_event_id": int(current_session.get("active_event_id") or 0),
                "backend_type": str(current_session.get("backend_type") or "none"),
            }
        )
    elif isinstance(current_capture, dict):
        current["runtime"].update(
            {
                "session_id": "",
                "capture_file_id": str(current_capture.get("capture_file_id") or ""),
                "frame_index": 0,
                "active_event_id": 0,
                "backend_type": "none",
            }
        )
    else:
        current["runtime"] = default_context_snapshot(ctx).get("runtime", {})
    _project_backend(current, state)
    current["preview"] = normalize_preview_state(
        state.get("preview"),
        backend=str(current.get("backend") or state.get("backend") or "local"),
    )
    store_state(state, ctx)
    return store_snapshot(current, ctx)


def reset_context(context_id: Optional[str] = None) -> Dict[str, Any]:
    ctx = _context(context_id)
    clear_context_state(ctx)
    _note_file(context_state_path(ctx))
    worker_state.context_states.pop(ctx, None)
    return store_snapshot(default_context_snapshot(ctx), ctx)


def append_artifacts(artifacts: Sequence[Dict[str, Any]], source_tool: str, *, context_id: Optional[str] = None) -> None:
    if artifacts:
        store_snapshot(merge_recent_artifacts(snapshot(context_id), artifacts, source_tool=source_tool,
                                              retention=settings.snapshot_retention()), context_id)


def sync_focus(operation: str, args: Dict[str, Any], *, context_id: Optional[str] = None) -> None:
    """Remember the pixel, resource and shader the last successful operation looked at."""
    focus: Dict[str, Any] = {}
    if operation == "texture.get_pixel_history" and args.get("x") is not None and args.get("y") is not None:
        focus["pixel"] = {"x": int(args.get("x") or 0), "y": int(args.get("y") or 0)}
        if isinstance(args.get("target"), dict):
            focus["pixel"]["target"] = dict(args["target"])
    resource_id = args.get("resource_id") or args.get("texture_id")
    if resource_id:
        focus["resource_id"] = str(resource_id)
    if args.get("shader_id"):
        focus["shader_id"] = str(args["shader_id"])
    if focus:
        current = snapshot(context_id)
        current["focus"].update(focus)
        store_snapshot(current, context_id)
