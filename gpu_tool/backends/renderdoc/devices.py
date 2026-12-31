"""The GPUs RenderDoc replays on, and what a replay there can observe."""

from __future__ import annotations

from typing import Any, Dict, Iterable, List, Mapping, Sequence

from gpu_tool.backends.android import devices as android_devices
from gpu_tool.backends.nvidia import traces as nvidia_traces
from gpu_tool.backends.renderdoc import live_state, replay_access
from gpu_tool.backends.renderdoc.gpu_identity import BACKEND, describe_gpu
from gpu_tool.core.devices import Capability, Device
from gpu_tool.core.metrics import UNKNOWN
from gpu_tool.native.android import adb
from gpu_tool.native.renderdoc import renderdoc_api
from gpu_tool.native.renderdoc.counters import EVENT_DURATION, FRAME_DURATION, CounterCatalog, list_counters
from gpu_tool.native.renderdoc.gpus import replaying_on
from gpu_tool.native.renderdoc.native_values import native_value
from gpu_tool.native_calls import offload
from gpu_tool.runtime_paths import binaries_root, host_layout

_SAMPLE = ("metric.list", "metric.sample")
_OPERATIONS = {
    "event_timing": ("metric.get_event_durations", "metric.sample"),
    "frame_timing": ("metric.get_frame_timing",),
    "pipeline_statistics": _SAMPLE,
    "shader_debug": ("shader_debug.start",),
    "pixel_history": ("texture.get_pixel_history",),
    "native_isa": ("shader.get_disassembly",),
}
# Disassembly the driver in use produces. RenderDoc's other targets show the API's own format, or AMD code
# compiled offline for a GPU the replay does not run on.
_DRIVER_DISASSEMBLY = frozenset({"AMD_shader_info", "KHR_pipeline_executable_properties", "Live driver disassembly"})


async def replay_device(session_id: str) -> Device:
    """The GPU a session replays on. With several equal candidates the name stays unknown instead of guessed."""
    controller = await replay_access._get_controller(session_id)
    state = live_state._session_manager.get_state(session_id)
    location = "remote" if state.capabilities.remote else "host"
    properties = await renderdoc_api._offload(controller.GetAPIProperties)
    vendor = str(native_value(properties.vendor)).lower()
    if state.gpu is not None:
        return describe_gpu(state.gpu, location)
    candidates = replaying_on(await live_state._session_manager.session_gpus(session_id), vendor,
                              str(native_value(properties.pipelineType)))
    if len(candidates) == 1:
        return describe_gpu(candidates[0], location)
    return Device(device_id="", vendor=vendor, name=UNKNOWN, driver=UNKNOWN, backend=BACKEND, location=location, pci_device_id=UNKNOWN)


def _library(source: str) -> Any:
    return binaries_root() / host_layout().counter_libraries[source]


_VENDOR_COUNTERS = {
    "nvidia": ("nvperf", (
        "Download the Nsight Perf SDK from https://developer.nvidia.com/nsight-perf-sdk; its licence does not let GPU Tool ship it",
        "Copy its nvperf_grfx_host library to {library}",
        "Reopen the capture")),
    "amd": ("gpuperfapi", (
        "Download RenderDoc's plugin archive (https://renderdoc.org/plugins.zip for Windows, plugins.tgz for Linux)",
        "Copy the files in its amd/counters directory for this host to {library}",
        "Reopen the capture")),
}


def _hardware_counters(vendor: str, catalog: CounterCatalog | None) -> Capability:
    """Counters the hardware itself reports, as opposed to timestamps and API statistics."""
    def answer(state: str, source: str, reason: str = "", unlock: Iterable[str] = ()) -> Capability:
        return Capability("hardware_counters", state, BACKEND, source, _SAMPLE, reason, tuple(unlock))

    offered = [] if catalog is None else sorted(
        {counter.provider for counter in catalog.counters} - {"gpu_timestamp", "pipeline_statistics", "occlusion_query"})
    if offered:
        return answer("available", ", ".join(offered))
    if vendor == "software":
        return answer("unsupported", "", "A software rasterizer has no hardware counters")
    if vendor in _VENDOR_COUNTERS:
        source, steps = _VENDOR_COUNTERS[vendor]
        library = _library(source)
        steps = [step.format(library=library) for step in steps]
        if catalog is not None and source in catalog.provider_errors:
            return answer("locked", source, catalog.provider_errors[source], steps)
        if not library.exists():
            return answer("locked", source, f"{library} does not exist", steps)
        if catalog is not None:
            return answer("unsupported", source, "The library loaded but reported no counters for this GPU, driver and API. "
                          "Drivers may also withhold counters from processes without the permission to read them")
    if catalog is None:
        return answer("unverified", "vk_khr_performance_query" if vendor not in _VENDOR_COUNTERS else _VENDOR_COUNTERS[vendor][0],
                      "The driver reports its counters once a capture is open on this GPU")
    return answer("unsupported", "vk_khr_performance_query", "The driver exposes no counters to RenderDoc for this API")


async def replay_capabilities(session_id: str, vendor: str) -> List[Capability]:
    """What the open replay really offers, read from it."""
    controller = await replay_access._get_controller(session_id)
    catalog = await list_counters(controller)
    counters = catalog.by_id()
    properties = await renderdoc_api._offload(controller.GetAPIProperties)
    targets = [str(target) for target in await renderdoc_api._offload(controller.GetDisassemblyTargets, True)]
    native = [target for target in targets if target in _DRIVER_DISASSEMBLY]
    probes: Mapping[str, tuple[bool, str, str]] = {
        "event_timing": (EVENT_DURATION in counters, "gpu_timestamp", "The driver has no GPU timestamps for this API"),
        "frame_timing": (FRAME_DURATION in counters, "gpu_timestamp",
                         "Whole-replay timing needs one queue with GPU timestamps and a runtime that measures it"),
        "pipeline_statistics": (any(counter.provider == "pipeline_statistics" for counter in catalog.counters), "pipeline_statistics",
                                "The device was created without pipeline statistics queries"),
        "shader_debug": (bool(properties.shaderDebugging), "renderdoc", "RenderDoc cannot debug shaders of this API or capture"),
        "pixel_history": (bool(properties.pixelHistory), "renderdoc", "RenderDoc has no pixel history for this API or capture"),
        "native_isa": (bool(native), ", ".join(native), "The driver does not disclose the instructions it compiled for this GPU"),
    }
    found = [Capability(name, "available" if works else "unsupported", BACKEND, source if works else "", _OPERATIONS[name],
                        "" if works else reason) for name, (works, source, reason) in probes.items()]
    state = live_state._session_manager.get_state(session_id)
    if state.capabilities.remote:
        observed = await offload(android_devices.trace_capabilities, adb.Device(state.remote_device_serial))
    else:
        observed = [_host_trace(vendor)]
    return [*found, _hardware_counters(vendor, catalog), *observed]


def _host_trace(vendor: str) -> Capability:
    if vendor == "nvidia":
        return nvidia_traces.trace_capability()
    return Capability("hardware_trace", "unsupported", BACKEND, "", (), "No profiler GPU Tool drives can trace this GPU on this host; "
                      "event durations and counters from replay are still available")


def host_capabilities(device: Device) -> List[Capability]:
    """What can be said about a GPU without a capture open on it: only the library files are checkable."""
    pending = "Open a capture with options.device_id set to this device, then ask for the session"
    return [*(Capability(name, "unverified", BACKEND, "", operations, pending) for name, operations in _OPERATIONS.items()),
            _hardware_counters(device.vendor, None), _host_trace(device.vendor)]


def workload(session_id: str, capture_sha256: str, replacements: Sequence[Mapping[str, Any]]) -> Dict[str, Any]:
    """What was executed while measuring: a replay of this capture, with these shaders replaced."""
    state = live_state._session_manager.get_state(session_id)
    return {"kind": "renderdoc_replay", "remote": state.capabilities.remote, "capture_sha256": capture_sha256,
            "replacement_ids": sorted(str(item["replacement_id"]) for item in replacements)}
