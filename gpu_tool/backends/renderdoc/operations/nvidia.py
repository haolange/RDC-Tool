"""nvidia.* operations on a replay; an application is traced the same way everywhere."""

from __future__ import annotations

from dataclasses import asdict
from typing import Any, Dict

from gpu_tool.backends.operations import nvidia as shared
from gpu_tool.backends.renderdoc import replay_access, traces
from gpu_tool.core import envelope
from gpu_tool.core.output_directory import OutputDirectory
from gpu_tool.native.nsight import gpu_trace


@replay_access._guard_rejection
async def dispatch(action: str, args: Dict[str, Any]) -> envelope.Outcome:
    if action == "collect_gpu_trace" and "session_id" in args:
        output = OutputDirectory.open(args.get("output_dir"), "nvidia/gpu-trace")
        replay = await traces.record_with_nsight(
            args["session_id"], output.path, shared.settings(args), start_after_ms=args.get("start_after_ms", gpu_trace.START_AFTER_MS),
            timeout_s=float(args.get("timeout_s", gpu_trace.TIMEOUT_S)))
        return shared.collected(output, session_id=args["session_id"], replay=asdict(replay))
    return await shared.dispatch(action, args)
