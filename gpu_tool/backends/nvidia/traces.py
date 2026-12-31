"""Nsight Graphics exports in the shared trace model.

The export's columns are not documented. What can be used without guessing is
our own ``EID:<n>`` label on a row and the numbers beside it, under the names
Nsight gave them.
"""

from __future__ import annotations

import math
import re
from pathlib import Path
from typing import Any, Dict, List, Mapping, Sequence

from gpu_tool.computation.trace import CapturePass, Span, Trace, labelled_event
from gpu_tool.core import exported_tables
from gpu_tool.core.devices import Capability
from gpu_tool.core.metrics import UNKNOWN, Metric
from gpu_tool.core.traces import RecordedTrace
from gpu_tool.errors import CoreError
from gpu_tool.native import programs

SOURCE = "nsight"
_TIME_UNITS = {"ns": 1e-9, "us": 1e-6, "µs": 1e-6, "ms": 1e-3, "s": 1.0}
_COLUMN_UNIT = re.compile(r"[(\[]\s*([^()\[\]]+?)\s*[)\]]\s*$")
_DURATION = re.compile(r"\b(duration|elapsed|gpu time)\b", re.IGNORECASE)


def trace_capability() -> Capability:
    operations = ("trace.collect", "nvidia.collect_gpu_trace")
    try:
        located = programs.locate("ngfx")
    except programs.ProgramUnavailable as exc:
        return Capability("hardware_trace", "locked", SOURCE, SOURCE, operations, str(exc), (
            "Install Nsight Graphics from https://developer.nvidia.com/nsight-graphics",
            f"If it is not found, set {programs.known('ngfx').override} to its ngfx executable"))
    return Capability("hardware_trace", "unverified", SOURCE, SOURCE, operations,
                      f"{located.path} is installed; whether it can trace a replay on this GPU and driver shows when it runs")


def load(source: Path, *, conditions: Mapping[str, Any], passes: Sequence[CapturePass] = (),
         event_names: Mapping[int, str] | None = None) -> RecordedTrace:
    tables = exported_tables.read_all(source)
    spans: List[Span] = []
    metrics: Dict[str, Metric] = {}
    for name, table in tables.items():
        spans += _spans(name, table, metrics)
    raw_files = [str(path) for path in exported_tables.files(source)]
    if not spans:
        raise CoreError(
            code="unrecognized_format", category="validation",
            message="No row of the Nsight export carries an EID label, so nothing in it can be tied to the capture; "
                    "read the tables with artifact.read_table or open the trace in Nsight Graphics",
            details={"path": str(source), "tables": {name: list(table.columns)[:50] for name, table in tables.items()},
                     "raw_files": raw_files[:100]})
    trace = Trace(spans, (), dict.fromkeys(metrics, "mean"), tuple(passes), event_names or {})
    gaps = [] if any(span.duration_s is not None for span in spans) else [
        {"code": "no_durations", "message": "No exported column is recognisably a duration; the values are reported under Nsight's own names"}]
    return RecordedTrace(SOURCE, trace, metrics, conditions, gaps, raw_files)


def _spans(table_name: str, table: exported_tables.Table, metrics: Dict[str, Metric]) -> List[Span]:
    spans = []
    for row in table.rows:
        event_id = labelled_event(*row)
        if event_id is None:
            continue
        duration = None
        values: Dict[str, float] = {}
        for column, cell in zip(table.columns, row):
            number = _number(cell)
            if number is None:
                continue
            unit = _unit(column)
            if duration is None and unit in _TIME_UNITS and _DURATION.search(column):
                duration = number * _TIME_UNITS[unit]
                continue
            metric_id = f"{SOURCE}:{table_name}:{column}"
            metrics.setdefault(metric_id, Metric(
                metric_id=metric_id, name=column, native_id=column, native_category=table_name, description="", unit=unit or UNKNOWN,
                source=SOURCE))
            values[metric_id] = number
        label = next(cell for cell in row if labelled_event(cell) == event_id)
        spans.append(Span(name=label, duration_s=duration, track=table_name, event_id=event_id, metrics=values))
    return spans


def _unit(column: str) -> str:
    match = _COLUMN_UNIT.search(column)
    return match[1] if match else ""


def _number(cell: str) -> float | None:
    try:
        value = float(cell.strip().rstrip("%").replace(",", ""))
    except ValueError:
        return None
    return value if math.isfinite(value) else None

