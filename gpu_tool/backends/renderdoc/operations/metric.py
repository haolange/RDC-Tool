"""metric.* operations."""

from __future__ import annotations

from typing import Any, Dict, List

from gpu_tool.backends.operations import metric as shared
from gpu_tool.backends.renderdoc import gpu_identity, metrics, replay_access
from gpu_tool.core import envelope
from gpu_tool.errors import CoreError
from gpu_tool.native.renderdoc.counters import EVENT_DURATION, FRAME_DURATION

_GPU_DURATION = f"{gpu_identity.BACKEND}:{EVENT_DURATION}"


def _rejected(message: str) -> CoreError:
    return CoreError(code="validation_error", message=message, category="validation", details={
        "failure_stage": "validate_measurement", "effects_attempted": False, "context_preserved": True})


def _event_range(args: Dict[str, Any]) -> tuple[int, int] | None:
    given = args.get("event_range")
    if given is None:
        return None
    first, last = given["start_event_id"], given["end_event_id"]
    if last < first:
        raise _rejected("event_range.end_event_id is before start_event_id")
    return first, last


async def _measured(session_id: str, measurements: List[Dict[str, Any]], *, warmup: int) -> envelope.Outcome:
    return envelope.success(
        session_id=session_id, conditions=await metrics.conditions(session_id, warmup=warmup), measurements=measurements,
        restored_event_id=replay_access._active_event(session_id), replay_state_restored=True)


@replay_access._guard_rejection
async def dispatch(action: str, args: Dict[str, Any]) -> envelope.Outcome:
    if action == "list":
        return await _list(args)
    if action == "describe":
        available, _ = await metrics.catalog(args["session_id"])
        return envelope.success(metric=metrics.describe(metrics.select(available, [args["metric_id"]])[0]).payload())
    if action == "sample":
        session_id, warmup = args["session_id"], args.get("warmup", 0)
        event_range = _event_range(args)
        available, _ = await metrics.catalog(session_id)
        chosen = metrics.select(available, args["metric_ids"])
        if any(counter.counter_id == FRAME_DURATION for counter in chosen):
            raise _rejected("The frame duration has no per-event values; measure it with metric.get_frame_timing")
        return await _measured(session_id, await metrics.measure_events(
            session_id, chosen, event_range=event_range, samples=args.get("samples", 1), warmup=warmup), warmup=warmup)
    if action == "get_event_durations":
        session_id, warmup = args["session_id"], args.get("warmup", 0)
        event_range = _event_range(args)
        available, _ = await metrics.catalog(session_id)
        if _GPU_DURATION not in available:
            return envelope.failure("The driver has no GPU timestamps for this replay", code="event_timing_unavailable",
                                    category="capability", details={"session_id": session_id})
        return await _measured(session_id, await metrics.measure_events(
            session_id, [available[_GPU_DURATION]], event_range=event_range, samples=args.get("samples", 1), warmup=warmup,
            limit=args.get("max_events", 200)), warmup=warmup)
    if action == "get_frame_timing":
        session_id, warmup = args["session_id"], args.get("warmup", 1)
        return await _measured(session_id, [await metrics.measure_frame(session_id, samples=args.get("samples", 3), warmup=warmup)],
                               warmup=warmup)
    return await shared.dispatch(action, args)


async def _list(args: Dict[str, Any]) -> envelope.Outcome:
    available, unusable = await metrics.catalog(args["session_id"])
    described = [metrics.describe(counter) for counter in available.values()]
    query = str(args.get("query") or "").lower()
    matching = [metric for metric in described
                if args.get("category") in (None, metric.category) and args.get("source") in (None, metric.source)
                and query in f"{metric.name} {metric.native_category} {metric.unified or ''} {metric.description}".lower()]
    offset, end, paging = envelope.page(args, len(matching), 200)
    return envelope.success(
        session_id=args["session_id"],
        metrics=[{**metric.label(), "native_category": metric.native_category, "mapping": metric.mapping} for metric in matching[offset:end]],
        pagination=paging,
        unusable_sources=[{"source": source, "reason": reason} for source, reason in sorted(unusable.items())])
