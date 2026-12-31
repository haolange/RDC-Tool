"""apple.* operations: Metal traces and performance records, as Apple's tools describe them."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict

from gpu_tool.core import envelope
from gpu_tool.core.output_directory import OutputDirectory
from gpu_tool.errors import ValidationError
from gpu_tool.native import metal
from gpu_tool.native_calls import offload

_DEFAULT_TIMEOUT_S = 300.0


async def dispatch(action: str, args: Dict[str, Any]) -> envelope.Outcome:
    timeout_s = float(args.get("timeout_s", _DEFAULT_TIMEOUT_S))
    if action == "inspect_gputrace":
        trace = Path(args["trace_path"])
        if not trace.is_absolute() or not trace.exists():
            raise ValidationError("trace_path must be the absolute path of an existing .gputrace", {"trace_path": args["trace_path"]})
        output = OutputDirectory.open(None, "apple/gpudebug")
        text, truncated = await offload(metal.inspect_gputrace, trace, args["commands"], output.path, timeout_s=timeout_s)
        return envelope.success(trace_path=str(trace), commands=args["commands"], output=text, output_truncated=truncated, **output.written())
    if action == "collect_performance":
        output = OutputDirectory.open(args.get("output_dir"), "apple/performance")
        await offload(metal.collect_performance, args["last"], output.path, timeout_s=timeout_s)
        records = metal.performance_records(output.changed())
        overviews = [{"record_path": str(record), "overview": await offload(metal.performance_overview, record, output.path, timeout_s=timeout_s)}
                     for record in records]
        return envelope.success(last=args["last"], records=overviews, **output.written())
    return envelope.failure(f"Unsupported apple action: {action}", code="runtime_error")
