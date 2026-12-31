"""Nsight Graphics' GPU Trace: recording an application, and the tables it exports."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import List, Mapping, Sequence

from gpu_tool.host.program import ProgramResult, run_checked
from gpu_tool.native import programs
from gpu_tool.platform import host, process

_PLATFORMS = {"windows-x64": "Windows", "linux-x64": "Linux (x86_64)"}
# The replay needs a moment to load the capture and warm up. Nsight's own default bounds how long a trace may take.
START_AFTER_MS, TIMEOUT_S = 5000, 240.0
CLOCKS = ("base", "boost", "unaltered")


@dataclass(frozen=True)
class Settings:
    """What GPU Trace offers beyond its defaults, in Nsight's own terms. None leaves the choice to Nsight."""

    frames: int = 1
    max_duration_ms: int = 1000
    gpu_clocks: str = "base"
    architecture: str | None = None
    metric_set_name: str | None = None
    multi_pass_metrics: bool = False
    real_time_shader_profiler: bool = False


def command(ngfx: Path, application: Sequence[str], *, environment: Mapping[str, str], working_dir: Path, output_dir: Path,
            start_after_ms: int, timeout_s: float, settings: Settings) -> List[str]:
    arguments = [
        str(ngfx), "--activity=GPU Trace Profiler", f"--platform={_PLATFORMS[host.host_target()]}", f"--exe={application[0]}",
        f"--args={process.join_arguments(application[1:])}", f"--dir={working_dir}", f"--output-dir={output_dir}",
        f"--start-after-ms={start_after_ms}", f"--limit-to-frames={settings.frames}", f"--max-duration-ms={settings.max_duration_ms}",
        f"--trace-timeout={round(timeout_s)}", f"--set-gpu-clocks={settings.gpu_clocks}", "--auto-export"]
    if environment:
        arguments.append("--env=" + " ".join(f"{name}={value};" for name, value in environment.items()))
    if settings.architecture is not None:
        arguments.append(f"--architecture={settings.architecture}")
    if settings.metric_set_name is not None:
        arguments.append(f"--metric-set-name={settings.metric_set_name}")
    if settings.multi_pass_metrics:
        arguments.append("--multi-pass-metrics")
    if settings.real_time_shader_profiler:
        arguments.append("--real-time-shader-profiler")
    return arguments


def record(application: Sequence[str], *, environment: Mapping[str, str], working_dir: Path, output_dir: Path, start_after_ms: int,
           timeout_s: float, settings: Settings) -> ProgramResult:
    """Launch the application under GPU Trace, record it once and export the result into ``output_dir``."""
    return run_checked(
        command(programs.locate("ngfx").path, application, environment=environment, working_dir=working_dir, output_dir=output_dir,
                start_after_ms=start_after_ms, timeout_s=timeout_s, settings=settings),
        name="ngfx", output_dir=output_dir, timeout_s=timeout_s + start_after_ms / 1000)
