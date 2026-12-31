"""trace.* operations that need no replay: recording a device as it is, loading recordings, and reading stored traces."""

from __future__ import annotations

import asyncio
import uuid
from pathlib import Path
from typing import Any, Dict, List, Mapping, Sequence

from gpu_tool.backends import workers
from gpu_tool.backends.android import devices as android_devices
from gpu_tool.backends.android import traces as android_traces
from gpu_tool.backends.nvidia import traces as nvidia_traces
from gpu_tool.computation import trace as computation
from gpu_tool.computation.trace import CapturePass
from gpu_tool.core import envelope, exported_tables, traces
from gpu_tool.core.metrics import UNKNOWN, Conditions
from gpu_tool.core.traces import RecordedTrace
from gpu_tool.errors import CoreError, ValidationError
from gpu_tool.native_calls import offload

PERFETTO = android_traces.SOURCE
DEFAULT_PERIOD_US = android_traces.DEFAULT_PERIOD_US
_DEFAULT_INTERVALS, _MAX_INTERVALS = 100, 10_000


async def dispatch(action: str, args: Dict[str, Any]) -> envelope.Outcome:
    if action == "collect":
        return await _collect_activity(args)
    if action == "load":
        return await load(args)
    if action == "query":
        return await offload(_query, args)
    return envelope.failure(f"Unsupported trace action: {action}", code="runtime_error")


def new_directory(source: str) -> Path:
    directory = traces.root() / f"{source}-{uuid.uuid4().hex[:8]}"
    directory.mkdir(parents=True)
    return directory


async def store(recorded: RecordedTrace, directory: Path) -> Dict[str, Any]:
    return await offload(traces.save, recorded, directory)


async def _collect_activity(args: Dict[str, Any]) -> envelope.Outcome:
    """What the device does by itself, for example while the user plays."""
    if "session_id" in args:
        raise workers.session_needs_renderdoc(args["session_id"])
    device_id = args["device_id"]
    if not android_devices.is_android(device_id):
        raise CoreError(code="validation_error", category="validation", details={"device_id": device_id},
                        message="Only an Android device can be traced without a session; on this host, open a capture and pass its session_id")
    if args.get("source", PERFETTO) != PERFETTO:
        raise ValidationError(f"Source {args['source']} cannot trace an Android device", {"source": args["source"]})
    device = await offload(android_devices.open_device, device_id)
    described = await offload(android_devices.describe, device)
    conditions = Conditions(backend=PERFETTO, device=described.identity(), api=UNKNOWN, workload={"kind": "device_activity"}, warmup=0)
    directory = new_directory(PERFETTO)
    recorded = await android_traces.collect(
        device, directory, metric_ids=args.get("metric_ids"), duration_s=args.get("duration_s", 2.0),
        period_us=args.get("sampling_period_us", DEFAULT_PERIOD_US), per_draw=args.get("per_draw", False), work=lambda: asyncio.sleep(0.2), conditions=conditions.payload())
    return envelope.success(device_id=device_id, **await store(recorded, directory))


async def load(args: Dict[str, Any], *, passes: Sequence[CapturePass] = (),
               event_names: Mapping[int, str] | None = None) -> envelope.Outcome:
    """A recording made elsewhere stays where it is; only its translation is stored."""
    path = Path(args["path"])
    if not path.is_absolute() or not path.exists():
        raise ValidationError("path must be the absolute path of an existing trace", {"path": args["path"]})
    source = nvidia_traces.SOURCE if path.is_dir() or exported_tables.is_table(path) else PERFETTO
    conditions = Conditions(backend=source, device={}, api=UNKNOWN, workload={"kind": "loaded_recording", "path": str(path)}, warmup=0).payload()
    read = nvidia_traces.load if source == nvidia_traces.SOURCE else android_traces.load
    recorded = await offload(read, path, conditions=conditions, passes=passes, event_names=event_names)
    return envelope.success(**await store(recorded, new_directory(source)))


def _window(args: Mapping[str, Any], bounds: tuple[float, float] | None) -> tuple[float, float] | None:
    given = args.get("time_range")
    if given is None:
        return None
    if bounds is None:
        raise ValidationError("This trace has no time line; its source measures events in separate replays", {"time_range": given})
    if given["end_s"] <= given["start_s"]:
        raise ValidationError("time_range.end_s has to be after start_s", {"time_range": given})
    return given["start_s"], given["end_s"]


def _interval(args: Mapping[str, Any], span: tuple[float, float]) -> float:
    interval_s = args.get("interval_s", (span[1] - span[0]) / _DEFAULT_INTERVALS)
    if interval_s <= 0 or (span[1] - span[0]) / interval_s > _MAX_INTERVALS:
        raise ValidationError(f"interval_s has to divide the time range into 1 to {_MAX_INTERVALS} intervals",
                              {"interval_s": interval_s, "time_range_s": span[1] - span[0]})
    return interval_s


def _largest_first(rows: List[Dict[str, Any]], order_by: str, recorded: RecordedTrace) -> List[Dict[str, Any]]:
    """Rows without a value come last."""
    if order_by == "duration":
        return sorted(rows, key=lambda row: -(row["duration_s"] or 0.0))
    metric_id = traces.select_metrics(recorded, [order_by])[0]
    return sorted(rows, key=lambda row: -row["metrics"][metric_id]["value"] if metric_id in row["metrics"] else float("inf"))


def _query(args: Mapping[str, Any]) -> envelope.Outcome:
    recorded = traces.load(args["trace_id"])
    trace, group_by = recorded.trace, args["group_by"]
    supported = computation.available_groupings(trace)
    if group_by not in supported:
        return envelope.failure(
            f"This trace cannot be grouped by {group_by}; it supports {', '.join(supported) or 'nothing, because it is empty'}",
            code="trace_grouping_unavailable", category="capability",
            details={"trace_id": args["trace_id"], "group_by": group_by, "groupings": supported, "gaps": list(recorded.gaps)})
    window = _window(args, trace.bounds())
    span = window or trace.bounds()
    interval_s = _interval(args, span) if group_by == "interval" and span is not None else None
    metric_ids = traces.select_metrics(recorded, args.get("metric_ids"))
    rows = computation.group(trace, group_by, metric_ids, window=window, interval_s=interval_s)
    if "order_by" in args:
        rows = _largest_first(rows, args["order_by"], recorded)
    offset, end, page = envelope.page(args, len(rows), 100)
    return envelope.success(
        trace_id=args["trace_id"], source=recorded.source, group_by=group_by, rows=rows[offset:end], pagination=page,
        metrics=[{**recorded.metrics[metric_id].label(), "aggregate": trace.aggregates[metric_id]} for metric_id in metric_ids],
        gaps=[dict(gap) for gap in recorded.gaps])
