"""trace.* operations that need a replay; the others are served the same way everywhere."""

from __future__ import annotations

from typing import Any, Dict

from gpu_tool.backends.nvidia import traces as nvidia_traces
from gpu_tool.backends.operations import trace as shared
from gpu_tool.backends.renderdoc import replay_access, traces
from gpu_tool.core import envelope
from gpu_tool.errors import CoreError


@replay_access._guard_rejection
async def dispatch(action: str, args: Dict[str, Any]) -> envelope.Outcome:
    if action == "collect" and "session_id" in args:
        return await _collect(args)
    if action == "load" and "session_id" in args:
        passes, names = await traces.frame_index(args["session_id"])
        return await shared.load(args, passes=passes, event_names=names)
    return await shared.dispatch(action, args)


async def _collect(args: Dict[str, Any]) -> envelope.Outcome:
    session_id, metric_ids = args["session_id"], args.get("metric_ids")
    on_device = bool(traces.remote_device(session_id))
    source = args.get("source") or (shared.PERFETTO if on_device else traces.SOURCE)
    if (source == shared.PERFETTO) != on_device and source != traces.SOURCE:
        raise CoreError(code="validation_error", category="validation", details={"source": source, "remote_device": on_device},
                        message=f"Source {source} does not observe a replay {'on an Android device' if on_device else 'on this host'}")
    if source == nvidia_traces.SOURCE and metric_ids is not None:
        raise CoreError(code="validation_error", category="validation", details={"source": source},
                        message="Nsight records metric sets, not single metrics; choose one with nvidia.collect_gpu_trace")
    if source == traces.SOURCE:
        recorded = await traces.collect_replay(session_id, metric_ids)
        directory = shared.new_directory(source)
    elif source == nvidia_traces.SOURCE:
        directory = shared.new_directory(source)
        recorded = await traces.collect_nsight(session_id, directory, duration_s=args.get("duration_s", 1.0))
    else:
        directory = shared.new_directory(source)
        recorded = await traces.collect_on_device(
            session_id, directory, metric_ids=metric_ids, duration_s=args.get("duration_s", 2.0),
            period_us=args.get("sampling_period_us", shared.DEFAULT_PERIOD_US), per_draw=args.get("per_draw", False))
    return envelope.success(session_id=session_id, **await shared.store(recorded, directory),
                            restored_event_id=replay_access._active_event(session_id), replay_state_restored=True)
