"""This Mac's GPU, and what Apple's command line tools let us observe on it."""

from __future__ import annotations

from typing import Any, Dict, List, Tuple

from gpu_tool.core.devices import Capability, Device
from gpu_tool.core.metrics import UNKNOWN
from gpu_tool.errors import CoreError
from gpu_tool.native import metal, programs
from gpu_tool.platform import host

BACKEND = "apple"
_PREFIX = "host:apple:"
_NEEDS_RENDERDOC = ("event_timing", "frame_timing", "pipeline_statistics", "hardware_counters", "shader_debug", "pixel_history", "native_isa")


def is_apple(device_id: str) -> bool:
    return device_id.startswith(_PREFIX)


def list_devices() -> Tuple[List[Device], List[Dict[str, Any]]]:
    if host.host_target() not in programs.known("gpudebug").hosts:
        return [], []  # Not a host this backend is for, so there is nothing missing to report.
    try:
        found = metal.gpus()
    except CoreError as exc:
        return [], [{"backend": BACKEND, "reason": str(exc)}]
    # The driver is part of macOS, so its version is the system's.
    return [Device(device_id=f"{_PREFIX}{index}", vendor="apple", name=gpu.name, driver=host.system_version(), backend=BACKEND, location="host",
                   apis=("Metal",), architecture=f"{gpu.cores} cores" if gpu.cores else UNKNOWN) for index, gpu in enumerate(found)], []


def capabilities() -> List[Capability]:
    return [*(Capability(name, "unsupported", BACKEND, "", (), "RenderDoc does not run on macOS, and Apple's tools report this only as text; "
                         "ask gpudebug through apple.inspect_gputrace") for name in _NEEDS_RENDERDOC),
            _tool_capability("hardware_trace", "gpudebug", ("apple.inspect_gputrace", "apple.collect_performance"))]


def _tool_capability(name: str, program: str, operations: Tuple[str, ...]) -> Capability:
    try:
        located = programs.locate(program)
    except programs.ProgramUnavailable as exc:
        return Capability(name, "locked", BACKEND, program, operations, str(exc),
                          ("Install the Xcode or macOS version that contains the Metal command line tools", f"Or set {programs.known(program).override}"))
    return Capability(name, "available", BACKEND, program, operations, f"{located.path} reads .gputrace files recorded on this Mac")
