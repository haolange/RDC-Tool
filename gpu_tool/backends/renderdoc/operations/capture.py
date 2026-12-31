"""capture.* operations."""

from __future__ import annotations

import base64
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List

from gpu_tool import coerce, progress
from gpu_tool.backends.renderdoc import (
    context_records,
    devices,
    gpu_identity,
    live_state,
    preview_sync,
    remote_records,
    remote_session,
    replay_access,
    session_recovery,
    visual_target,
)
from gpu_tool.backends.renderdoc.operations import pipeline as pipeline_ops
from gpu_tool.core import context_store, envelope, oplog, worker_state
from gpu_tool.errors import CoreError
from gpu_tool.models import _new_id
from gpu_tool.native.renderdoc import action_index, renderdoc_api
from gpu_tool.native.renderdoc.native_values import enum_label


_REPLAY_FACTS = ("set_frame", "get_frame_info", "get_api_properties")


async def _read_replay(action: str, session_id: str, args: Dict[str, Any]) -> envelope.Outcome:
    await replay_access._ensure_live_session(session_id)
    replay = replay_access._get_replay_handle(session_id)
    controller = await replay_access._get_controller(session_id)

    if action == "set_frame":
        replay.frame_index = coerce._as_int(args.get("frame_index"), 0)
        roots = await renderdoc_api._offload(controller.GetRootActions)
        active_event_id = await visual_target._pick_previewable_default_event_id(
            session_id,
            roots,
            fallback_event_id=action_index._pick_default_event_id(roots),
        )
        replay.active_event_id = active_event_id
        context_records._set_context_frame(session_id, replay.frame_index, active_event_id)
        await preview_sync._auto_sync_preview_if_enabled(worker_state.current_context_id())
        return envelope.success(active_event_id=active_event_id)

    if action == "get_frame_info":
        roots = await renderdoc_api._offload(controller.GetRootActions)
        flat = action_index._flatten_actions(roots)
        drawcalls = 0
        markers = 0
        for action_obj in flat:
            flags = action_index._map_action_flags(getattr(action_obj, "flags", 0))
            if flags.get("is_draw"):
                drawcalls += 1
            if flags.get("is_marker"):
                markers += 1
        frame_info = {
            "frame_index": replay.frame_index,
            "event_range": {
                "start": int(getattr(flat[0], "eventId", 0)) if flat else 0,
                "end": int(getattr(flat[-1], "eventId", 0)) if flat else 0,
            },
            "drawcall_count": drawcalls,
            "marker_count": markers,
        }
        return envelope.success(frame_info=frame_info)

    if action == "get_api_properties":
        props = await renderdoc_api._offload(controller.GetAPIProperties)
        api_properties = {
            "pipeline_type": enum_label(props.pipelineType),
            "local_renderer": enum_label(props.localRenderer),
            "shader_debugging": bool(getattr(props, "shaderDebugging", False)),
        }
        return envelope.success(api_properties=api_properties)

    return envelope.failure(f"Unsupported capture action: {action}", code="runtime_error")


async def _scan_common_issues(session_id: str, args: Dict[str, Any]) -> envelope.Outcome:
    state_result = await pipeline_ops.dispatch("get_state", {"session_id": session_id})
    if not state_result.ok:
        return state_result
    summary = state_result.data.get("pipeline_state", {})
    issues: List[Dict[str, Any]] = []

    rt_count = len(summary.get("render_targets", []))
    if rt_count == 0:
        issues.append({"severity": "error", "check": "render_targets", "message": "No render targets bound."})
    if not summary.get("shaders"):
        issues.append({"severity": "warn", "check": "shaders", "message": "No shader is bound at active event."})
    if not summary.get("topology"):
        issues.append({"severity": "warn", "check": "topology", "message": "Primitive topology is empty."})
    severity = str(args.get("severity_min", "info"))
    levels = {"info": 0, "warn": 1, "warning": 1, "error": 2}
    if severity not in levels:
        return envelope.failure("Unknown severity_min", code="validation_error")
    issues = [issue for issue in issues if levels[issue["severity"]] >= levels[severity]]
    return envelope.success(issues=issues, suggestions=["Check active event", "Verify drawcall context"] if coerce._as_bool(args.get("include_suggestions"), True) else [])


@replay_access._guard_rejection
async def dispatch(action: str, args: Dict[str, Any]) -> envelope.Outcome:
    if action == "open_file":
        coerce._require(args, "file_path")
        file_path = str(args["file_path"])
        read_only = coerce._as_bool(args.get("read_only"), True)
        path = Path(file_path)
        if not path.is_file():
            return envelope.failure(f"Capture file not found: {file_path}", code="capture_file_not_found", category="validation",
                                    details={"failure_stage": "validate_capture_file", "effects_attempted": False, "context_preserved": True})
        state = context_store.context_state(worker_state.current_context_id())
        limits = dict(state.get("limits") or {})
        file_meta = context_records._capture_file_metadata(str(path))
        if int(file_meta.get("file_size_bytes") or 0) > int(limits.get("max_capture_size_bytes") or 0):
            metrics = dict(state.get("metrics") or {})
            metrics["rejection_count"] = int(metrics.get("rejection_count") or 0) + 1
            state["metrics"] = metrics
            context_store.store_state(state, worker_state.current_context_id())
            return envelope.failure(
                f"Capture file exceeds limit: {file_path}",
                code="capture_file_too_large",
                category="runtime",
                details={
                    "file_path": str(path),
                    "file_size_bytes": int(file_meta.get("file_size_bytes") or 0),
                    "max_capture_size_bytes": int(limits.get("max_capture_size_bytes") or 0),
                },
            )
        if len(state.get("captures", {})) >= int(limits.get("max_capture_files") or 1):
            metrics = dict(state.get("metrics") or {})
            metrics["rejection_count"] = int(metrics.get("rejection_count") or 0) + 1
            state["metrics"] = metrics
            context_store.store_state(state, worker_state.current_context_id())
            return envelope.failure(
                "Capture file limit exceeded",
                code="capture_limit_exceeded",
                category="runtime",
                details={
                    "max_capture_files": int(limits.get("max_capture_files") or 0),
                    "active_capture_count": len(state.get("captures", {})),
                },
            )
        oplog.progress(
            "capture_file_validated",
            "Capture file validated",
            progress_pct=0.1,
            details={
                "file_path": str(path),
                "file_size_bytes": int(file_meta.get("file_size_bytes") or 0),
            },
        )
        driver = ""
        try:
            rd = renderdoc_api._get_rd()
            cap = await renderdoc_api._offload(rd.OpenCaptureFile)
            status = await renderdoc_api._offload(cap.OpenFile, str(path), "", None)
            renderdoc_api._check_status(status, "OpenFile")
            try:
                if hasattr(cap, "DriverName"):
                    driver = str(await renderdoc_api._offload(cap.DriverName) or "")
            finally:
                if hasattr(cap, "CloseFile"):
                    await renderdoc_api._offload(cap.CloseFile)
                elif hasattr(cap, "Shutdown"):
                    await renderdoc_api._offload(cap.Shutdown)
        except Exception:
            driver = ""

        capture_file_id = _new_id("capf")
        live_state._runtime.captures[capture_file_id] = live_state.CaptureFileHandle(
            capture_file_id=capture_file_id,
            file_path=str(path),
            read_only=read_only,
            driver=driver,
        )
        context_records._set_context_capture_file(capture_file_id)
        return envelope.success(context_id=worker_state.current_context_id(), capture_file_id=capture_file_id, driver=driver)

    if action == "close_file":
        coerce._require(args, "capture_file_id")
        capture_file_id = str(args["capture_file_id"])
        if capture_file_id not in live_state._runtime.captures:
            return envelope.failure(f"Unknown capture_file_id: {capture_file_id}", code="capture_file_not_found", category="validation",
                                    details={"failure_stage": "validate_capture_id", "effects_attempted": False, "context_preserved": True})
        dependent_session_ids = replay_access._capture_dependent_session_ids(capture_file_id)
        if dependent_session_ids:
            return envelope.failure(
                f"Capture file still in use: {capture_file_id}",
                code="capture_file_in_use",
                category="runtime",
                details={
                    "capture_file_id": capture_file_id,
                    "dependent_session_ids": dependent_session_ids,
                    "dependent_session_count": len(dependent_session_ids),
                },
            )
        live_state._runtime.captures.pop(capture_file_id, None)
        context_records._clear_context_capture_file(capture_file_id)
        return envelope.success()

    if action == "get_thumbnail":
        from gpu_tool.native.renderdoc.capture_queries import read_thumbnail
        coerce._require(args, "capture_file_id")
        handle = live_state._runtime.captures.get(str(args["capture_file_id"]))
        if handle is None:
            return envelope.failure("Unknown capture_file_id", code="capture_not_found")
        image_format = str(args.get("format", "png")).lower()
        max_size = int(args.get("max_size", 256))
        if image_format not in {"png", "jpg"} or not 1 <= max_size <= 2048:
            return envelope.failure("Invalid thumbnail format or size", code="validation_error")
        data = await renderdoc_api._offload(read_thumbnail, renderdoc_api._get_rd(), handle.file_path, image_format, max_size)
        if not data:
            return envelope.failure("Capture has no embedded thumbnail", code="thumbnail_unavailable")
        result = {"capture_file_id": str(args["capture_file_id"]), "format": image_format,
                  "byte_size": len(data), "source": "embedded_capture_thumbnail"}
        if args.get("output_path"):
            path = Path(str(args["output_path"]))
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(data)
            result["saved_path"] = str(path)
        else:
            result["base64"] = base64.b64encode(data).decode("ascii")
        return envelope.success(**result)

    if action == "get_info":
        coerce._require(args, "capture_file_id")
        handle = live_state._runtime.captures.get(str(args["capture_file_id"]))
        if handle is None:
            return envelope.failure(f"Unknown capture_file_id: {args['capture_file_id']}", code="capture_file_not_found", category="validation",
                                    details={"failure_stage": "validate_capture_id", "effects_attempted": False, "context_preserved": True})
        path = Path(handle.file_path)
        metadata = {
            "path": str(path),
            "name": path.name,
            "api": handle.driver,
            "size_bytes": int(path.stat().st_size) if path.exists() else 0,
            "mtime_utc": datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc).isoformat() if path.exists() else None,
        }
        return envelope.success(metadata=coerce._sanitize_dict(metadata))


    if action == "open_replay":
        coerce._require(args, "capture_file_id")
        capture_file_id = str(args["capture_file_id"])
        handle = live_state._runtime.captures.get(capture_file_id)
        if handle is None:
            return envelope.failure(f"Unknown capture_file_id: {capture_file_id}", code="capture_file_not_found", category="validation",
                                    details={"failure_stage": "validate_capture_id", "effects_attempted": False, "context_preserved": True})
        state = context_store.context_state(worker_state.current_context_id())
        options = coerce._as_dict(args.get("options"), default={})
        device_id = str(options.get("device_id") or "")
        if device_id and options.get("remote_id"):
            return envelope.failure("options takes either device_id, a GPU of this host, or remote_id, which replays on the remote's own GPU",
                                    code="validation_error", category="validation",
                                    details={"device_id": device_id, "remote_id": options["remote_id"]})
        for existing_session_id, replay in list(live_state._runtime.replays.items()):
            if str(getattr(replay, "capture_file_id", "") or "") == capture_file_id:
                session_device_id = (await devices.replay_device(str(existing_session_id))).device_id if device_id else ""
                if session_device_id != device_id:
                    return envelope.failure(
                        f"The capture already replays in session {existing_session_id}, not on {device_id}; "
                        "open the capture file again to replay it on a second GPU",
                        code="replay_device_conflict", category="validation",
                        details={"session_id": str(existing_session_id), "session_device_id": session_device_id,
                                 "requested_device_id": device_id})
                return envelope.success(
                    session_id=str(existing_session_id),
                    capture_file_id=capture_file_id,
                    active_event_id=int(getattr(replay, "active_event_id", 0) or 0),
                    recovery_status="ready",
                    reused_session=True,
                    frame_count=1,
                )
        stale_session_ids = [
            str(sid)
            for sid, record in dict(state.get("sessions") or {}).items()
            if isinstance(record, dict) and str(record.get("capture_file_id") or "") == capture_file_id
        ]
        for stale_session_id in stale_session_ids:
            try:
                await live_state._session_manager.close_session(stale_session_id)
                live_state._runtime.replays.pop(stale_session_id, None)
                context_records._clear_context_runtime(stale_session_id)
            except Exception as exc:
                return envelope.failure(
                    "A stale replay session for this capture could not be cleaned up before reopen",
                    code="stale_session_requires_restart",
                    category="runtime",
                    details={
                        "capture_file_id": capture_file_id,
                        "stale_session_id": stale_session_id,
                        "context_id": worker_state.current_context_id(),
                        "error": str(exc),
                        "recovery_steps": [
                            "gpu-tool context status --json",
                            "gpu-tool call capture.close_replay --args-file close_replay_args.json --format json",
                            "gpu-tool daemon stop --daemon-context <context>",
                        ],
                    },
                )
        state = context_store.context_state(worker_state.current_context_id())
        limits = dict(state.get("limits") or {})
        session_count = len(state.get("sessions", {}))
        if session_count >= int(limits.get("max_sessions_per_context") or 1):
            metrics = dict(state.get("metrics") or {})
            metrics["rejection_count"] = int(metrics.get("rejection_count") or 0) + 1
            state["metrics"] = metrics
            context_store.store_state(state, worker_state.current_context_id())
            return envelope.failure(
                "Session limit exceeded for current context",
                code="session_limit_exceeded",
                category="runtime",
                details={
                    "max_sessions_per_context": int(limits.get("max_sessions_per_context") or 0),
                    "active_session_count": session_count,
                    "context_id": worker_state.current_context_id(),
                },
            )
        file_meta = context_records._capture_file_metadata(handle.file_path)
        estimated_replay_memory_bytes = context_records._estimated_replay_memory_bytes(int(file_meta.get("file_size_bytes") or 0))
        if estimated_replay_memory_bytes > int(limits.get("max_estimated_replay_memory_bytes") or 0):
            metrics = dict(state.get("metrics") or {})
            metrics["rejection_count"] = int(metrics.get("rejection_count") or 0) + 1
            state["metrics"] = metrics
            context_store.store_state(state, worker_state.current_context_id())
            return envelope.failure(
                "Estimated replay memory exceeds limit",
                code="replay_memory_limit_exceeded",
                category="runtime",
                details={
                    "capture_file_id": capture_file_id,
                    "file_size_bytes": int(file_meta.get("file_size_bytes") or 0),
                    "estimated_replay_memory_bytes": estimated_replay_memory_bytes,
                    "max_estimated_replay_memory_bytes": int(limits.get("max_estimated_replay_memory_bytes") or 0),
                },
            )
        oplog.progress("capture_open_started", "Opening replay session", progress_pct=0.55, details={"capture_file_id": capture_file_id})
        replay_gpu = await gpu_identity.host_gpu(device_id) if device_id else None
        remote_id = str(options.get("remote_id") or "").strip()
        backend_type = "local"
        backend_config: Dict[str, Any] = {"type": "local"}
        remote_handle_for_session: live_state.RemoteHandle | None = None
        remote_endpoint = ""
        if remote_id:
            consumed = remote_session._remote_consumed_payload(remote_id)
            if consumed is not None:
                return consumed
            remote_handle = live_state._runtime.remotes.get(remote_id)
            if remote_handle is None:
                remote_handle = await remote_session._rehydrate_remote_handle_from_snapshot(remote_id)
            if remote_handle is None:
                return remote_session._remote_handle_missing_payload(remote_id)
            if not remote_handle.connected or remote_handle.remote_server is None:
                return envelope.failure(
                    f"Remote handle {remote_id} is not connected",
                    code="remote_not_connected",
                    category="runtime",
                    details={"remote_id": remote_id, "endpoint": remote_records._remote_url(remote_handle.host, remote_handle.port)},
                )
            try:
                remote_session._assert_remote_handle_context(remote_handle)
            except CoreError as exc:
                return envelope.failure(exc.message, code=exc.code, category=exc.category, details=dict(exc.details))
            remote_handle_for_session = remote_handle
            remote_endpoint = remote_records._remote_url(remote_handle.host, remote_handle.port)
            backend_type = "remote"
            backend_config = {
                "type": "remote",
                "host": remote_handle.host,
                "port": remote_handle.port,
                "transport": remote_handle.transport,
                "remote_id": remote_id,
                "remote_server": remote_handle.remote_server,
                "close_remote_server_on_cleanup": False,
                "bootstrap": dict(remote_handle.bootstrap or {}),
                "bootstrap_result": remote_handle.bootstrap_result,
                "device_serial": remote_handle.device_serial,
            }
        session_info = await live_state._session_manager.create_session(
            backend_config=backend_config,
            gpu=replay_gpu,
        )
        oplog.progress("session_created", "Replay session allocated", progress_pct=0.72, details={"session_id": session_info.session_id, "backend_type": backend_type})
        try:
            reporter = progress.current_reporter()
            if backend_type == "remote" and reporter is not None:
                live_state._session_manager.get_state(session_info.session_id).transfer_progress = lambda stage, fraction: reporter.emit(stage, "Transferring capture", progress_pct=fraction, details={"session_id": session_info.session_id})
            try:
                cap_info = await live_state._session_manager.open_capture(session_info.session_id, handle.file_path)
            finally:
                remote_session._record_device_transfers(session_info.session_id)
            oplog.progress("capture_open_done", "Capture opened for replay", progress_pct=0.82, details={"session_id": session_info.session_id})
            # The session already exists in SessionManager after open_capture().
            # Avoid recovery-aware helpers until _runtime.replays/context state is
            # populated for the first time, otherwise a fresh session can be
            # misclassified as missing and surface as session_not_found.
            controller = live_state._session_manager.get_controller(session_info.session_id)
            roots = await renderdoc_api._offload(controller.GetRootActions)
            live_state._runtime.replays[session_info.session_id] = live_state.ReplayHandle(
                session_id=session_info.session_id,
                capture_file_id=capture_file_id,
                frame_index=0,
                active_event_id=0,
            )
            active_event_id = await visual_target._pick_previewable_default_event_id(
                session_info.session_id,
                roots,
                fallback_event_id=action_index._pick_default_event_id(roots),
            )
            live_state._runtime.replays[session_info.session_id].active_event_id = int(active_event_id or 0)
            oplog.progress("root_actions_loaded", "Frame actions loaded", progress_pct=0.91, details={"active_event_id": active_event_id})
            if remote_handle_for_session is not None:
                remote_session._register_remote_session_lease(session_info.session_id, remote_handle_for_session)
            context_records._set_context_runtime_session(
                session_info.session_id,
                capture_file_id=capture_file_id,
                backend_type=backend_type,
                frame_index=0,
                active_event_id=active_event_id,
                replay_device_id=device_id,
                remote_metadata=(
                    remote_records._remote_session_metadata(
                        remote_handle_for_session,
                        remote_id=remote_id,
                        endpoint=remote_endpoint,
                    )
                    if remote_handle_for_session is not None
                    else {}
                ),
            )
            oplog.progress(
                "open_replay_state_persisted",
                "Replay state persisted",
                progress_pct=0.98,
                details={
                    "session_id": session_info.session_id,
                    "capture_file_id": capture_file_id,
                    "active_event_id": active_event_id,
                    "recovery_status": "ready",
                },
            )
            oplog.progress(
                "open_replay_response_ready",
                "Replay response ready",
                progress_pct=1.0,
                details={"session_id": session_info.session_id, "capture_file_id": capture_file_id},
            )
            return envelope.success(
                context_id=worker_state.current_context_id(),
                session_id=session_info.session_id,
                capture_file_id=capture_file_id,
                remote_id=remote_id or None,
                active_event_id=int(active_event_id or 0),
                recovery_status="ready",
                frame_count=max(1, int(getattr(cap_info, "frame_count", 1))),
            )
        except Exception:
            try:
                await live_state._session_manager.close_session(session_info.session_id)
            except Exception:
                pass
            live_state._runtime.replays.pop(session_info.session_id, None)
            if remote_handle_for_session is not None:
                remote_session._release_remote_session_lease(session_info.session_id)
                remote_session._set_context_remote_live(remote_id, remote_endpoint)
            raise
    if action == "close_replay":
        coerce._require(args, "session_id")
        session_id = str(args["session_id"])
        record = context_store.context_state(worker_state.current_context_id())["sessions"].get(session_id)
        if record is not None and session_recovery.ended_with_its_worker(session_id, record):
            context_records._clear_context_runtime(session_id)
            return envelope.success()
        owned_remote = remote_session._release_remote_session_lease(session_id)
        if live_state._patch_engine is not None:
            try:
                await live_state._patch_engine.revert_all(session_id, live_state._session_manager)
            except Exception:
                pass
        live_state._runtime.shader_replacements.pop(session_id, None)
        live_state._runtime.restored_shader_sessions.discard(session_id)
        live_state._runtime.replays.pop(session_id, None)
        await live_state._session_manager.close_session(session_id)
        if owned_remote is not None and owned_remote.remote_id in live_state._runtime.remotes:
            remote_session._set_context_remote_live(owned_remote.remote_id, remote_records._remote_url(owned_remote.host, owned_remote.port))
        context_records._clear_context_runtime(session_id)
        return envelope.success()

    if action in _REPLAY_FACTS:
        coerce._require(args, "session_id")
        return await _read_replay(action, str(args["session_id"]), args)
    if action == "scan_common_issues":
        coerce._require(args, "session_id")
        return await _scan_common_issues(str(args["session_id"]), args)
    return envelope.failure(f"Unsupported capture action: {action}", code="runtime_error")
