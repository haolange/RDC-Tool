"""Recorded traces: what they measured, under which conditions, and where they are kept.

A trace is a directory among the artifacts: ``trace.json`` in GPU Tool's own
form plus the files the recorder produced. It outlives the session and the
worker that recorded it.
"""

from __future__ import annotations

import json
import re
from dataclasses import astuple, dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Mapping, Sequence

from gpu_tool.computation.trace import CapturePass, Series, Span, Trace, available_groupings
from gpu_tool.core import worker_state
from gpu_tool.core.metrics import Metric
from gpu_tool.errors import CoreError, NotFoundError
from gpu_tool.io_utils import atomic_write_json

_FILE = "trace.json"
_TRACE_ID = re.compile(r"[a-z0-9-]+")


@dataclass(frozen=True)
class RecordedTrace:
    source: str  # the recorder: renderdoc, perfetto, nsight, metalperftrace or streamline
    trace: Trace
    metrics: Mapping[str, Metric]
    conditions: Mapping[str, Any]
    # What the recorder could not provide, as {code, message}. Absent data is named here, never filled in.
    gaps: Sequence[Mapping[str, str]] = field(default=())
    raw_files: Sequence[str] = ()


def root() -> Path:
    assert worker_state.artifact_store is not None
    return worker_state.artifact_store.root.resolve() / "traces"


def save(recorded: RecordedTrace, directory: Path) -> Dict[str, Any]:
    """Store a trace in its directory and return what identifies and summarises it."""
    trace = recorded.trace
    atomic_write_json(directory / _FILE, {
        "source": recorded.source, "conditions": dict(recorded.conditions), "gaps": [dict(gap) for gap in recorded.gaps],
        "raw_files": list(recorded.raw_files), "metrics": [metric.payload() for metric in recorded.metrics.values()],
        "aggregates": dict(trace.aggregates), "passes": [astuple(item) for item in trace.passes],
        "event_names": {str(event_id): name for event_id, name in trace.event_names.items()},
        "spans": [[*astuple(span)[:-1], dict(span.metrics)] for span in trace.spans],
        "series": [{"metric_id": series.metric_id, "samples": [list(sample) for sample in series.samples]} for series in trace.series],
    })
    return {**summary(directory.name, recorded), "trace_path": str(directory / _FILE),
            "saved_paths": [str(directory / _FILE), *(path for path in recorded.raw_files if directory in Path(path).parents)]}


def summary(trace_id: str, recorded: RecordedTrace) -> Dict[str, Any]:
    trace = recorded.trace
    return {
        "trace_id": trace_id, "source": recorded.source, "conditions": dict(recorded.conditions), "groupings": available_groupings(trace),
        "duration_s": trace.duration_s(), "span_count": len(trace.spans),
        "labelled_events": len({span.event_id for span in trace.spans if span.event_id is not None}),
        "metrics": [{**metric.label(), "mapping": metric.mapping, "aggregate": trace.aggregates[metric.metric_id]}
                    for metric in recorded.metrics.values()],
        "gaps": [dict(gap) for gap in recorded.gaps], "raw_files": list(recorded.raw_files),
    }


def load(trace_id: str) -> RecordedTrace:
    path = root() / trace_id / _FILE
    if not _TRACE_ID.fullmatch(trace_id) or not path.is_file():
        raise NotFoundError(f"Unknown trace: {trace_id}", {"trace_id": trace_id, "created_by": ["trace.collect", "trace.load"]})
    try:
        stored = json.loads(path.read_text(encoding="utf-8"))
        metrics = [Metric(**item) for item in stored["metrics"]]
        trace = Trace(
            spans=[Span(*item) for item in stored["spans"]],
            series=[Series(item["metric_id"], [tuple(sample) for sample in item["samples"]]) for item in stored["series"]],
            aggregates=stored["aggregates"], passes=[CapturePass(*item) for item in stored["passes"]],
            event_names={int(event_id): name for event_id, name in stored["event_names"].items()})
        return RecordedTrace(stored["source"], trace, {metric.metric_id: metric for metric in metrics}, stored["conditions"],
                             stored["gaps"], stored["raw_files"])
    except (OSError, ValueError, KeyError, TypeError) as exc:
        raise CoreError(code="trace_unreadable", category="runtime", message=f"Trace {trace_id} cannot be read: {exc}",
                        details={"trace_id": trace_id, "trace_path": str(path)}) from exc


def select_metrics(recorded: RecordedTrace, requested: Sequence[str] | None) -> List[str]:
    """Metric ids by id or unified name; all of them when none are requested."""
    if requested is None:
        return list(recorded.metrics)
    by_name = {metric.unified: metric.metric_id for metric in recorded.metrics.values() if metric.unified}
    unknown = [name for name in requested if name not in recorded.metrics and name not in by_name]
    if unknown:
        raise CoreError(code="metric_not_found", category="not_found", message=f"The trace did not record {', '.join(unknown)}",
                        details={"unknown_metrics": unknown, "recorded_metrics": list(recorded.metrics)})
    return list(dict.fromkeys(name if name in recorded.metrics else by_name[name] for name in requested))
