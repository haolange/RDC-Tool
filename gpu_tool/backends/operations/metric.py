"""metric.* operations that need no replay: metrics a device's driver registers, and comparisons."""

from __future__ import annotations

from typing import Any, Dict, List, Mapping, Sequence

from gpu_tool.backends import workers
from gpu_tool.backends.android import devices as android_devices
from gpu_tool.backends.android import metrics as android_metrics
from gpu_tool.computation import measurement
from gpu_tool.core import envelope
from gpu_tool.core.metrics import Metric
from gpu_tool.errors import CoreError
from gpu_tool.native.perfetto import service
from gpu_tool.native_calls import offload


async def dispatch(action: str, args: Dict[str, Any]) -> envelope.Outcome:
    if action == "list":
        return listed(args, await offload(_device_metrics, args), {})
    if action == "describe":
        for metric in await offload(_device_metrics, args):
            if metric.metric_id == args["metric_id"]:
                return envelope.success(metric=metric.payload())
        return envelope.failure(f"The device does not offer the metric {args['metric_id']}", code="metric_not_found", category="not_found",
                                details={"unknown_metrics": [args["metric_id"]], "listed_by": "metric.list"})
    if action == "compare":
        return _compare(args)
    return envelope.failure(f"Unsupported metric action: {action}", code="runtime_error")


def _device_metrics(args: Mapping[str, Any]) -> List[Metric]:
    if "session_id" in args:
        raise workers.session_needs_renderdoc(args["session_id"])
    device_id = args["device_id"]
    if not android_devices.is_android(device_id):
        raise CoreError(code="metrics_need_replay", category="validation", details={"device_id": device_id},
                        message="This GPU's metrics are known once a capture is replayed on it: open one with options.device_id "
                                "and pass the session_id")
    specs = service.gpu_data_sources(android_devices.open_device(device_id)).counter_specs()
    return [android_metrics.describe(spec) for spec in specs.values()]


def listed(args: Mapping[str, Any], metrics: Sequence[Metric], unusable: Mapping[str, str]) -> envelope.Outcome:
    query = str(args.get("query") or "").lower()
    matching = [metric for metric in metrics
                if args.get("category") in (None, metric.category) and args.get("source") in (None, metric.source)
                and query in f"{metric.name} {metric.native_category} {metric.unified or ''} {metric.description}".lower()]
    offset, end, paging = envelope.page(args, len(matching), 200)
    return envelope.success(
        **{key: args[key] for key in ("session_id", "device_id") if key in args},
        metrics=[{**metric.label(), "native_category": metric.native_category, "mapping": metric.mapping} for metric in matching[offset:end]],
        pagination=paging,
        unusable_sources=[{"source": source, "reason": reason} for source, reason in sorted(unusable.items())])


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
