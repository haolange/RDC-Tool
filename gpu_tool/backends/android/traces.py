"""Perfetto recordings in the shared trace model."""

from __future__ import annotations

from collections import defaultdict
from pathlib import Path
from typing import Any, Awaitable, Callable, Collection, Dict, List, Mapping, Sequence, Tuple

from gpu_tool.backends.android import metrics
from gpu_tool.computation.trace import CapturePass, Series, Span, Trace, labelled_event
from gpu_tool.core.metrics import Metric
from gpu_tool.core.traces import RecordedTrace
from gpu_tool.errors import CoreError
from gpu_tool.native.android.adb import Device
from gpu_tool.native.perfetto import service
from gpu_tool.native.perfetto.gpu_trace import CounterSample, CounterSpec, GpuTrace, NotPerfetto, RenderStage, read
from gpu_tool.native_calls import offload

SOURCE = "perfetto"
DEFAULT_PERIOD_US = 1000


async def collect(device: Device, output_dir: Path, *, metric_ids: Sequence[str] | None, duration_s: float, period_us: int,
                  per_draw: bool, work: Callable[[], Awaitable[None]], conditions: Mapping[str, Any], passes: Sequence[CapturePass] = (),
                  event_names: Mapping[int, str] | None = None, process_ids: Collection[int] | None = None) -> RecordedTrace:
    """Record while ``work`` runs again and again. It has to return at least a few times per second."""
    sources = await offload(service.gpu_data_sources, device)
    if not sources.counters and not sources.render_stages:
        raise CoreError(code="gpu_tracing_unavailable", category="capability",
                        message=f"The GPU driver on {device.serial} registers no GPU data source with the tracing service",
                        details={"device_serial": device.serial, "other_gpu_data_sources": list(sources.others),
                                 "wanted": [service.COUNTERS, service.RENDER_STAGES]})
    counter_ids = metrics.select(sources.counter_specs(), metric_ids)
    config = service.gpu_config(sources, counter_ids, duration_s=duration_s, period_us=period_us, per_draw=per_draw)
    recording = await offload(service.Recording, device, config, output_dir=output_dir,
                              timeout_s=duration_s + service.FINISH_GRACE_S)
    try:
        while recording.running():
            await work()
        path = await offload(recording.finish, output_dir / "trace.pftrace")
    finally:
        await offload(recording.close)
    return await offload(load, path, conditions=conditions, passes=passes, event_names=event_names, process_ids=process_ids)


def load(path: Path, *, conditions: Mapping[str, Any], passes: Sequence[CapturePass] = (), event_names: Mapping[int, str] | None = None,
         process_ids: Collection[int] | None = None) -> RecordedTrace:
    try:
        recorded = read(path)
    except NotPerfetto as exc:
        raise CoreError(code="unrecognized_format", category="validation", message=str(exc), details={"raw_files": [str(path)]}) from exc
    trace, described, gaps = _translate(recorded, passes, event_names or {}, process_ids)
    return RecordedTrace(SOURCE, trace, described, conditions, gaps, [str(path)])


def _gap(code: str, message: str) -> Dict[str, str]:
    return {"code": code, "message": message}


def _translate(recorded: GpuTrace, passes: Sequence[CapturePass], event_names: Mapping[int, str],
               process_ids: Collection[int] | None) -> Tuple[Trace, Dict[str, Metric], List[Dict[str, str]]]:
    gaps = [_gap("driver_message", message) for message in recorded.messages]
    stages = recorded.stages
    if process_ids is not None and stages:
        if any(stage.process_id for stage in stages):
            stages = [stage for stage in stages if stage.process_id in process_ids]
        else:
            gaps.append(_gap("processes_not_distinguished", "The driver does not say which process render stages belong to; "
                                                            "work of other applications may be included"))
    if not recorded.stages:
        gaps.append(_gap("no_render_stages", "The driver recorded no render stages, so counters can only be read over time"))
    if not recorded.samples:
        gaps.append(_gap("no_counters", "The driver recorded no counter samples"))
    if recorded.undated:
        gaps.append(_gap("undated_events", f"{recorded.undated} GPU events use a clock the trace never relates to the others"))
    if recorded.dropped:
        gaps.append(_gap("data_lost", "The tracing service dropped GPU packets; totals are too low"))
    start = min([stage.start_ns for stage in stages] + [sample.timestamp_ns for sample in recorded.samples], default=0)
    spans = [_span(stage, start) for stage in stages]
    if spans and not any(span.event_id is not None for span in spans):
        gaps.append(_gap("no_event_labels", "No render stage carries an EID label, so work cannot be tied to events of the capture"))
    specs = {counter_id: spec for counter_id, spec in recorded.counters.items()}
    series = _series(recorded.samples, specs, start)
    described = {metric.metric_id: metric for metric in (metrics.describe(specs[int(item.metric_id.partition(":")[2])]) for item in series)}
    aggregates = {f"{metrics.SOURCE}:{counter_id}": metrics.aggregate(spec) for counter_id, spec in specs.items()}
    return (Trace(spans, series, {metric_id: aggregates[metric_id] for metric_id in described}, tuple(passes), event_names), described, gaps)


def _span(stage: RenderStage, start_ns: int) -> Span:
    # A render pass handle names a VkRenderPass object, not one use of it; together with the label it is all the driver tells.
    native_pass = stage.name or (f"render pass {stage.render_pass:#x}" if stage.render_pass else "")
    return Span(name=stage.stage or stage.name, duration_s=stage.duration_ns / 1e9, start_s=(stage.start_ns - start_ns) / 1e9,
                track=stage.queue, event_id=labelled_event(stage.name, stage.stage, *stage.extra.values()), native_pass=native_pass,
                nested=stage.nested)


def _series(samples: Sequence[CounterSample], specs: Mapping[int, CounterSpec], start_ns: int) -> List[Series]:
    """A sample is a value at a moment; the interval it stands for reaches to its neighbour, so the outermost one has none."""
    by_counter: Dict[int, List[CounterSample]] = defaultdict(list)
    for sample in samples:
        if sample.counter_id in specs:
            by_counter[sample.counter_id].append(sample)
    series = []
    for counter_id, readings in sorted(by_counter.items()):
        forwards = specs[counter_id].forwards_looking
        intervals = [((first.timestamp_ns - start_ns) / 1e9, (second.timestamp_ns - start_ns) / 1e9, (first if forwards else second).value)
                     for first, second in zip(readings, readings[1:]) if second.timestamp_ns > first.timestamp_ns]
        if intervals:
            series.append(Series(f"{metrics.SOURCE}:{counter_id}", intervals))
    return series
