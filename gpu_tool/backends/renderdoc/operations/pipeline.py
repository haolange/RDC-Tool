"""pipeline.* operations."""

from __future__ import annotations

import asyncio
import json
import re
from typing import Any, Dict, List, Optional, Tuple

from gpu_tool import coerce
from gpu_tool.backends.renderdoc import live_state, replay_access, truth_matrix, visual_target
from gpu_tool.core import envelope
from gpu_tool.errors import CoreError
from gpu_tool.models import PipelineSnapshot, ShaderStage
from gpu_tool.native.renderdoc import action_index, renderdoc_api, shader_values
from gpu_tool.native.renderdoc.native_values import enum_label
from gpu_tool.native.renderdoc.pipeline_service import PIPELINE_SECTIONS


# Each pipeline field is read by exactly one snapshot section; fields outside every section (event_id, api) need none.
_SECTION_BY_FIELD = {field: section for section, fields in PIPELINE_SECTIONS.items() for field in fields}
_ROOT_FIELD = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_PATH_STEP = re.compile(
    r"\.(?P<field>[A-Za-z_][A-Za-z0-9_]*)"
    r"|\[(?P<index>\d+)\]"
    r"|\[(?P<key>[A-Za-z_][A-Za-z0-9_]*)=(?P<value>[^\]]+)\]"
)
_MISSING = object()

PathStep = Tuple[str, Any]


def _parse_state_path(path: str) -> List[PathStep]:
    """Parse `field(.field|[index]|[key=value])*` whose root is a PipelineSnapshot field."""
    root = _ROOT_FIELD.match(path)
    if root is None or root.group(0) not in PipelineSnapshot.model_fields:
        raise ValueError(f"State path must start with a pipeline_state field: {path!r}; "
                         f"fields: {', '.join(PipelineSnapshot.model_fields)}")
    steps: List[PathStep] = [("field", root.group(0))]
    position = root.end()
    while position < len(path):
        step = _PATH_STEP.match(path, position)
        if step is None:
            raise ValueError(f"Invalid state path syntax at offset {position}: {path!r}")
        if step.group("field") is not None:
            steps.append(("field", step.group("field")))
        elif step.group("index") is not None:
            steps.append(("index", int(step.group("index"))))
        else:
            steps.append(("select", (step.group("key"), step.group("value"))))
        position = step.end()
    return steps


def _selector_text(value: Any) -> str:
    return json.dumps(value) if isinstance(value, (bool, type(None))) else str(value)


def _resolve_state_path(payload: Any, steps: List[PathStep]) -> Any:
    """The value at the path, or _MISSING when any step does not exist at this event."""
    cursor = payload
    for kind, operand in steps:
        if kind == "field":
            if not isinstance(cursor, dict) or operand not in cursor:
                return _MISSING
            cursor = cursor[operand]
        elif kind == "index":
            if not isinstance(cursor, list) or operand >= len(cursor):
                return _MISSING
            cursor = cursor[operand]
        else:
            key, wanted = operand
            if not isinstance(cursor, list):
                return _MISSING
            cursor = next(
                (item for item in cursor if isinstance(item, dict) and key in item and _selector_text(item[key]) == wanted),
                _MISSING,
            )
            if cursor is _MISSING:
                return _MISSING
    return cursor


def _parse_scan_request(args: Dict[str, Any]) -> Dict[str, Any]:
    """Validate every scan input before the replay is touched; raises ValueError naming the bad input."""
    event_range = coerce._as_dict(args["event_range"])
    start_event = coerce._as_int(event_range.get("start_event_id"), -1)
    end_event = coerce._as_int(event_range.get("end_event_id"), -1)
    if start_event < 0 or end_event < start_event:
        raise ValueError("event_range needs 0 <= start_event_id <= end_event_id")
    select = args["select"]
    if not isinstance(select, list) or not select or any(not isinstance(path, str) or not path for path in select):
        raise ValueError("select must be a non-empty array of state paths")
    where = args.get("where") or []
    if not isinstance(where, list) or any(
        not isinstance(condition, dict) or set(condition) != {"path", "equals"} or not isinstance(condition["path"], str)
        for condition in where
    ):
        raise ValueError("where must be an array of {path, equals} objects")
    limit = coerce._as_int(args.get("limit"), 200)
    budget = coerce._as_int(args.get("max_events"), 2000)
    if limit < 1 or budget < 1:
        raise ValueError("limit and max_events must be at least 1")
    paths = {path: _parse_state_path(path) for path in [*select, *(condition["path"] for condition in where)]}
    sections = sorted({_SECTION_BY_FIELD[steps[0][1]] for steps in paths.values() if steps[0][1] in _SECTION_BY_FIELD})
    return {
        "start_event": start_event,
        "end_event": end_event,
        "select": select,
        "where": [(condition["path"], condition["equals"]) for condition in where],
        "paths": paths,
        "sections": sections,
        "flag_filters": action_index._resolve_flag_filters(args),
        "limit": limit,
        "budget": budget,
    }


async def _scan_state(session_id: str, request: Dict[str, Any]) -> envelope.Outcome:
    _, flat, _ = await replay_access._load_action_index(session_id)
    events = sorted({
        int(action.eventId) for action in flat
        if request["start_event"] <= int(action.eventId) <= request["end_event"]
        and action_index._passes_flag_filters(action, request["flag_filters"])
    })
    matches: List[Dict[str, Any]] = []
    unresolved_paths: Dict[str, int] = {}
    examined = 0
    stop_reason: Optional[str] = None
    next_start: Optional[int] = None
    for position, event_id in enumerate(events):
        if examined == request["budget"]:
            stop_reason, next_start = "budget", event_id
            break
        await asyncio.sleep(0)
        snapshot = await live_state._pipeline_service.snapshot_pipeline(
            session_id, event_id, live_state._session_manager, sections=request["sections"])
        replay_access._store_active_event(session_id, event_id)
        examined += 1
        payload = snapshot.model_dump(mode="json")
        resolved = {path: _resolve_state_path(payload, steps) for path, steps in request["paths"].items()}
        for path, value in resolved.items():
            if value is _MISSING:
                unresolved_paths[path] = unresolved_paths.get(path, 0) + 1
        if all(resolved[path] is not _MISSING and resolved[path] == equals for path, equals in request["where"]):
            matches.append({
                "event_id": event_id,
                "values": {path: resolved[path] for path in request["select"] if resolved[path] is not _MISSING},
                "missing": [path for path in request["select"] if resolved[path] is _MISSING],
            })
        if len(matches) == request["limit"] and position + 1 < len(events):
            stop_reason, next_start = "limit", events[position + 1]
            break
    return envelope.success(
        matches=matches,
        examined_events=examined,
        unresolved_paths=unresolved_paths,
        complete=stop_reason is None,
        truncated=stop_reason == "limit",
        budget_exhausted=stop_reason == "budget",
        next_start_event_id=next_start,
    )


@replay_access._guard_rejection
async def dispatch(action: str, args: Dict[str, Any]) -> envelope.Outcome:
    coerce._require(args, "session_id")
    session_id = str(args["session_id"])
    if action == "scan_state":
        coerce._require(args, "event_range", "select")
        try:
            request = _parse_scan_request(args)
        except (TypeError, ValueError) as exc:
            return envelope.failure(str(exc), code="validation_error", category="validation", details={
                "session_id": session_id, "failure_stage": "validate_scan",
                "effects_attempted": False, "context_preserved": True})
        return await _scan_state(session_id, request)
    stage = renderdoc_api._parse_stage(args.get("stage"))
    if action in {"get_stage_state", "get_shader", "get_resource_bindings", "get_constant_buffers"}:
        try:
            renderdoc_api._rd_stage(stage)
        except CoreError as exc:
            return envelope.failure(str(exc), code=exc.code, category=exc.category,
                        details={**exc.details, "effects_attempted": False, "context_preserved": True})
    detail = args.get("detail", "full")
    sections = args.get("sections")
    fields = PIPELINE_SECTIONS
    if action == "get_state" and (detail not in {"summary", "full"} or (sections is not None and
            (not isinstance(sections, list) or any(not isinstance(k, str) or k not in fields for k in sections)))):
        bad_sections = ([k for k in sections if not isinstance(k, str) or k not in fields]
                        if isinstance(sections, list) else [])
        return envelope.failure(
            "Invalid pipeline detail or sections"
            + (f": detail must be summary or full, got {detail!r}" if detail not in {"summary", "full"} else "")
            + (f": unknown section(s) {', '.join(map(str, bad_sections))}" if bad_sections else "")
            + (": sections must be a list" if sections is not None and not isinstance(sections, list) else "")
            + f"; valid sections: {', '.join(fields)}",
            code="validation_error", category="validation",
            details={"session_id": session_id, "failure_stage": "validate_pipeline_selection",
                     "valid_sections": list(fields), "valid_detail": ["summary", "full"],
                     "effects_attempted": False, "context_preserved": True})
    resolved_event_id = await replay_access._ensure_event(session_id, coerce._as_int(args["event_id"]) if args.get("event_id") is not None else None)
    assert live_state._pipeline_service is not None
    snapshot_dict: Dict[str, Any] = {}
    truth_meta: Dict[str, Any] = {}
    visual_target_payload: Dict[str, Any] = {}
    if action == "get_state":
        selected = sections if sections is not None else (list(fields) if detail == "full" else
            ["shaders", "output_targets", "topology", "viewports_scissors"])
        snapshot = await live_state._pipeline_service.snapshot_pipeline(
            session_id=session_id, event_id=resolved_event_id, session_manager=live_state._session_manager, sections=selected)
        keys = {k for section in selected for k in fields[section]}
        snapshot_dict = {
            k: v for k, v in snapshot.model_dump(mode="json").items() if k in keys or k == "api"
        }
        # Model defaults for uncollected sections are not failed native reads.
        # Qualify only the requested facts that will actually be returned.
        truth_meta = truth_matrix._pipeline_truth_metadata(session_id, snapshot_dict)
        if "output_targets" in selected:
            try:
                _, _, visual_target_payload, truth_meta = await visual_target._resolve_visual_target_for_event(
                    session_id, resolved_event_id, target={"semantic": "event_output"})
            except Exception as exc:
                visual_target_payload = {"unavailable_reason": str(exc)}

        snapshot_dict.update(truth_meta)
        if "output_targets" in selected:
            snapshot_dict.update(selected_visual_target=visual_target_payload,
                                 export_target_available=bool(visual_target_payload.get("texture_id")))
        return envelope.success(resolved_event_id=int(resolved_event_id), pipeline_state=snapshot_dict)
    controller = await replay_access._get_controller(session_id)
    if resolved_event_id > 0:
        await renderdoc_api._offload(controller.SetFrameEvent, resolved_event_id, True)
    pipe = await renderdoc_api._offload(controller.GetPipelineState)
    if args.get("stage") is None and action in {"get_stage_state", "get_shader", "get_constant_buffers"}:
        bound_stages = await renderdoc_api._bound_stage_shaders(pipe)
        if len(bound_stages) == 1:
            stage = bound_stages[0][0]
    def _pipeline_ok(**fields: Any) -> envelope.Outcome:
        return envelope.success(resolved_event_id=int(resolved_event_id), **fields)

    if action == "get_stage_state":
        rd_stage = renderdoc_api._rd_stage(stage)
        shader_id = await renderdoc_api._offload(pipe.GetShader, rd_stage)
        reflection = await renderdoc_api._offload(pipe.GetShaderReflection, rd_stage)
        resources = []
        samplers = []
        if reflection is not None:
            for ro in getattr(reflection, "readOnlyResources", []) or []:
                resources.append({"name": str(getattr(ro, "name", "")), "bindpoint": int(getattr(ro, "bindPoint", 0)), "type": "SRV"})
            for rw in getattr(reflection, "readWriteResources", []) or []:
                resources.append({"name": str(getattr(rw, "name", "")), "bindpoint": int(getattr(rw, "bindPoint", 0)), "type": "UAV"})
            for sampler in getattr(reflection, "samplers", []) or []:
                samplers.append({"name": str(getattr(sampler, "name", "")), "bindpoint": int(getattr(sampler, "bindPoint", 0)), "type": "sampler"})
        constant_blocks = await shader_values._collect_constant_buffers(
            controller,
            pipe,
            reflection,
            stage,
            shader_id,
            include_contents=False,
            max_bytes=coerce._as_int(args.get("max_bytes"), 1048576),
            flatten=False,
        )
        truth_meta = truth_matrix._pipeline_truth_metadata(session_id, {"shaders": [] if renderdoc_api._is_null_resource_id(shader_id) else [{"resource_id": str(shader_id)}]})
        if reflection is None or any(item.get("unavailable_reason") for item in constant_blocks):
            truth_meta["binding_truth_level"] = "binding_degraded"
            if not truth_meta.get("summary_degraded_reasons"):
                truth_meta["summary_degraded_reasons"] = ["reflection_partial"]
        degraded_reasons = list(truth_meta.get("summary_degraded_reasons") or [])
        unavailable_reason = "binding_degraded" if truth_meta.get("binding_truth_level") == "binding_degraded" else ""
        state = {
            "stage": stage.upper(),
            "shader_id": str(shader_id),
            "entry": str(getattr(reflection, "entryPoint", "")) if reflection else "",
            "resources": resources,
            "samplers": samplers,
            "constant_blocks": constant_blocks,
            "binding_truth_level": truth_meta.get("binding_truth_level"),
            "summary_degraded": bool(degraded_reasons),
            "summary_degraded_reasons": degraded_reasons,
            "stage_binding_quality": "degraded" if degraded_reasons else "available",
            "recommended_next_tools": ["pipeline.get_constant_buffers", "shader.get_bindpoint_mapping"] if degraded_reasons else [],
        }
        if unavailable_reason:
            state["unavailable_reason"] = unavailable_reason
        return _pipeline_ok(stage_state=state)
    if action == "get_vertex_buffers":
        vbs = []
        try:
            raw = await renderdoc_api._offload(pipe.GetVBuffers)
            for idx, vb in enumerate(raw):
                vbs.append(
                    {
                        "slot": idx,
                        "resource_id": str(getattr(vb, "resourceId", "")),
                        "offset": int(getattr(vb, "byteOffset", 0)),
                        "stride": int(getattr(vb, "byteStride", 0)),
                    },
                )
        except Exception as exc:
            return envelope.failure(f"Vertex buffer read failed: {exc}", code="pipeline_read_failed")
        return _pipeline_ok(vertex_buffers=vbs)
    if action == "get_index_buffer":
        index_buffer = {}
        try:
            ib = await renderdoc_api._offload(pipe.GetIBuffer)
            index_buffer = {
                "resource_id": str(getattr(ib, "resourceId", "")),
                "offset": int(getattr(ib, "byteOffset", 0)),
                "stride": int(getattr(ib, "byteStride", 0)),
            }
        except Exception as exc:
            return envelope.failure(f"Index buffer read failed: {exc}", code="pipeline_read_failed")
        return _pipeline_ok(index_buffer=index_buffer)
    if action == "get_resource_bindings":
        bindings = await live_state._pipeline_service.get_resource_bindings(
            session_id, resolved_event_id, live_state._session_manager,
            stage=ShaderStage(str(args["stage"]).lower()) if args.get("stage") else None)
        binding_type = args.get("type")
        if binding_type is not None and binding_type not in {"SRV", "UAV", "CBV", "Sampler"}:
            return envelope.failure(f"Invalid binding type: {binding_type!r}; valid types: SRV, UAV, CBV, Sampler",
                                    code="validation_error",
                                    details={"valid_binding_types": ["SRV", "UAV", "CBV", "Sampler"]})
        return _pipeline_ok(bindings=[b.model_dump(mode="json") for b in bindings if binding_type is None or b.type.upper() == str(binding_type).upper()])
    if action == "get_constant_buffers":
        rd_stage = renderdoc_api._rd_stage(stage)
        shader_id = await renderdoc_api._offload(pipe.GetShader, rd_stage)
        reflection = await renderdoc_api._offload(pipe.GetShaderReflection, rd_stage)
        constant_buffers = await shader_values._collect_constant_buffers(
            controller,
            pipe,
            reflection,
            stage,
            shader_id,
            slot=coerce._as_int(args.get("slot"), 0) if args.get("slot") is not None else None,
            array_index=coerce._as_int(args.get("array_index"), 0),
            include_contents=coerce._as_bool(args.get("include_contents"), False),
            max_bytes=coerce._as_int(args.get("max_bytes"), 1048576),
            flatten=coerce._as_bool(args.get("flatten"), True),
        )
        return _pipeline_ok(constant_buffers=constant_buffers)
    if action == "get_shader":
        rd_stage = renderdoc_api._rd_stage(stage)
        shader_id = await renderdoc_api._offload(pipe.GetShader, rd_stage)
        if renderdoc_api._is_null_resource_id(shader_id):
            bound_stages = await renderdoc_api._bound_stage_shaders(pipe)
            return envelope.failure(
                f"No shader bound at stage {stage.upper()} for event {int(resolved_event_id)}; "
                f"bound stages: {renderdoc_api._format_bound_stages(bound_stages)}",
                code="shader_not_bound",
                category="runtime",
                details={"session_id": session_id, "resolved_event_id": int(resolved_event_id), "stage": stage.upper(),
                         "bound_stages": [{"stage": s.upper(), "shader_id": i} for s, i in bound_stages]},
            )
        reflection = await renderdoc_api._offload(pipe.GetShaderReflection, rd_stage)
        shader = {
            "stage": stage.upper(),
            "shader_id": str(shader_id),
            "entry": str(getattr(reflection, "entryPoint", "")) if reflection else "",
            "encoding": enum_label(reflection.encoding) if reflection else "",
        }
        return _pipeline_ok(shader=shader)
    return envelope.failure(f"Unsupported pipeline action: {action}", code="runtime_error")
