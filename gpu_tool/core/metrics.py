"""The metric model every backend reports in: what a number means and under which conditions it was measured."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any, Dict, List, Mapping, Sequence

from gpu_tool.computation import measurement

# What the measured quantity describes. A metric that fits none of them has no category.
CATEGORIES = ("compute", "memory", "occupancy", "latency", "bandwidth", "rasterization")
# How a native counter relates to `unified`: the same definition on every GPU, only comparable in kind,
# or meaningful on this vendor alone.
MAPPINGS = ("equivalent", "approximate", "native_only")
# A condition the backend has no way to read. It is reported, never guessed.
UNKNOWN = "unknown"


@dataclass(frozen=True)
class Metric:
    metric_id: str
    name: str
    native_id: str
    native_category: str
    description: str
    unit: str
    source: str
    category: str | None = None
    unified: str | None = None
    mapping: str = "native_only"

    def payload(self) -> Dict[str, Any]:
        return asdict(self)

    def label(self) -> Dict[str, Any]:
        """The part that identifies the metric beside its values; metric.describe returns the rest."""
        return {key: getattr(self, key) for key in ("metric_id", "name", "unified", "category", "unit", "source")}


@dataclass(frozen=True)
class Conditions:
    """Everything two measurements must share before their values may be compared."""

    backend: str
    device: Mapping[str, Any]
    api: str
    workload: Mapping[str, Any]
    warmup: int
    clock_state: str = UNKNOWN

    def payload(self) -> Dict[str, Any]:
        return asdict(self)


def event_measurement(metric: Metric, events: Mapping[int, Sequence[float | None]], *, method: str, passes: int | str,
                      limit: int | None = None) -> Dict[str, Any]:
    """Values per event, in event order; with a limit only the largest ones, largest first."""
    rows: List[Dict[str, Any]] = [{"event_id": event_id, "samples": list(events[event_id])} for event_id in sorted(events)]
    centers = {row["event_id"]: measurement.center(row["samples"]) for row in rows}
    summary = measurement.summarize({event_id: value for event_id, value in centers.items() if value is not None})
    if limit is not None:
        rows.sort(key=lambda row: -(centers[row["event_id"]] or 0.0))
    return {"metric": metric.label(), "scope": "event", "method": method, "passes": passes,
            "summary": {**summary, "measured_events": len(rows)}, "events": rows[:limit]}


def frame_measurement(metric: Metric, samples: Sequence[float], *, method: str, passes: int | str,
                      event_range: Mapping[str, int]) -> Dict[str, Any]:
    return {"metric": metric.label(), "scope": "frame", "method": method, "passes": passes, "range": dict(event_range),
            "samples": list(samples)}
