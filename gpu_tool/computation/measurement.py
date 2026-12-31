"""Statistics of repeated GPU measurements: summaries, and whether a difference exceeds the noise."""

from __future__ import annotations

import math
from statistics import fmean, median, variance
from typing import Any, Dict, Iterable, List, Mapping, Sequence, Tuple

CONFIDENCE = 0.95
UNKNOWN = "unknown"
# Counts and durations of separate events add up; percentages, ratios and clocks do not.
ADDITIVE_UNITS = frozenset({"absolute", "seconds", "bytes", "cycles"})
_SHARED_CONDITIONS = ("backend", "api", "clock_state", "warmup", "workload.kind", "workload.remote", "device.vendor", "device.name",
                      "device.pci_device_id", "device.driver")
_SHARED_METHOD = ("scope", "method", "passes")


class ConditionsDiffer(ValueError):
    """The two sides were not measured the same way, so their difference says nothing about the workload."""

    def __init__(self, differences: List[Dict[str, Any]]) -> None:
        super().__init__("The measurements were taken under different conditions: "
                         + ", ".join(item["condition"] for item in differences))
        self.differences = differences


def center(samples: Iterable[float | None]) -> float | None:
    known = [value for value in samples if value is not None]
    return median(known) if known else None


def _percentile(ordered: Sequence[float], fraction: float) -> float:
    rank = fraction * (len(ordered) - 1)
    low = math.floor(rank)
    high = min(low + 1, len(ordered) - 1)
    return ordered[low] + (rank - low) * (ordered[high] - ordered[low])


def summarize(values: Mapping[int, float]) -> Dict[str, Any]:
    """Distribution of one metric over events, with the events that stand out."""
    if not values:
        return {"min": None, "max": None, "mean": None, "p95": None, "max_event_id": None, "outlier_event_ids": []}
    ordered = sorted(values.values())
    mean = fmean(ordered)
    deviation = math.sqrt(fmean([(value - mean) ** 2 for value in ordered]))
    return {"min": ordered[0], "max": ordered[-1], "mean": mean, "p95": _percentile(ordered, 0.95),
            "max_event_id": max(values, key=lambda event_id: values[event_id]),
            "outlier_event_ids": sorted(event_id for event_id, value in values.items() if value > mean + 3 * deviation > mean)}


def _incomplete_beta(a: float, b: float, x: float) -> float:
    """Regularised incomplete beta function by its continued fraction (Lentz)."""
    if x <= 0 or x >= 1:
        return 0.0 if x <= 0 else 1.0
    if x > (a + 1) / (a + b + 2):
        return 1 - _incomplete_beta(b, a, 1 - x)
    front = math.exp(math.lgamma(a + b) - math.lgamma(a) - math.lgamma(b) + a * math.log(x) + b * math.log1p(-x)) / a
    tiny = 1e-300
    c, d = 1.0, 1 / max(1 - (a + b) * x / (a + 1), tiny)
    result = d
    for m in range(1, 300):
        for numerator in (m * (b - m) * x / ((a + 2 * m - 1) * (a + 2 * m)),
                          -(a + m) * (a + b + m) * x / ((a + 2 * m) * (a + 2 * m + 1))):
            d = 1 + numerator * d
            d = 1 / (d if abs(d) > tiny else tiny)
            c = 1 + numerator / c
            c = c if abs(c) > tiny else tiny
            result *= c * d
        if abs(c * d - 1) < 1e-12:
            break
    return front * result


def student_t(degrees: float, confidence: float = CONFIDENCE) -> float:
    """Half width, in standard errors, of a two-sided interval for a mean."""
    low, high = 0.0, 1e6
    for _ in range(100):
        middle = (low + high) / 2
        outside = _incomplete_beta(degrees / 2, 0.5, degrees / (degrees + middle * middle))
        low, high = (middle, high) if outside > 1 - confidence else (low, middle)
    return high


def _side(samples: Sequence[float]) -> Dict[str, Any]:
    return {"samples": len(samples), "mean": fmean(samples), "median": median(samples), "min": min(samples), "max": max(samples)}


def _interval(baseline: Sequence[float], candidate: Sequence[float]) -> Tuple[float, float] | None:
    """Welch's interval for the difference of two means; None when a side has no spread to estimate from."""
    if len(baseline) < 2 or len(candidate) < 2:
        return None
    difference = fmean(candidate) - fmean(baseline)
    errors = [variance(side) / len(side) for side in (baseline, candidate)]
    total = sum(errors)
    if total == 0:
        return difference, difference
    degrees = total ** 2 / sum(error ** 2 / (len(side) - 1) for error, side in zip(errors, (baseline, candidate)))
    half = student_t(degrees) * math.sqrt(total)
    return difference - half, difference + half


def difference(baseline: Sequence[float], candidate: Sequence[float], restored: Sequence[float] = ()) -> Dict[str, Any]:
    """Candidate minus baseline. A baseline measured again afterwards shows how far the machine itself drifted."""
    pooled = [*baseline, *restored]
    drift = fmean(restored) - fmean(baseline) if restored else None
    delta = fmean(candidate) - fmean(pooled)
    reference = fmean(pooled)
    interval = _interval(pooled, candidate)
    if interval is None:
        verdict = "undetermined"
    else:
        noise = abs(drift or 0.0)
        verdict = "lower" if interval[1] < -noise else "higher" if interval[0] > noise else "within_noise"
    result = {"baseline": _side(baseline), "candidate": _side(candidate), "difference": delta,
              "relative": delta / reference if reference else None,
              "interval": list(interval) if interval else None, "verdict": verdict}
    if restored:
        result.update(restored=_side(restored), drift=drift)
    return result


def _read(record: Mapping[str, Any], path: str) -> Any:
    value: Any = record
    for key in path.split("."):
        value = value.get(key) if isinstance(value, Mapping) else None
    return value


def _check_conditions(records: Sequence[Tuple[str, Mapping[str, Any]]], fields: Sequence[str]) -> List[str]:
    """Refuse known differences; return the conditions nobody could read, which stay an open question."""
    differing, unread = [], []
    for field in fields:
        values = {name: _read(record, field) for name, record in records}
        known = {repr(value) for value in values.values() if value not in (UNKNOWN, None)}
        if len(known) > 1:
            differing.append({"condition": field, **values})
        elif len(known) == 0 or any(value in (UNKNOWN, None) for value in values.values()):
            unread.append(field)
    if differing:
        raise ConditionsDiffer(differing)
    return unread


def _samples_by_event(record: Mapping[str, Any]) -> Dict[int, List[float]]:
    return {int(row["event_id"]): row["samples"] for row in record["events"] if None not in row["samples"] and row["samples"]}


def _totals(events: Iterable[List[float]]) -> List[float]:
    """Sum over events, sample by sample: every sample measured all of them in one go."""
    return [sum(values) for values in zip(*events)]


def _check_complete(sides: Mapping[str, Mapping[str, Any]]) -> None:
    """A record cut down to its most expensive events lacks exactly the ones that became cheap."""
    for name, record in sides.items():
        measured = _read(record, "summary.measured_events")
        if measured is not None and measured > len(record["events"]):
            raise ValueError(f"The {name} set lists {len(record['events'])} of the {measured} events it measured for "
                             f"{record['metric']['name']}; measure again with max_events of at least {measured}")


def _compare_events(sides: Mapping[str, Mapping[str, Any]], pairs: Mapping[int, int], limit: int, additive: bool) -> Dict[str, Any]:
    events = {name: _samples_by_event(record) for name, record in sides.items()}
    shared = [(left, right) for left, right in pairs.items()
              if left in events["baseline"] and right in events["candidate"] and ("restored" not in events or left in events["restored"])]
    rows = [{"event_id": left, **({"candidate_event_id": right} if right != left else {}),
             **difference(events["baseline"][left], events["candidate"][right], events.get("restored", {}).get(left, ()))}
            for left, right in shared]
    rows.sort(key=lambda row: -abs(row["difference"]))
    result: Dict[str, Any] = {
        "compared_events": len(rows), "events": rows[:limit],
        "unmatched_events": {"baseline": len(events["baseline"]) - len(rows), "candidate": len(events["candidate"]) - len(rows)}}
    if additive and rows:
        result["total"] = difference(
            _totals([events["baseline"][left] for left, _ in shared]), _totals([events["candidate"][right] for _, right in shared]),
            _totals([events["restored"][left] for left, _ in shared]) if "restored" in events else ())
    return result


def _metric_key(record: Mapping[str, Any]) -> Tuple[str, str, str]:
    metric = record["metric"]
    return str(metric["source"]), str(metric["name"]), str(metric["unit"])


def compare(baseline: Mapping[str, Any], candidate: Mapping[str, Any], restored: Mapping[str, Any] | None = None, *,
            event_pairs: Mapping[int, int] | None = None, limit: int = 50) -> Dict[str, Any]:
    """Compare two measurement sets metric by metric. Raises ConditionsDiffer when they cannot be compared."""
    sets = {"baseline": baseline, "candidate": candidate, **({"restored": restored} if restored is not None else {})}
    unread = _check_conditions([(name, item["conditions"]) for name, item in sets.items()], _SHARED_CONDITIONS)
    records = {name: {_metric_key(record): record for record in item["measurements"]} for name, item in sets.items()}
    shared = [key for key in records["baseline"] if all(key in side for side in records.values())]
    if not shared:
        raise ValueError("The measurement sets have no metric in common")
    comparisons = []
    for key in shared:
        sides = {name: side[key] for name, side in records.items()}
        unread += [field for field in _check_conditions(list(sides.items()), _SHARED_METHOD) if field not in unread]
        first = sides["baseline"]
        entry = {"metric": first["metric"], "scope": first["scope"]}
        if first["scope"] == "frame":
            entry.update(difference(first["samples"], sides["candidate"]["samples"], sides.get("restored", {}).get("samples", ())))
        else:
            _check_complete(sides)
            pairs = event_pairs if event_pairs is not None else {event_id: event_id for event_id in _samples_by_event(first)}
            entry.update(_compare_events(sides, pairs, limit, key[2] in ADDITIVE_UNITS))
        comparisons.append(entry)
    left_out = sorted({key[1] for side in records.values() for key in side} - {key[1] for key in shared})
    return {"confidence": CONFIDENCE, "comparisons": comparisons, "metrics_not_in_every_set": left_out, "unverified_conditions": unread}
