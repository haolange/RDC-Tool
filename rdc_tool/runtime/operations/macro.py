"""rd.macro.* operations."""

from __future__ import annotations

import asyncio
import json
import re
from typing import Any, Dict, List, Optional, Tuple

from rdc_tool.core.pipeline_service import PIPELINE_SECTIONS
from rdc_tool.models import PipelineSnapshot
from rdc_tool.runtime import action_index, coerce, envelope, live_state, replay_access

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
        raise ValueError(f"State path must start with a pipeline_state field: {path!r}")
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


async def _scan_pipeline_state(session_id: str, request: Dict[str, Any]) -> envelope.Outcome:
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
    if action == "scan_pipeline_state":
        coerce._require(args, "event_range", "select")
        try:
            request = _parse_scan_request(args)
        except (TypeError, ValueError) as exc:
            return envelope.failure(str(exc), code="validation_error", category="validation", details={
                "session_id": session_id, "failure_stage": "validate_scan",
                "effects_attempted": False, "context_preserved": True})
        return await _scan_pipeline_state(session_id, request)

    return envelope.failure(f"Unsupported macro action: {action}", code="runtime_error")
