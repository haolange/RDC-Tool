"""`gpu-tool native`: hand this console to a vendor's own program, or list the ones GPU Tool knows."""

from __future__ import annotations

import sys
from typing import List

from gpu_tool.core.contracts import canonical_exception, canonical_success
from gpu_tool.errors import CoreError
from gpu_tool.host.program import run_foreground
from gpu_tool.io_utils import safe_json_text, safe_stream_write
from gpu_tool.native import programs


def run_native(tool: str | None, arguments: List[str]) -> int:
    """The program keeps this console, the working directory and its own exit status; nothing is recorded."""
    if tool is None:
        safe_stream_write(safe_json_text(canonical_success(
            result_kind="native.list_tools", data={"tools": programs.describe_all()}, transport="cli"), indent=2) + "\n", sys.stdout)
        return 0
    try:
        located = programs.locate(tool)
        return run_foreground([str(located.path), *(arguments[1:] if arguments[:1] == ["--"] else arguments)])
    except CoreError as exc:
        safe_stream_write(safe_json_text(canonical_exception("gpu_tool.native", exc, transport="cli"), indent=2) + "\n", sys.stdout)
        return 1
