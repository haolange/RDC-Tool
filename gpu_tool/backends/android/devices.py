"""Android devices as GPUs to measure, and what their tracing service lets us observe."""

from __future__ import annotations

from typing import Any, Dict, List, Tuple

from gpu_tool.core.devices import Capability, Device
from gpu_tool.core.metrics import UNKNOWN
from gpu_tool.errors import CoreError
from gpu_tool.native.android import adb
from gpu_tool.native.perfetto import service

BACKEND = "android"
_PREFIX = "android:"
_REPLAY = ("renderdoc.connect", "capture.open_replay")
# RenderDoc answers for these, once a capture is replayed on the device.
_NEEDS_REPLAY = {
    "event_timing": ("metric.get_event_durations", "metric.sample"), "frame_timing": ("metric.get_frame_timing",),
    "pipeline_statistics": ("metric.list", "metric.sample"), "shader_debug": ("shader_debug.start",),
    "pixel_history": ("texture.get_pixel_history",), "native_isa": ("shader.get_disassembly",),
}


def is_android(device_id: str) -> bool:
    return device_id.startswith(_PREFIX)


def open_device(device_id: str) -> adb.Device:
    return adb.Device(device_id.removeprefix(_PREFIX))


def list_devices() -> Tuple[List[Device], List[Dict[str, Any]]]:
    """Devices the running adb server knows, and what kept the others out."""
    try:
        found = adb.connected_devices()
    except (OSError, ValueError) as exc:
        return [], [{"backend": BACKEND, "reason": f"No adb server answered ({exc}). Start one with `gpu-tool native adb -- start-server`"}]
    devices, unusable = [], []
    for item in found:
        if item.state != "device":
            unusable.append({"backend": BACKEND, "reason": f"adb reports {item.serial} as {item.state}"})
            continue
        try:
            devices.append(describe(adb.Device(item.serial)))
        except CoreError as exc:
            unusable.append({"backend": BACKEND, "reason": str(exc)})
    return devices, unusable


def describe(device: adb.Device) -> Device:
    vendor, name, driver = _gpu(device)
    properties = device.properties("ro.soc.model", "ro.board.platform", "ro.product.cpu.abi")
    return Device(device_id=f"{_PREFIX}{device.serial}", vendor=vendor, name=name, driver=driver, backend=BACKEND, location="android",
                  apis=("OpenGL", "Vulkan"), architecture=properties["ro.soc.model"] or properties["ro.board.platform"] or UNKNOWN)


def _gpu(device: adb.Device) -> Tuple[str, str, str]:
    """Vendor, renderer and version, which SurfaceFlinger prints as ``GLES: Qualcomm, Adreno (TM) 740, OpenGL ES 3.2 V@...``."""
    for line in device.shell("dumpsys", "SurfaceFlinger").decode("utf-8", "replace").splitlines():
        label, _, rest = line.strip().partition(":")
        parts = [part.strip() for part in rest.split(",", 2)]
        if label == "GLES" and len(parts) == 3:
            return parts[0].lower(), parts[1], parts[2]
    return UNKNOWN, UNKNOWN, UNKNOWN


def capabilities(device: adb.Device) -> List[Capability]:
    pending = "RenderDoc answers this once a capture is replayed on the device: connect with renderdoc.connect and open it there"
    return [*(Capability(name, "unverified", "renderdoc", "", (*_REPLAY, *operations), pending) for name, operations in _NEEDS_REPLAY.items()),
            *trace_capabilities(device)]


def trace_capabilities(device: adb.Device) -> List[Capability]:
    """Counters and traces need no replay; the driver decides whether they exist."""
    counters, traces = ("metric.list", "trace.collect"), ("trace.collect", "trace.query")

    def both(state: str, reason: str, unlock: Tuple[str, ...] = ()) -> List[Capability]:
        return [Capability("hardware_counters", state, BACKEND, "perfetto", counters, reason, unlock),
                Capability("hardware_trace", state, BACKEND, "perfetto", traces, reason, unlock)]

    try:
        offered = service.gpu_data_sources(device)
    except CoreError as exc:
        enabled = device.properties("persist.traced.enable")["persist.traced.enable"]
        if enabled == "1":
            return both("unsupported", str(exc))
        return both("locked", "The tracing service is switched off on this device",
                    (f"adb -s {device.serial} shell setprop persist.traced.enable 1", "Repeat the request"))
    return [
        Capability("hardware_counters", "available", BACKEND, ", ".join(offered.counters), counters) if offered.counters else
        Capability("hardware_counters", "unsupported", BACKEND, "perfetto", counters,
                   f"The GPU driver registers no {service.COUNTERS} data source with the tracing service"),
        Capability("hardware_trace", "available", BACKEND, ", ".join([*offered.render_stages, *offered.counters]), traces)
        if offered.render_stages or offered.counters else
        Capability("hardware_trace", "unsupported", BACKEND, "perfetto", traces,
                   f"The GPU driver registers neither {service.RENDER_STAGES} nor {service.COUNTERS} with the tracing service"),
    ]
