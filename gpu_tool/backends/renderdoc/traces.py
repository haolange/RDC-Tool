"""Traces of a replayed capture: measured by RenderDoc itself, or by a vendor's profiler while the capture replays."""

from __future__ import annotations

import os
from dataclasses import asdict
from pathlib import Path
from typing import Dict, Sequence, Tuple

from gpu_tool.backends.android import traces as android_traces
from gpu_tool.backends.nvidia import traces as nvidia_traces
from gpu_tool.backends.renderdoc import frame_facts, live_state, metrics, replay_access
from gpu_tool.computation import measurement
from gpu_tool.computation.trace import CapturePass, Span, Trace
from gpu_tool.core.metrics import Metric
from gpu_tool.core.traces import RecordedTrace
from gpu_tool.errors import CoreError
from gpu_tool.native.android.adb import Device
from gpu_tool.native.nsight import gpu_trace as nsight
from gpu_tool.native.renderdoc import renderdoc_api
from gpu_tool.native.renderdoc.counters import EVENT_DURATION, FRAME_DURATION
from gpu_tool.native.renderdoc.replay_workload import WorkloadStatus, read_status, workload_argv
from gpu_tool.native_calls import offload
from gpu_tool.runtime_paths import child_python_env

SOURCE = "renderdoc"
_WHOLE_FRAME = 10_000_000
# Starting the profiler and the replay takes seconds, and the profiler still writes its files after the recording.
_WORKLOAD_MARGIN_S = 60.0


async def frame_index(session_id: str) -> Tuple[Tuple[CapturePass, ...], Dict[int, str]]:
    """The passes and action names a trace of this capture is read against."""
    facts = await frame_facts.load(session_id)
    return (tuple(CapturePass(item.index, item.name, item.begin, item.end) for item in facts.passes),
            {action.event_id: action.name for action in facts.recorded.actions})


def remote_device(session_id: str) -> str:
    """The Android device the session replays on; empty for a replay on this host."""
    return live_state._session_manager.get_state(session_id).remote_device_serial


async def collect_replay(session_id: str, metric_ids: Sequence[str] | None) -> RecordedTrace:
    """Event durations and counters from RenderDoc's own replays. They have no common time line, so no start times."""
    available, _ = await metrics.catalog(session_id)
    duration = next((counter for counter in available.values() if counter.counter_id == EVENT_DURATION), None)
    if duration is None:
        raise CoreError(code="event_timing_unavailable", category="capability", message="The driver has no GPU timestamps for this replay",
                        details={"session_id": session_id})
    chosen = [counter for counter in metrics.select(available, metric_ids or ()) if counter.counter_id != EVENT_DURATION]
    if any(counter.counter_id == FRAME_DURATION for counter in chosen):
        raise CoreError(code="validation_error", category="validation",
                        message="The frame duration has no per-event values; measure it with metric.get_frame_timing")
    timing, *measured = await metrics.measure_events(session_id, [duration, *chosen], event_range=None, samples=1, warmup=1)
    described = {metrics.describe(counter).metric_id: metrics.describe(counter) for counter in chosen}
    values: Dict[int, Dict[str, float]] = {}
    for record in measured:
        for row in record["events"]:
            value = measurement.center(row["samples"])
            if value is not None:
                values.setdefault(row["event_id"], {})[record["metric"]["metric_id"]] = value
    passes, names = await frame_index(session_id)
    spans = [Span(name=names.get(row["event_id"], ""), duration_s=measurement.center(row["samples"]), event_id=row["event_id"],
                  metrics=values.get(row["event_id"], {})) for row in timing["events"]]
    aggregates = {metric_id: _aggregate(metric) for metric_id, metric in described.items()}
    return RecordedTrace(SOURCE, Trace(spans, (), aggregates, passes, names), described, await metrics.conditions(session_id, warmup=1))


def _aggregate(metric: Metric) -> str:
    return "sum" if metric.unit in measurement.ADDITIVE_UNITS else "mean"


async def collect_on_device(session_id: str, output_dir: Path, *, metric_ids: Sequence[str] | None, duration_s: float,
                            period_us: int, per_draw: bool) -> RecordedTrace:
    """Perfetto on the Android device the session replays on, while that replay runs in a loop."""
    device = Device(remote_device(session_id))
    controller = await replay_access._get_controller(session_id)
    passes, names = await frame_index(session_id)
    conditions = {**await metrics.conditions(session_id, warmup=0), "backend": android_traces.SOURCE}

    async def replay_once() -> None:
        await renderdoc_api._offload(controller.SetFrameEvent, _WHOLE_FRAME, True)

    bootstrap = live_state._session_manager.get_state(session_id).remote_bootstrap_result
    process_ids = None if bootstrap is None else await offload(_process_ids, device, bootstrap.package_name)
    async with replay_access.restored(session_id):
        return await android_traces.collect(
            device, output_dir, metric_ids=metric_ids, duration_s=duration_s, period_us=period_us, per_draw=per_draw, work=replay_once, conditions=conditions,
            passes=passes, event_names=names, process_ids=process_ids)


def _process_ids(device: Device, package: str) -> set[int]:
    return {int(pid) for pid in device.shell("pidof", package).split()}


async def record_with_nsight(session_id: str, output_dir: Path, settings: nsight.Settings, *, start_after_ms: int,
                             timeout_s: float) -> WorkloadStatus:
    """Nsight GPU Trace on a replay of this session's capture in a process of its own; returns how that replay went."""
    session = live_state._session_manager.get_state(session_id)
    if session.capabilities.remote:
        raise CoreError(code="validation_error", category="validation", message="Nsight traces replays on this host, not on a remote device")
    replacements = live_state._runtime.shader_replacements.get(session_id, [])
    if replacements:
        raise CoreError(
            code="replacements_not_traced", category="validation",
            message="Nsight traces a separate replay of the capture as it was recorded, without this session's shader replacements; "
                    "revert them, or measure this session with source renderdoc",
            details={"replacement_ids": sorted(str(item["replacement_id"]) for item in replacements)})
    status_file = output_dir / "replay.json"
    status_file.unlink(missing_ok=True)  # An earlier replay's status must not answer for this one.
    replay_s = start_after_ms / 1000 + settings.max_duration_ms / 1000 + _WORKLOAD_MARGIN_S
    application = workload_argv(Path(str(session.rdc_path)), status_file, duration_s=replay_s, gpu=session.gpu)
    environment = {"PYTHONPATH": child_python_env(os.environ)["PYTHONPATH"]}
    try:
        await offload(nsight.record, application, environment=environment, working_dir=output_dir, output_dir=output_dir,
                      start_after_ms=start_after_ms, timeout_s=timeout_s, settings=settings)
    except CoreError as exc:
        exc.details["replay"] = asdict(read_status(status_file))
        raise
    status = read_status(status_file)
    if status.state == "failed":
        raise CoreError(code="replay_workload_failed", category="runtime",
                        message=f"Nsight ran, but the replay it was to trace did not: {status.error}",
                        details={"replay": asdict(status), "output_dir": str(output_dir)})
    return status


async def collect_nsight(session_id: str, output_dir: Path, *, duration_s: float) -> RecordedTrace:
    settings = nsight.Settings(max_duration_ms=round(duration_s * 1000))
    status = await record_with_nsight(session_id, output_dir, settings, start_after_ms=nsight.START_AFTER_MS, timeout_s=nsight.TIMEOUT_S)
    passes, names = await frame_index(session_id)
    conditions = {**await metrics.conditions(session_id, warmup=0), "backend": nvidia_traces.SOURCE, "clock_state": settings.gpu_clocks}
    if not status.event_labels:
        raise CoreError(code="event_labels_unavailable", category="capability",
                        message="This RenderDoc build does not label events, so an Nsight trace cannot be tied to the capture",
                        details={"output_dir": str(output_dir)})
    return await offload(nvidia_traces.load, output_dir, conditions=conditions, passes=passes, event_names=names)

