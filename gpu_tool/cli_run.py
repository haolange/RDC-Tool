"""`gpu-tool run`: execute a script as `__main__` in this process, with this installation's Python."""

from __future__ import annotations

import os
import sys
import types
from pathlib import Path
from typing import List, Optional

from gpu_tool.core.contracts import canonical_error
from gpu_tool.io_utils import safe_json_text, safe_stream_write
from gpu_tool.runtime_paths import tools_root


def run_script(script: str, script_args: List[str], *, daemon_context: Optional[str] = None) -> int:
    """Run the script and return its exit status; SystemExit and uncaught exceptions end the process as usual.

    The script runs here rather than in a child, so that argv, the exit status,
    signals and Ctrl-C are the interpreter's own.
    """
    path = Path(script).resolve()
    try:
        source = path.read_bytes()
    except OSError as exc:
        safe_stream_write(safe_json_text(canonical_error(
            result_kind="gpu_tool.run", code="script_not_found", category="validation",
            message=f"cannot read script {script}: {exc.strerror}", details={"script": str(path)}, transport="cli",
        ), indent=2) + "\n", sys.stdout)
        return 1
    if daemon_context is not None:
        os.environ["GPU_TOOL_CONTEXT"] = daemon_context
    sys.argv = [script, *script_args]
    # What `python script.py` would see: the script's directory instead of the launcher's.
    launcher_directory = tools_root() / "cli"
    sys.path[:] = [str(path.parent), *(item for item in sys.path if Path(item).resolve() != launcher_directory)]
    module = types.ModuleType("__main__")
    module.__file__ = str(path)
    sys.modules["__main__"] = module
    _hide_launcher_frames(str(path))
    exec(compile(source, str(path), "exec", dont_inherit=True), module.__dict__)  # noqa: S102
    return 0


def _hide_launcher_frames(script: str) -> None:
    """An uncaught exception's traceback starts at the script, as it would without this launcher."""
    report = sys.excepthook

    def excepthook(kind, error, traceback):  # type: ignore[no-untyped-def]
        while traceback is not None and traceback.tb_frame.f_code.co_filename != script:
            traceback = traceback.tb_next
        report(kind, error.with_traceback(traceback), traceback)

    sys.excepthook = excepthook
