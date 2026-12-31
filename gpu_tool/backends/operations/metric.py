"""metric.* operations that need no replay."""

from __future__ import annotations

from typing import Any, Dict

from gpu_tool.computation import measurement
from gpu_tool.core import envelope


async def dispatch(action: str, args: Dict[str, Any]) -> envelope.Outcome:
    if action == "compare":
        return _compare(args)
    return envelope.failure(f"Unsupported metric action: {action}", code="runtime_error")


def _compare(args: Dict[str, Any]) -> envelope.Outcome:
    baseline, candidate, restored = args["baseline"], args["candidate"], args.get("restored")
    pairs = args.get("event_pairs")
    captures = [item["conditions"]["workload"].get("capture_sha256") for item in (baseline, candidate)]
    per_event = any(item["scope"] == "event" for item in baseline["measurements"])
    if pairs is None and per_event and captures[0] != captures[1]:
        return envelope.failure(
            "Event ids of two captures name different events; pass event_pairs, for example from graph.diff_captures",
            code="event_pairs_required", category="validation", details={"baseline_capture": captures[0], "candidate_capture": captures[1]})
    try:
        result = measurement.compare(
            baseline, candidate, restored, limit=int(args.get("limit", 50)),
            event_pairs=None if pairs is None else {pair["baseline_event_id"]: pair["candidate_event_id"] for pair in pairs})
    except measurement.ConditionsDiffer as exc:
        return envelope.failure(str(exc), code="measurement_conditions_differ", category="validation",
                                details={"differences": exc.differences})
    except ValueError as exc:
        return envelope.failure(str(exc), code="validation_error", category="validation")
    changed = {name: item["conditions"]["workload"] for name, item in (("baseline", baseline), ("candidate", candidate))}
    return envelope.success(**result, workloads=changed)
