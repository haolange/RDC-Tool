"""A recording of GPU work over time as plain data, and how its measurements are attributed to work.

A trace holds spans (work with a duration, and a start time when the recorder
knows one) and series (counter values over time, independent of any work).
Backends translate their own recordings into it; nothing here knows which one.

Attribution never guesses which event a span belongs to. A span carries an
event id only when the recorder said so: because it measured that event, or
because the replayed workload labelled its commands with ``EID:<n>``.
"""

from __future__ import annotations

import re
from bisect import bisect_right
from collections import Counter
from dataclasses import dataclass, field, replace
from statistics import fmean, median
from typing import Any, Dict, Iterable, List, Mapping, Sequence, Tuple

GROUPINGS = ("event", "pass", "span", "interval")
_EVENT_LABEL = re.compile(r"\bEID:(\d+)\b")


def labelled_event(*texts: str) -> int | None:
    """The event a replay label names, if exactly one is named."""
    found = {int(match) for text in texts for match in _EVENT_LABEL.findall(text)}
    return found.pop() if len(found) == 1 else None


@dataclass(frozen=True, slots=True)
class Span:
    """Work on one track (a queue or pipeline stage). Times are seconds; ``start_s`` is None without a time line."""

    name: str
    duration_s: float | None
    start_s: float | None = None
    track: str = ""
    event_id: int | None = None
    # The recorder's own identity of the render pass this work belongs to; occurrences of one pass share it.
    native_pass: str = ""
    # Its time is already in another span's, for example one draw inside a render pass that is a span itself.
    nested: bool = False
    metrics: Mapping[str, float] = field(default_factory=dict)


@dataclass(frozen=True, slots=True)
class Series:
    """One metric over time. Each sample is (start_s, end_s, value) and holds for that whole interval."""

    metric_id: str
    samples: Sequence[Tuple[float, float, float]]


@dataclass(frozen=True, slots=True)
class CapturePass:
    """A pass of the replayed capture, as event.list_passes numbers it, and the events in it."""

    index: int
    name: str
    begin_event_id: int
    end_event_id: int


@dataclass(frozen=True)
class Trace:
    spans: Sequence[Span]
    series: Sequence[Series]
    # metric id -> "sum" for quantities that add up over time and work, "mean" for levels and ratios.
    aggregates: Mapping[str, str]
    passes: Sequence[CapturePass] = ()
    event_names: Mapping[int, str] = field(default_factory=dict)

    def duration_s(self) -> float | None:
        bounds = self.bounds()
        return None if bounds is None else bounds[1] - bounds[0]

    def bounds(self) -> Tuple[float, float] | None:
        """The recorded time range, or None when nothing carries a time."""
        starts = [span.start_s for span in self.spans if span.start_s is not None]
        ends = [span.start_s + (span.duration_s or 0.0) for span in self.spans if span.start_s is not None]
        for series in self.series:
            if series.samples:
                starts.append(series.samples[0][0])
                ends.append(series.samples[-1][1])
        return (min(starts), max(ends)) if starts else None


def available_groupings(trace: Trace) -> List[str]:
    """How this trace can be grouped. A grouping it cannot support is left out instead of approximated."""
    supported = {
        "event": any(span.event_id is not None for span in trace.spans),
        "pass": any(span.native_pass for span in trace.spans) or bool(
            trace.passes and any(span.event_id is not None for span in trace.spans)),
        "span": bool(trace.spans),
        "interval": trace.bounds() is not None,
    }
    return [name for name in GROUPINGS if supported[name]]


@dataclass
class _Group:
    key: Any
    label: Dict[str, Any]
    spans: List[Span] = field(default_factory=list)
    # Time ranges the group's work occupied, for attributing series.
    ranges: List[Tuple[float, float]] = field(default_factory=list)

    def add(self, span: Span) -> None:
        self.spans.append(span)
        if span.start_s is not None and span.duration_s:
            self.ranges.append((span.start_s, span.start_s + span.duration_s))


def _merged(ranges: Iterable[Tuple[float, float]]) -> List[Tuple[float, float]]:
    merged: List[Tuple[float, float]] = []
    for start, end in sorted(ranges):
        if merged and start <= merged[-1][1]:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged


def _series_value(series: Series, ends: Sequence[float], aggregate: str, ranges: Sequence[Tuple[float, float]]) -> Dict[str, Any] | None:
    """A series over the given disjoint time ranges.

    A sample that only partly overlaps contributes its share: of the amount for
    a sum, of the time for a mean. ``undersampled`` says that samples are longer
    than the work, so the value mixes in whatever ran next to it.
    """
    total = covered = 0.0
    lengths = []
    for start, end in ranges:
        for index in range(bisect_right(ends, start), len(series.samples)):
            sample_start, sample_end, value = series.samples[index]
            if sample_start >= end:
                break
            overlap = min(end, sample_end) - max(start, sample_start)
            if overlap <= 0:
                continue
            covered += overlap
            lengths.append(sample_end - sample_start)
            total += value * (overlap / (sample_end - sample_start) if aggregate == "sum" else overlap)
    occupied = sum(end - start for start, end in ranges)
    if not covered:
        return None
    return {"value": total if aggregate == "sum" else total / covered, "aggregate": aggregate, "samples": len(lengths),
            "coverage": min(1.0, covered / occupied),
            "undersampled": median(lengths) > median(end - start for start, end in ranges)}


def _span_value(spans: Sequence[Span], metric_id: str, aggregate: str) -> Dict[str, Any] | None:
    """A metric the recorder measured per span: added up, or averaged weighted by how long each span took."""
    measured = [(span.metrics[metric_id], span.duration_s) for span in spans if metric_id in span.metrics]
    if not measured:
        return None
    if aggregate == "sum":
        value = sum(value for value, _ in measured)
    elif all(duration for _, duration in measured):
        value = sum(value * duration for value, duration in measured) / sum(duration for _, duration in measured)
    else:
        value = fmean(value for value, _ in measured)
    return {"value": value, "aggregate": aggregate, "samples": len(measured), "coverage": len(measured) / len(spans), "undersampled": False}


def _pass_of(trace: Trace, event_id: int) -> CapturePass | None:
    return next((item for item in trace.passes if item.begin_event_id <= event_id <= item.end_event_id), None)


def _work_groups(trace: Trace, group_by: str) -> List[_Group]:
    members: Dict[Any, List[Span]] = {}
    labels: Dict[Any, Dict[str, Any]] = {}
    for span in trace.spans:
        capture_pass = _pass_of(trace, span.event_id) if span.event_id is not None else None
        if group_by == "event":
            if span.event_id is None:
                continue
            key: Any = span.event_id
            label = {"event_id": span.event_id, "name": trace.event_names.get(span.event_id, span.name),
                     "pass_index": capture_pass.index if capture_pass else None}
        elif group_by == "pass" and capture_pass is not None:
            key = ("capture", capture_pass.index)
            label = {"index": capture_pass.index, "name": capture_pass.name, "begin_event_id": capture_pass.begin_event_id,
                     "end_event_id": capture_pass.end_event_id}
        elif group_by == "pass":
            if not span.native_pass:
                continue
            key = ("native", span.native_pass)
            label = {"native_pass": span.native_pass, "name": span.native_pass}
        else:
            key = (span.track, span.name)
            label = {"name": span.name, "track": span.track}
        members.setdefault(key, []).append(span)
        labels[key] = label
    groups = []
    for key, spans in members.items():
        groups.append(_Group(key, labels[key]))
        # Nested work is counted by what contains it; it stands for itself only where that is not in the group.
        for span in [span for span in spans if not span.nested] or spans:
            groups[-1].add(span)
    return groups


def _interval_groups(bounds: Tuple[float, float], interval_s: float) -> List[_Group]:
    start, end = bounds
    count = max(1, int((end - start) / interval_s + 0.999999))
    return [_Group(index, {"start_s": start + index * interval_s, "end_s": min(end, start + (index + 1) * interval_s)},
                   ranges=[(start + index * interval_s, min(end, start + (index + 1) * interval_s))]) for index in range(count)]


def _busy_s(work: Sequence[Tuple[float, float]], start: float, end: float) -> float:
    """How long any of the disjoint, ordered pieces of work ran between two moments."""
    busy = 0.0
    for index in range(bisect_right(work, start, key=lambda item: item[1]), len(work)):
        if work[index][0] >= end:
            break
        busy += min(end, work[index][1]) - max(start, work[index][0])
    return busy


def _clipped(trace: Trace, window: Tuple[float, float]) -> Trace:
    """Only what ran inside the window; work that crosses its edge counts with the part inside."""
    spans = []
    for span in trace.spans:
        if span.start_s is None or not span.duration_s:
            continue
        start, end = max(window[0], span.start_s), min(window[1], span.start_s + span.duration_s)
        if end > start:
            share = (end - start) / span.duration_s
            spans.append(replace(span, start_s=start, duration_s=end - start, metrics={
                metric_id: value * share if trace.aggregates[metric_id] == "sum" else value for metric_id, value in span.metrics.items()}))
    return Trace(spans, trace.series, trace.aggregates, trace.passes, trace.event_names)


def group(trace: Trace, group_by: str, metric_ids: Sequence[str], *, window: Tuple[float, float] | None = None,
          interval_s: float | None = None) -> List[Dict[str, Any]]:
    """One row per group, in time or event order.

    ``occurrences`` counts how often the work ran; a looping replay runs it once
    per frame. ``duration_s`` adds up the group's spans, which may overlap;
    ``occupied_s`` is the time during which at least one of them ran. For an
    interval they are its length and how long the GPU worked in it.
    """
    selected = trace if window is None else _clipped(trace, window)
    if group_by == "interval":
        bounds = window or trace.bounds()
        assert bounds is not None and interval_s is not None
        groups = _interval_groups(bounds, interval_s)
    else:
        groups = _work_groups(selected, group_by)
    work = _merged((span.start_s, span.start_s + span.duration_s) for span in selected.spans if span.start_s is not None and span.duration_s)
    ends = {series.metric_id: [sample[1] for sample in series.samples] for series in trace.series}
    rows = []
    for item in groups:
        ranges = _merged(item.ranges)
        metrics: Dict[str, Dict[str, Any]] = {}
        for metric_id in metric_ids:
            aggregate = trace.aggregates[metric_id]
            value = _span_value(item.spans, metric_id, aggregate)
            for series in () if value else trace.series:
                if series.metric_id == metric_id and ranges:
                    value = _series_value(series, ends[metric_id], aggregate, ranges)
            if value is not None:
                metrics[metric_id] = value
        occupied = sum(end - start for start, end in ranges) if ranges else None
        if group_by == "interval":
            duration, occupied = occupied, _busy_s(work, *ranges[0]) if work else None
        else:
            durations = [span.duration_s for span in item.spans if span.duration_s is not None]
            duration = sum(durations) if durations else None
        occurrences = len(item.spans) if group_by == "span" else max(
            Counter((span.event_id, span.track, span.name) for span in item.spans).values(), default=1)
        rows.append({
            "group": item.label, "start_s": ranges[0][0] if ranges else None, "duration_s": duration, "occupied_s": occupied,
            "occurrences": occurrences, "duration_per_occurrence_s": None if duration is None else duration / occurrences,
            "metrics": metrics,
        })
    if group_by == "event":
        rows.sort(key=lambda row: row["group"]["event_id"])
    else:
        rows.sort(key=lambda row: (row["start_s"] is None, row["start_s"] or 0.0, row["group"].get("begin_event_id") or 0))
    return rows
