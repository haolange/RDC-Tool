"""Apple's Metal command line tools and what the system says about its GPU."""

from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, List, Sequence, Tuple

from gpu_tool.errors import CoreError
from gpu_tool.host.program import read_tail, run_checked
from gpu_tool.native import programs
from gpu_tool.platform import process

_SHOWN_OUTPUT = 256 * 1024


@dataclass(frozen=True)
class AppleGpu:
    name: str
    cores: str
    metal: str


def gpus() -> List[AppleGpu]:
    """``system_profiler`` lists every GPU with its core count and the newest Metal family it supports."""
    try:
        completed = process.run_tool(["system_profiler", "SPDisplaysDataType", "-json"], capture_output=True, timeout=30.0, check=True)
        entries = json.loads(completed.stdout)["SPDisplaysDataType"]
    except (OSError, subprocess.SubprocessError, ValueError, KeyError) as exc:
        raise CoreError(code="gpu_enumeration_failed", category="runtime", message=f"system_profiler did not list this Mac's GPUs: {exc}") from exc
    return [AppleGpu(str(entry.get("sppci_model", entry.get("_name", ""))), str(entry.get("sppci_cores", "")),
                     str(entry.get("spdisplays_mtlgpufamilysupport", ""))) for entry in entries]


def inspect_gputrace(trace: Path, commands: Sequence[str], output_dir: Path, *, timeout_s: float) -> Tuple[str, bool]:
    """gpudebug's text answer to its own commands on a .gputrace, and whether its beginning was left out."""
    command = [str(programs.locate("gpudebug").path), "--oneshot", "-t", str(trace)]
    for item in commands:
        command += ["-c", item]
    result = run_checked(command, name="gpudebug", output_dir=output_dir, timeout_s=timeout_s)
    return read_tail(result.stdout_path, _SHOWN_OUTPUT)


def collect_performance(last: str, output_dir: Path, *, timeout_s: float) -> None:
    """Fetch the performance records macOS kept for the given time, for example ``5m``, as .atrc files."""
    run_checked([str(programs.locate("metalperftrace").path), "collect", str(output_dir), "--last", last],
                name="metalperftrace-collect", output_dir=output_dir, timeout_s=timeout_s)


def performance_records(files: Iterable[Path]) -> List[Path]:
    """The .atrc records these files are or lie in, whether macOS writes one as a file or as a package."""
    return sorted({item for path in files for item in (path, *path.parents) if item.suffix == ".atrc"})


def performance_overview(record: Path, output_dir: Path, *, timeout_s: float) -> Any:
    """metalperftrace's own JSON summary of an .atrc file, unchanged."""
    result = run_checked([str(programs.locate("metalperftrace").path), "overview", str(record), "--json"],
                         name="metalperftrace-overview", output_dir=output_dir, timeout_s=timeout_s)
    text = result.stdout_path.read_text(encoding="utf-8", errors="replace")
    try:
        return json.loads(text)
    except ValueError as exc:
        raise CoreError(code="unrecognized_format", category="runtime", message=f"metalperftrace did not print JSON: {exc}",
                        details={"record": str(record), "stdout_path": str(result.stdout_path)}) from exc
