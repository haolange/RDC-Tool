"""shader_debug.* operations."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from typing import Any, Dict, List, Optional, Tuple

from gpu_tool import coerce, progress
from gpu_tool.backends.renderdoc import live_state, pixel_trace, replay_access, shader_debug, truth_matrix
from gpu_tool.core import envelope, settings, worker_state
from gpu_tool.errors import CoreError
from gpu_tool.models import _new_id
from gpu_tool.native.renderdoc import renderdoc_api, shader_values


def _continue_debug_into(controller: Any, handle: Any) -> bool:
    # The states join the handle inside the native call, so a cancellation that
    # arrives while ContinueDebug runs cannot lose states the debugger produced.
    states = controller.ContinueDebug(handle.debugger)
    handle.pending_states.extend(states or [])
    return bool(states)


def _stop_if_cancelled() -> None:
    # A cancelled request stops between debugger steps, never inside one.
    if progress.cancel_requested():
        raise asyncio.CancelledError()


async def _start(args: Dict[str, Any]) -> envelope.Outcome:
    coerce._require(args, "params")
    mode = str(args.get("mode", "pixel")).lower()
    if mode != "pixel":
        return envelope.failure(
            f"Unsupported shader debug mode: {mode}", code="validation_error", category="validation",
            details={"failure_stage": "mode_validation", "failure_reason": "debug_mode_unsupported",
                     "requested_mode": mode, "supported_modes": ["pixel"],
                     "effects_attempted": False, "context_preserved": True})
    params = coerce._as_dict(args.get("params"))
    x = coerce._as_int(params.get("x"), 0)
    y = coerce._as_int(params.get("y"), 0)
    target = coerce._parse_target_like(params.get("target"))
    sample_raw = params.get("sample")
    view_raw = params.get("view")
    primitive_raw = params.get("primitive")
    sample_override = coerce._as_int(sample_raw, 0) if sample_raw is not None else None
    view_override = coerce._as_int(view_raw, 0) if view_raw is not None else None
    primitive_override = coerce._as_int(primitive_raw, -1) if primitive_raw is not None else None
    if primitive_override is not None and primitive_override < 0:
        primitive_override = None
    coerce._require(args, "session_id")
    session_id = str(args["session_id"])
    controller = await replay_access._get_controller(session_id)
    original_event = replay_access._active_event(session_id)
    event_id = await replay_access._ensure_event(session_id, args.get("event_id"))
    rd = renderdoc_api._get_rd()
    remote_capability_matrix = await renderdoc_api._offload(
        truth_matrix._session_remote_capability_matrix, session_id, controller=controller, context_id=worker_state.current_context_id(),
    )
    debug_capability = dict(remote_capability_matrix.get("shader_debug") or {})
    if debug_capability and str(debug_capability.get("status") or "") in {"unsupported", "blocked_current_session"}:
        capability_code = "shader_debug_backend_unsupported"
        capability_message = "Shader debug is unavailable for the selected remote replay backend"
        if str(debug_capability.get("status") or "") == "blocked_current_session":
            capability_code = "shader_debug_event_binding_unavailable"
            capability_message = "Shader debug is blocked until a valid remote event-bound target is established"
        return envelope.capability_failure(
            capability_code,
            capability_message,
            capability="shader_debug",
            reason=str(debug_capability.get("reason") or "Shader debug is unavailable."),
            source="renderdoc_runtime",
            action="start",
            session_id=session_id,
            resolved_event_id=int(event_id),
            remote_capability_matrix=remote_capability_matrix,
        )
    target_candidates: List[Tuple[str, Dict[str, Any]]] = []
    seen_target_candidates: set[str] = set()

    def add_target_candidate(source_label: str, target_value: Dict[str, Any]) -> None:
        normalized = dict(target_value or {})
        key = json.dumps(normalized, sort_keys=True, ensure_ascii=False)
        if key in seen_target_candidates:
            return
        seen_target_candidates.add(key)
        target_candidates.append((source_label, normalized))

    if target:
        add_target_candidate("user.target", target)
    else:
        try:
            for rid, rt_index in await replay_access._output_target_resource_ids(session_id, event_id):
                add_target_candidate(
                    f"event.output[{rt_index}]",
                    {"rt_index": int(rt_index), "texture_id": str(rid)},
                )
        except Exception:
            pass
        if not target_candidates:
            add_target_candidate("default_target", {})

    trace = None
    attempts_log: List[Dict[str, Any]] = []
    last_context: Dict[str, Any] = {
        "event_id": int(event_id),
        "x": int(x),
        "y": int(y),
        "target": dict(target or {}),
    }
    last_target_source = ""
    last_history_summary: Dict[str, Any] = {
        "hit_count": 0,
        "matched_event_hit_count": 0,
        "passed_hit_count": 0,
        "viable_hit_count": 0,
        "primitive_ids": [],
    }
    target_config_failures = 0
    configured_target_count = 0
    debug_attempt_count = 0
    debug_exception_count = 0
    invalid_trace_count = 0
    cross_event_rejections = 0
    debugger_missing_count = 0
    matched_event_hit_seen = False
    pixel_history_conflicts: List[pixel_trace.PixelHistoryInputAttachmentConflict] = []

    for target_source, target_candidate in target_candidates:
        try:
            target_rid, target_texture_desc, target_sub = await replay_access._configure_texture_output_for_target(
                session_id,
                target_candidate,
                event_id=event_id,
                sample_override=sample_override,
            )
            await pixel_trace._refresh_pixel_context(session_id, x, y)
        except Exception as exc:
            target_config_failures += 1
            attempts_log.append(
                {
                    "target_source": target_source,
                    "stage": "configure_target",
                    "resolved_context": {
                        "event_id": int(event_id),
                        "x": int(x),
                        "y": int(y),
                        "target": dict(target_candidate),
                    },
                    "error": f"Failed to configure debug target: {exc}",
                    "exception_type": type(exc).__name__,
                },
            )
            continue

        configured_target_count += 1
        resolved_target = {
            "texture_id": str(target_rid),
            "subresource": pixel_trace._subresource_to_dict(target_sub),
        }
        if "rt_index" in target_candidate:
            resolved_target["rt_index"] = coerce._as_int(target_candidate.get("rt_index"), 0)
        last_context = {
            "event_id": int(event_id),
            "x": int(x),
            "y": int(y),
            "target": resolved_target,
        }
        last_target_source = target_source
        view_format, raw_typeless = await pixel_trace._pixel_history_view(controller, target_rid, target_texture_desc)
        cast = view_format.compType if view_format is not None else (renderdoc_api._get_rd().CompType.UInt if raw_typeless else None)

        try:
            history_options = {"type_cast": cast} if cast is not None else {}
            history_raw = await pixel_trace._checked_pixel_history_raw(
                controller,
                target_rid,
                x,
                y,
                target_sub,
                **history_options,
            )
        except pixel_trace.PixelHistoryInputAttachmentConflict as exc:
            pixel_history_conflicts.append(exc)
            attempts_log.append({"target_source": target_source, "stage": "pixel_history",
                                 "resolved_context": last_context,
                                 "error": "pixel_history_unsupported_input_attachment",
                                 "usage_event_id": exc.usage_event_id,
                                 "image_usage_flags": exc.image_usage_flags})
            continue
        except Exception as exc:
            history_items: List[Dict[str, Any]] = []
            history_summary = {
                "hit_count": 0,
                "matched_event_hit_count": 0,
                "passed_hit_count": 0,
                "viable_hit_count": 0,
                "primitive_ids": [],
                "error": str(exc),
            }
        else:
            color_type = ("uint" if raw_typeless else pixel_trace._pixel_history_color_type(
                SimpleNamespace(format=view_format) if view_format is not None else target_texture_desc))
            history_items = [pixel_trace._pixel_history_item_payload(item, color_type) for item in history_raw]
            history_summary = pixel_trace._pixel_history_summary(history_items, event_id)
            if raw_typeless:
                history_summary["interpretation_note"] = "无类型格式，视图格式未知，数值为原始整数"

        history_summary["target_source"] = target_source
        history_summary["target"] = resolved_target
        last_history_summary = history_summary
        if int(history_summary.get("matched_event_hit_count", 0)) > 0:
            matched_event_hit_seen = True
        if int(history_summary.get("matched_event_hit_count", 0)) == 0:
            cross_event_hits = sum(
                1 for item in history_items
                if int(item.get("event_id") or 0) > 0
                and int(item.get("event_id") or 0) != int(event_id)
            )
            cross_event_rejections += cross_event_hits
            attempts_log.append(
                {
                    "target_source": target_source,
                    "stage": "pixel_history",
                    "resolved_context": last_context,
                    "error": (
                        "Cross-event shader debug fallback is not allowed for shader_debug.start"
                        if cross_event_hits else
                        "Selected target has no pixel-history hit for the requested event"
                    ),
                    "matched_event_hit_count": 0,
                },
            )
            continue
        default_sample = sample_override if sample_override is not None else pixel_trace._subresource_to_dict(target_sub)["sample"]
        default_view = view_override if view_override is not None else 0

        attempts: List[Tuple[str, str, int, Optional[int], Optional[int], Optional[int]]] = []
        seen_attempts: set[Tuple[str, int, Optional[int], Optional[int], Optional[int]]] = set()

        def add_attempt(
            label: str,
            origin: str,
            event_value: int,
            sample_value: Optional[int],
            view_value: Optional[int],
            primitive_value: Optional[int],
        ) -> None:
            key = (str(target_rid), int(event_value), sample_value, view_value, primitive_value)
            if key in seen_attempts:
                return
            seen_attempts.add(key)
            attempts.append((label, origin, int(event_value), sample_value, view_value, primitive_value))

        add_attempt("user_context", "explicit", event_id, sample_override, view_override, primitive_override)
        add_attempt("default_context", "default", event_id, default_sample, default_view, primitive_override)

        for item in history_items:
            if not bool(item.get("passed")):
                continue
            if bool(item.get("shader_discarded")) or bool(item.get("unbound_ps")):
                continue
            candidate_event = int(item.get("event_id") or 0)
            if candidate_event <= 0:
                continue
            if candidate_event != int(event_id):
                cross_event_rejections += 1
                attempts_log.append(
                    {
                        "target_source": target_source,
                        "label": "pixel_history_match",
                        "origin": "pixel_history",
                        "event_id": int(candidate_event),
                        "error": "Cross-event shader debug fallback is not allowed for shader_debug.start",
                    },
                )
                continue
            raw_primitive = item.get("primitive_id")
            candidate_primitive = int(raw_primitive) if raw_primitive is not None else -1
            if candidate_primitive < 0:
                continue
            add_attempt(
                "pixel_history_match",
                "pixel_history",
                candidate_event,
                default_sample,
                default_view,
                candidate_primitive,
            )

        for label, origin, attempt_event, attempt_sample, attempt_view, attempt_primitive in attempts:
            if int(attempt_event) != int(last_context.get("event_id", event_id)):
                cross_event_rejections += 1
                attempts_log.append(
                    {
                        "target_source": target_source,
                        "label": label,
                        "origin": origin,
                        "event_id": int(attempt_event),
                        "error": "Cross-event shader debug fallback is not supported",
                    },
                )
                continue
            inputs = rd.DebugPixelInputs()
            if attempt_sample is not None:
                inputs.sample = int(attempt_sample)
            if attempt_view is not None:
                inputs.view = int(attempt_view)
            if attempt_primitive is not None:
                inputs.primitive = int(attempt_primitive)
            debug_attempt_count += 1
            try:
                trace = await renderdoc_api._offload(controller.DebugPixel, x, y, inputs)
            except Exception as exc:
                debug_exception_count += 1
                attempts_log.append(
                    {
                        "target_source": target_source,
                        "label": label,
                        "origin": origin,
                        "event_id": int(attempt_event),
                        "resolved_context": {
                            "event_id": int(attempt_event),
                            "x": int(x),
                            "y": int(y),
                            "sample": int(attempt_sample if attempt_sample is not None else resolved_target["subresource"]["sample"]),
                            "view": int(attempt_view if attempt_view is not None else 0),
                            "primitive": int(attempt_primitive) if attempt_primitive is not None else None,
                            "target": resolved_target,
                        },
                        "pixel_history_hit_count": int(history_summary.get("hit_count", 0)),
                        "matched_event_hit_count": int(history_summary.get("matched_event_hit_count", 0)),
                        "stage": "debug_pixel",
                        "error": f"DebugPixel failed: {exc}",
                        "exception_type": type(exc).__name__,
                    },
                )
                continue
            effective_context = {
                "event_id": int(attempt_event),
                "x": int(x),
                "y": int(y),
                "sample": int(attempt_sample if attempt_sample is not None else resolved_target["subresource"]["sample"]),
                "view": int(attempt_view if attempt_view is not None else 0),
                "primitive": int(attempt_primitive) if attempt_primitive is not None else None,
                "target": resolved_target,
            }
            # Native ShaderDebugTrace is valid when it owns a debugger handle.
            trace_debugger = getattr(trace, "debugger", None) if trace is not None else None
            valid = trace_debugger is not None
            missing_debugger_handle = trace is not None and trace_debugger is None
            if missing_debugger_handle:
                debugger_missing_count += 1
            attempts_log.append(
                {
                    "target_source": target_source,
                    "label": label,
                    "origin": origin,
                    "event_id": int(attempt_event),
                    "resolved_context": effective_context,
                    "pixel_history_hit_count": int(history_summary.get("hit_count", 0)),
                    "matched_event_hit_count": int(history_summary.get("matched_event_hit_count", 0)),
                    "trace_valid": valid,
                    "stage": "debug_pixel",
                },
            )
            if not valid and missing_debugger_handle:
                attempts_log[-1]["failure_stage"] = "trace_state"
                attempts_log[-1]["error"] = "Debug trace was created without a debugger handle"
            if not valid and trace is None:
                invalid_trace_count += 1
            last_context = effective_context
            if valid:
                break
            if trace is not None:
                invalid_trace_count += 1
                try:
                    await renderdoc_api._offload(controller.FreeTrace, trace)
                except Exception:
                    pass
                trace = None
        if trace is not None and getattr(trace, "debugger", None) is not None:
            break

    if trace is None or getattr(trace, "debugger", None) is None:
        if pixel_history_conflicts and len(pixel_history_conflicts) == configured_target_count and not target_config_failures:
            return await pixel_trace._pixel_history_conflict_error(session_id, original_event, pixel_history_conflicts[0])
        failure_stage = "debug_pixel"
        failure_reason = "invalid_trace"
        error_code = "shader_debug_event_binding_unavailable"
        error_category = "capability"
        error_message = "Precise event-bound shader debug is unavailable for the requested event"

        if configured_target_count == 0 and target_config_failures > 0:
            failure_stage = "configure_target"
            failure_reason = "all_targets_failed"
            error_code = "shader_debug_target_config_failed"
            error_category = "runtime"
            error_message = "Failed to configure any shader debug target for the requested event"
        elif debug_exception_count > 0 and debug_attempt_count == debug_exception_count:
            failure_stage = "debug_pixel"
            failure_reason = "debug_pixel_exception"
            error_code = "shader_debug_start_failed"
            error_category = "runtime"
            error_message = "Shader debug startup failed while requesting the backend trace"
        elif debugger_missing_count > 0:
            failure_stage = "trace_state"
            failure_reason = "debugger_handle_missing"
            error_code = "shader_debug_start_failed"
            error_category = "runtime"
            error_message = "Shader debug trace was created without a usable debugger handle"
        elif not matched_event_hit_seen and cross_event_rejections > 0:
            failure_stage = "pixel_history"
            failure_reason = "cross_event_only"
        elif not matched_event_hit_seen:
            failure_stage = "pixel_history"
            failure_reason = "no_event_hit"
        elif invalid_trace_count > 0:
            failure_stage = "debug_pixel"
            failure_reason = "invalid_trace"

        details = {
            "resolved_context": last_context,
            "pixel_history_summary": last_history_summary,
            "attempts": attempts_log,
            "selected_target_source": last_target_source,
            "failure_stage": failure_stage,
            "failure_reason": failure_reason,
            "target_config_failures": int(target_config_failures),
            "configured_target_count": int(configured_target_count),
            "debug_attempt_count": int(debug_attempt_count),
            "debug_exception_count": int(debug_exception_count),
            "invalid_trace_count": int(invalid_trace_count),
            "cross_event_rejections": int(cross_event_rejections),
            "matched_event_hit_seen": bool(matched_event_hit_seen),
            "debugger_missing_count": int(debugger_missing_count),
        }
        if error_category == "runtime":
            return envelope.failure(
                error_message,
                code=error_code,
                category=error_category,
                details=details,
            )
        return envelope.capability_failure(
            error_code,
            error_message,
            capability="shader_debug",
            reason="The replay backend could not provide a valid debug trace without leaving the requested event.",
            source="renderdoc_runtime",
            action="start",
            **details,
        )
    shader_debug_id = _new_id("sdbg")
    resolved_context = dict(last_context)
    resolved_event_id = int(resolved_context.get("event_id") or event_id)
    try:
        api_properties = await renderdoc_api._offload(controller.GetAPIProperties)
        debug_qualification = None
        if api_properties.pipelineType == rd.GraphicsAPI.D3D12:
            d3d12_state = await renderdoc_api._offload(controller.GetD3D12PipelineState)
            debug_qualification = shader_debug._coarse_pixel_debug_qualification(d3d12_state.rasterizer.state)
    except Exception:
        await renderdoc_api._offload(controller.FreeTrace, trace)
        raise
    live_state._runtime.shader_debugs[shader_debug_id] = live_state.ShaderDebugHandle(
        shader_debug_id=shader_debug_id,
        session_id=session_id,
        mode=mode,
        event_id=resolved_event_id,
        trace=trace,
        debugger=getattr(trace, "debugger", None),
        current_state=None,
        resolved_context=resolved_context,
        selected_target_source=last_target_source,
        pixel_history_summary=dict(last_history_summary),
        debug_qualification=debug_qualification,
    )
    return envelope.success(
        shader_debug_id=shader_debug_id,
        initial_state={"pc": 0},
        resolved_context=resolved_context,
        resolved_event_id=resolved_event_id,
        selected_target_source=last_target_source,
        pixel_history_summary=last_history_summary,
        **({"debug_qualification": debug_qualification} if debug_qualification else {}),
    )


async def _read_state(session_id: str, args: Dict[str, Any]) -> envelope.Outcome:
    try:
        shader_debug._require_shader_debug_handle(session_id, str(args.get("shader_debug_id", "")))
        if args.get("detail_level", "full") not in ("summary", "full"):
            return envelope.failure("detail_level must be summary or full", code="validation_error", category="validation",
                        details={"session_id": session_id, "effects_attempted": False, "context_preserved": True,
                                 "failure_stage": "validate_debug_request"})
    except CoreError as exc:
        return envelope.failure(exc.message, code=exc.code, category=exc.category, details=dict(exc.details))
    await replay_access._ensure_event(session_id, args.get("event_id"))
    handle = shader_debug._require_shader_debug_handle(session_id, str(args.get("shader_debug_id", "")))
    return envelope.success(
        state=shader_debug._shader_debug_state_payload(handle, args.get("detail_level", "full")),
        resolved_event_id=int(handle.event_id or 0),
        resolved_context=handle.resolved_context,
        selected_target_source=handle.selected_target_source,
        pixel_history_summary=handle.pixel_history_summary,
        **({"debug_qualification": handle.debug_qualification} if handle.debug_qualification else {}),
    )


@replay_access._guard_rejection
async def dispatch(action: str, args: Dict[str, Any]) -> envelope.Outcome:
    if action == "start":
        return await _start(args)
    coerce._require(args, "session_id")
    session_id = str(args["session_id"])
    if action == "get_state":
        return await _read_state(session_id, args)
    coerce._require(args, "shader_debug_id")
    debug_id = str(args["shader_debug_id"])
    try:
        handle = shader_debug._require_shader_debug_handle(session_id, debug_id)
    except CoreError as exc:
        return envelope.failure(exc.message, code=exc.code, category=exc.category, details=dict(exc.details))
    validation_details = {"session_id": session_id, "failure_stage": "validate_debug_request",
                          "effects_attempted": False, "context_preserved": True}
    if action == "step" and args.get("step_mode", "instruction") != "instruction":
        return envelope.failure("Only instruction stepping is supported", code="validation_error", category="validation", details=validation_details)
    if action == "run_to":
        target = args.get("target")
        if not isinstance(target, dict) or set(target) != {"pc"} or type(target["pc"]) is not int or target["pc"] < 0:
            return envelope.failure("run_to requires non-negative target.pc", code="validation_error", category="validation", details=validation_details)
        if handle.current_state is not None and target["pc"] < handle.current_state.stepIndex:
            return envelope.failure("run_to cannot move backwards", code="validation_error", category="validation", details=validation_details)
    if action == "set_breakpoints":
        requested = args.get("breakpoints")
        if not isinstance(requested, list) or any(not isinstance(bp, dict) or set(bp) != {"pc"}
                or type(bp["pc"]) is not int or bp["pc"] < 0 for bp in requested):
            return envelope.failure("Breakpoints require non-negative pc only", code="validation_error", category="validation", details=validation_details)
    if action == "get_variables" and (type(args.get("expand_depth", 2)) is not int or args.get("expand_depth", 2) < 0
            or type(args.get("max_variables", 2048)) is not int or args.get("max_variables", 2048) < 1):
        return envelope.failure("Variable depth must be non-negative and count positive", code="validation_error", category="validation", details=validation_details)
    replay_before = live_state._runtime.replays.get(session_id)
    event_before = replay_before.active_event_id if replay_before is not None else None
    controller = await replay_access._get_controller(session_id)

    stepped = {"count": 0}

    def timed_out(**extra: Any) -> envelope.Outcome:
        # The step budget ran out with the trace still running: report where the
        # debugger stopped, that it advanced, and whether the replay context
        # around it is unchanged. Debugger steps never move the replay event.
        handle.stopped_reason = "timeout"
        preserved = (replay_before is not None and live_state._runtime.replays.get(session_id) is replay_before
                     and replay_before.active_event_id == event_before
                     and live_state._runtime.shader_debugs.get(debug_id) is handle)
        return envelope.success(state=shader_debug._shader_debug_state_payload(handle), stopped_reason="timeout",
                                effects_attempted=stepped["count"] > 0, context_preserved=preserved, **extra)

    async def continue_once() -> Optional[Any]:
        if not handle.pending_states:
            stepped["count"] += 1
            if not await renderdoc_api._offload(_continue_debug_into, controller, handle):
                return None
        state = handle.pending_states.popleft()
        for change in state.changes:
            before_name = str(change.before.name or "")
            after_name = str(change.after.name or "")
            if before_name and before_name != after_name:
                handle.variables.pop(before_name, None)
            if after_name:
                handle.variables[after_name] = shader_values._shader_variable_payload(change.after)
        handle.current_state = state
        return state

    if action == "step":
        state = await continue_once()
        if state is None:
            handle.stopped_reason = "finished"
            return envelope.success(state={}, stopped_reason="finished")
        return envelope.success(state=shader_debug._shader_debug_state_payload(handle))
    if action == "continue":
        timeout_ms = coerce._as_int(args.get("timeout_ms"), 10000)
        deadline = settings.now_ms() + timeout_ms
        state = None
        while settings.now_ms() < deadline:
            _stop_if_cancelled()
            state = await continue_once()
            if state is None:
                handle.stopped_reason = "finished"
                return envelope.success(state={}, stopped_reason="finished")
            if handle.breakpoints:
                pc = int(getattr(state, "stepIndex", 0))
                if any(bp.get("pc") == pc for bp in handle.breakpoints):
                    handle.stopped_reason = "breakpoint"
                    return envelope.success(state=shader_debug._shader_debug_state_payload(handle), stopped_reason="breakpoint")
        return timed_out()
    if action == "run_to":
        target = coerce._as_dict(args.get("target"), default={})
        target_pc = target.get("pc")
        if target_pc is None:
            return envelope.failure("run_to currently supports target.pc only", code="runtime_error")
        if handle.current_state is None and int(target_pc) == 0:
            return envelope.success(state=shader_debug._shader_debug_state_payload(handle))
        if handle.current_state is not None:
            current_pc = int(getattr(handle.current_state, "stepIndex", 0))
            if current_pc == int(target_pc):
                return envelope.success(state=shader_debug._shader_debug_state_payload(handle))
        timeout_ms = coerce._as_int(args.get("timeout_ms"), 10000)
        deadline = settings.now_ms() + timeout_ms
        while settings.now_ms() < deadline:
            _stop_if_cancelled()
            state = await continue_once()
            if state is None:
                handle.stopped_reason = "finished"
                return envelope.success(state={}, stopped_reason="finished")
            pc = int(getattr(state, "stepIndex", 0))
            if pc == int(target_pc):
                return envelope.success(state=shader_debug._shader_debug_state_payload(handle))
        return timed_out(target_pc=int(target_pc), target_reached=False)
    if action == "set_breakpoints":
        bps = coerce._as_list(args.get("breakpoints"), default=[])
        handle.breakpoints = [coerce._as_dict(bp) for bp in bps]
        return envelope.success(active_breakpoints=handle.breakpoints)
    if action == "clear_breakpoints":
        handle.breakpoints = []
        return envelope.success()
    if action == "get_variables":
        name_filter = str(args.get("name_filter", ""))
        expand_depth = coerce._as_int(args.get("expand_depth"), 2)
        max_variables = coerce._as_int(args.get("max_variables"), 2048)

        variables = [shader_debug._bounded_debug_variable(variable, expand_depth)
                     for name, variable in shader_debug._shader_debug_variable_snapshot(handle).items() if name_filter in name]
        return envelope.success(variables=variables[:max_variables], truncated=len(variables) > max_variables,
                                **({"debug_qualification": handle.debug_qualification} if handle.debug_qualification else {}))
    if action == "evaluate_expression":
        coerce._require(args, "expression")
        expr = str(args["expression"])
        variables_result = await dispatch("get_variables", {"session_id": session_id, "shader_debug_id": debug_id})
        if not variables_result.ok:
            return variables_result
        values = {var["name"]: var.get("value") for var in variables_result.data.get("variables", [])}
        if expr in values:
            return envelope.success(value=values[expr])
        try:
            literal = json.loads(expr)
        except Exception:
            literal = None
        else:
            return envelope.success(value=literal)
        preserved = (replay_before is not None and live_state._runtime.replays.get(session_id) is replay_before
                     and replay_before.active_event_id == event_before
                     and live_state._runtime.shader_debugs.get(debug_id) is handle)
        details = {"session_id": session_id, "shader_debug_id": debug_id}
        if preserved:
            details.update({"failure_stage": "evaluate_expression", "effects_attempted": False, "context_preserved": True})
        return envelope.failure(f"Unknown expression or variable: {expr}", code="expression_not_found",
                                category="validation" if preserved else "runtime", details=details)
    if action == "get_callstack":
        state = handle.current_state
        callstack = [] if state is None else [
            {"function": str(name), "file": None, "line": None, "pc": int(state.stepIndex)}
            for name in state.callstack
        ]
        return envelope.success(callstack=callstack)
    if action == "finish":
        if handle.trace is not None:
            await renderdoc_api._offload(controller.FreeTrace, handle.trace)
        live_state._runtime.shader_debugs.pop(debug_id, None)
        return envelope.success()

    return envelope.failure(f"Unsupported shader_debug action: {action}", code="runtime_error")
