"""native.* operations: vendor programs with the vendor's own arguments."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict

from gpu_tool.core import envelope
from gpu_tool.core.output_directory import OutputDirectory, absolute_directory
from gpu_tool.host import program
from gpu_tool.native import programs
from gpu_tool.native_calls import offload

_SHOWN_OUTPUT = 32 * 1024
_DEFAULT_TIMEOUT_S = 300.0


async def dispatch(action: str, args: Dict[str, Any]) -> envelope.Outcome:
    if action == "list_tools":
        return envelope.success(tools=await offload(programs.describe_all))
    if action == "run":
        known = programs.known(args["tool"])
        if known.mcp:
            return envelope.failure(
                f"{known.name} is an MCP server; connect an MCP client to it instead of running it", code="native_tool_is_server",
                category="validation", details={"tool": known.name, "mcp": dict(known.mcp), "listed_by": "native.list_tools"})
        located = await offload(programs.locate, known.name)
        output = OutputDirectory.open(args.get("output_dir"), f"native/{known.name}")
        working_dir = absolute_directory(args["working_dir"], "working_dir") if "working_dir" in args else output.path
        return await offload(_run, [str(located.path), *args["arguments"]], known.name, output, working_dir,
                             float(args.get("timeout_s", _DEFAULT_TIMEOUT_S)))
    return envelope.failure(f"Unsupported native action: {action}", code="runtime_error")


def _run(command: list[str], name: str, output: OutputDirectory, working_dir: Path, timeout_s: float) -> envelope.Outcome:
    result = program.run_checked(command, name=name, output_dir=output.path, timeout_s=timeout_s, cwd=working_dir)
    stdout, stdout_truncated = program.read_tail(result.stdout_path, _SHOWN_OUTPUT)
    stderr, stderr_truncated = program.read_tail(result.stderr_path, _SHOWN_OUTPUT)
    return envelope.success(
        tool=name, command=command, exit_code=result.exit_code, duration_s=round(result.duration_s, 3),
        stdout=stdout, stdout_truncated=stdout_truncated, stderr=stderr, stderr_truncated=stderr_truncated,
        stdout_path=str(result.stdout_path), stderr_path=str(result.stderr_path), **output.written())
