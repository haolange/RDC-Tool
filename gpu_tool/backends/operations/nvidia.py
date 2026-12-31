"""nvidia.* operations: Nsight Graphics in its own terms."""

from __future__ import annotations

from typing import Any, Dict

from gpu_tool.backends import workers
from gpu_tool.core import envelope, exported_tables
from gpu_tool.core.output_directory import OutputDirectory, absolute_directory
from gpu_tool.native.nsight import gpu_trace
from gpu_tool.native_calls import offload


async def dispatch(action: str, args: Dict[str, Any]) -> envelope.Outcome:
    if action == "collect_gpu_trace":
        if "session_id" in args:
            raise workers.session_needs_renderdoc(args["session_id"])
        output = OutputDirectory.open(args.get("output_dir"), "nvidia/gpu-trace")
        application = args["application"]
        await offload(
            gpu_trace.record, [application["executable"], *application.get("arguments", [])], environment=application.get("environment", {}),
            working_dir=absolute_directory(application["working_dir"], "application.working_dir"), output_dir=output.path,
            start_after_ms=args.get("start_after_ms", gpu_trace.START_AFTER_MS), timeout_s=float(args.get("timeout_s", gpu_trace.TIMEOUT_S)),
            settings=settings(args))
        return collected(output)
    return envelope.failure(f"Unsupported nvidia action: {action}", code="runtime_error")


def settings(args: Dict[str, Any]) -> gpu_trace.Settings:
    chosen = gpu_trace.Settings.__dataclass_fields__.keys() & args.keys()
    return gpu_trace.Settings(**{name: args[name] for name in chosen})


def collected(output: OutputDirectory, **data: Any) -> envelope.Outcome:
    """Where Nsight wrote its trace, and the tables of its export."""
    tables = [table.summary(str(path.relative_to(output.path))) for path in output.changed()
              if exported_tables.is_table(path) and (table := exported_tables.read(path)) is not None]
    return envelope.success(tables=tables, **data, **output.written())
