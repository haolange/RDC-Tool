"""RenderDoc's counters expressed in the shared metric model."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Dict, List, Mapping, Sequence, Tuple

from gpu_tool.backends.renderdoc import devices, gpu_identity, live_state, replay_access
from gpu_tool.core.metrics import UNKNOWN, Conditions, Metric, event_measurement, frame_measurement
from gpu_tool.errors import CoreError
from gpu_tool.io_utils import sha256_file
from gpu_tool.native.renderdoc import counters as native, renderdoc_api
from gpu_tool.native.renderdoc.native_values import native_value

# The graphics APIs define these, so they mean the same on every GPU: counter id -> (unified name, category).
_API_DEFINED = {
    1: ("gpu_duration", "latency"), 16: ("frame_gpu_duration", "latency"),
    2: ("input_vertices", "rasterization"), 3: ("input_primitives", "rasterization"), 4: ("geometry_primitives", "rasterization"),
    5: ("clipper_input_primitives", "rasterization"), 6: ("rasterized_primitives", "rasterization"),
    7: ("samples_passed", "rasterization"),
    8: ("vertex_invocations", "compute"), 9: ("hull_invocations", "compute"), 10: ("domain_invocations", "compute"),
    11: ("geometry_invocations", "compute"), 12: ("pixel_invocations", "compute"), 13: ("compute_invocations", "compute"),
    14: ("amplification_invocations", "compute"), 15: ("mesh_invocations", "compute"),
}
# Counter groups of AMD's GPUPerfAPI that measure one kind of work. The other groups mix several.
_GPUPERFAPI_GROUPS = {
    "timing": "latency", "vertexgeometry": "rasterization", "primitiveassembly": "rasterization", "depthandstencil": "rasterization",
    "colorbuffer": "rasterization", "pretessellation": "compute", "posttessellation": "compute", "pixelshader": "compute",
    "computeshader": "compute", "raytracing": "compute", "textureunit": "memory", "memorycache": "memory", "globalmemory": "memory",
}
_BYTES_PER_TIME = re.compile(r"\bbytes?\b.*(/|\bper\b)\s*(second|ns|cycle)", re.IGNORECASE)
# RenderDoc collects its own queries in a single replay. Vendor libraries replay until all counters are covered
# and do not report how often.
_SINGLE_PASS_SOURCES = frozenset({"gpu_timestamp", "pipeline_statistics", "occlusion_query"})


def _vendor_category(counter: native.Counter) -> str | None:
    """The kind of work a vendor's counter measures, where the vendor's own grouping settles it."""
    if counter.provider == "gpuperfapi":
        group = re.sub(r"[^a-z]", "", counter.category.lower()).removesuffix("group")
        return _GPUPERFAPI_GROUPS.get(group)
    # NvPerf groups by unit, so only a bandwidth is recognisable.
    return "bandwidth" if counter.provider == "nvperf" and _BYTES_PER_TIME.search(counter.category) else None


def describe(counter: native.Counter) -> Metric:
    unified, category = _API_DEFINED.get(counter.counter_id) or (None, _vendor_category(counter))
    return Metric(
        metric_id=f"{gpu_identity.BACKEND}:{counter.counter_id}", name=counter.name, native_id=str(counter.counter_id),
        native_category=counter.category, description=counter.description, unit=counter.unit, source=counter.provider,
        category=category, unified=unified, mapping="equivalent" if unified else "approximate" if category else "native_only")


async def catalog(session_id: str) -> Tuple[Dict[str, native.Counter], Dict[str, str]]:
    """Counters by metric id, and the vendor libraries that could not be used."""
    listed = await native.list_counters(await replay_access._get_controller(session_id))
    return {describe(counter).metric_id: counter for counter in listed.counters}, listed.provider_errors


def select(available: Mapping[str, native.Counter], requested: Sequence[str]) -> List[native.Counter]:
    """Counters by metric id or unified name; both refer to the same metric."""
    by_name = {metric.unified: counter for counter in available.values() if (metric := describe(counter)).unified}
    unknown = [name for name in requested if name not in available and name not in by_name]
    if unknown:
        raise CoreError(code="metric_not_found", message=f"This replay does not offer the metrics {', '.join(unknown)}",
                        category="not_found", details={"unknown_metrics": unknown, "listed_by": "metric.list"})
    chosen = [available.get(name) or by_name[name] for name in requested]
    return list({counter.counter_id: counter for counter in chosen}.values())


async def _capture_sha256(session_id: str) -> str:
    capture = live_state._runtime.captures[replay_access._get_replay_handle(session_id).capture_file_id]
    if not capture.sha256:
        capture.sha256 = await renderdoc_api._offload(sha256_file, Path(capture.file_path))
    return capture.sha256


async def conditions(session_id: str, *, warmup: int) -> Dict[str, Any]:
    controller = await replay_access._get_controller(session_id)
    api = str(native_value((await renderdoc_api._offload(controller.GetAPIProperties)).pipelineType))
    device = await devices.replay_device(session_id)
    workload = devices.workload(session_id, await _capture_sha256(session_id), live_state._runtime.shader_replacements.get(session_id, []))
    return Conditions(backend=gpu_identity.BACKEND, device=device.identity(), api=api, workload=workload, warmup=warmup).payload()


async def measure_events(session_id: str, counters: Sequence[native.Counter], *, event_range: Tuple[int, int] | None, samples: int,
                         warmup: int, limit: int | None = None) -> List[Dict[str, Any]]:
    controller = await replay_access._get_controller(session_id)
    async with replay_access.restored(session_id):
        measured = await native.sample_events(controller, counters, samples=samples, warmup=warmup)
    first, last = event_range or (0, float("inf"))
    return [event_measurement(
        describe(counter), {event_id: values for event_id, values in measured[counter.counter_id].items() if first <= event_id <= last},
        method="per_event_replay", passes=1 if counter.provider in _SINGLE_PASS_SOURCES else UNKNOWN, limit=limit)
        for counter in counters]


async def measure_frame(session_id: str, *, samples: int, warmup: int) -> Dict[str, Any]:
    controller = await replay_access._get_controller(session_id)
    roots = await renderdoc_api._offload(controller.GetRootActions)
    async with replay_access.restored(session_id):
        counter, values = await native.measure_frame(controller, renderdoc_api._get_rd(), samples=samples, warmup=warmup)
    return frame_measurement(describe(counter), values, method="whole_replay_timestamps", passes=1,
                             event_range={"first_event_id": 1, "last_event_id": _last_event(roots)})


def _last_event(actions: Sequence[Any]) -> int:
    return max((max(int(action.eventId), _last_event(action.children)) for action in actions), default=0)
