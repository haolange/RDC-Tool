"""The driver's Perfetto counters in the shared metric model."""

from __future__ import annotations

from typing import Dict, List, Mapping, Sequence

from gpu_tool.core.metrics import Metric
from gpu_tool.errors import CoreError
from gpu_tool.native.perfetto.gpu_trace import CounterSpec

SOURCE = "perfetto"
# Perfetto's own counter groups. SYSTEM, FRAGMENTS and UNCLASSIFIED mix several kinds of quantity.
_CATEGORIES = {"VERTICES": "rasterization", "PRIMITIVES": "rasterization", "MEMORY": "memory", "COMPUTE": "compute", "RAY_TRACING": "compute"}
_UNITS = {"NONE": "absolute", "PERCENT": "percentage", "BYTE": "bytes", "HERTZ": "hertz", "SECOND": "seconds", "NANOSECOND": "nanoseconds",
          "VOLT": "volt", "CELSIUS": "celsius"}


# Perfetto defines these for every vendor, so they are the unified names' definition: name -> category.
_STANDARD_CATEGORIES = {
    "INPUT_PRIMITIVES": "rasterization", "SHADED_FRAGMENTS": "rasterization", "SHADER_ALU_UTILIZATION": "compute",
    "TEXTURE_UTILIZATION": "occupancy", "L2_CACHE_READ_HIT_RATIO": "memory", "MEMORY_READ_BANDWIDTH": "bandwidth",
    "MEMORY_WRITE_BANDWIDTH": "bandwidth",
}


def _unit(spec: CounterSpec) -> str:
    def product(units: Sequence[str]) -> str:
        return "*".join(_UNITS.get(unit, unit.lower()) for unit in units if unit != "NONE")

    over, under = product(spec.numerator_units), product(spec.denominator_units)
    return f"{over or 'absolute'}/{under}" if under else over or "absolute"


def _category(spec: CounterSpec) -> str | None:
    if spec.standard:
        return _STANDARD_CATEGORIES.get(spec.standard)
    if any("BYTE" in unit or "BIT" in unit for unit in spec.numerator_units) and "SECOND" in spec.denominator_units:
        return "bandwidth"
    found = {_CATEGORIES.get(group) for group in spec.groups}
    return found.pop() if len(found) == 1 else None


def describe(spec: CounterSpec) -> Metric:
    category = _category(spec)
    return Metric(metric_id=f"{SOURCE}:{spec.counter_id}", name=spec.name, native_id=str(spec.counter_id),
                  native_category=", ".join(spec.groups), description=spec.description, unit=_unit(spec), source=SOURCE,
                  category=category, unified=spec.standard.lower() or None,
                  mapping="equivalent" if spec.standard else "approximate" if category else "native_only")


def aggregate(spec: CounterSpec) -> str:
    """Without the driver's word that samples are amounts, only their average over time is certain to mean something."""
    return "sum" if spec.incremental_sum else "mean"


def select(specs: Mapping[int, CounterSpec], requested: Sequence[str] | None) -> List[int]:
    """Counter ids to record: the requested metrics, or what the driver selects by default."""
    if requested is None:
        return [counter_id for counter_id, spec in specs.items() if spec.select_by_default] or list(specs)
    by_id: Dict[str, int] = {f"{SOURCE}:{counter_id}": counter_id for counter_id in specs}
    by_id |= {spec.standard.lower(): counter_id for counter_id, spec in specs.items() if spec.standard}
    unknown = [metric_id for metric_id in requested if metric_id not in by_id]
    if unknown:
        raise CoreError(code="metric_not_found", category="not_found", message=f"The device does not offer the metrics {', '.join(unknown)}",
                        details={"unknown_metrics": unknown, "listed_by": "metric.list"})
    return list(dict.fromkeys(by_id[metric_id] for metric_id in requested))
