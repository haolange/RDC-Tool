"""android.* operations: the Perfetto tracing service on a device, in its own terms."""

from __future__ import annotations

from typing import Any, Dict

from gpu_tool.backends.android import devices, metrics
from gpu_tool.core import envelope
from gpu_tool.core.output_directory import OutputDirectory
from gpu_tool.errors import ValidationError
from gpu_tool.native.android.adb import Device
from gpu_tool.native.perfetto import service
from gpu_tool.native_calls import offload

_DEFAULT_TIMEOUT_S = 120.0


async def dispatch(action: str, args: Dict[str, Any]) -> envelope.Outcome:
    if action == "list_gpu_data_sources":
        sources = await offload(service.gpu_data_sources, android_device(args["device_id"]))
        return envelope.success(
            device_id=args["device_id"], render_stages=list(sources.render_stages), others=list(sources.others),
            counters=[{"data_source": name, "metrics": [metrics.describe(spec).label() for spec in specs.values()]}
                      for name, specs in sources.counters.items()])
    if action == "collect_perfetto":
        output = OutputDirectory.open(args.get("output_dir"), "android/perfetto")
        trace = await offload(service.record, android_device(args["device_id"]), args["config"], output_dir=output.path,
                              timeout_s=float(args.get("timeout_s", _DEFAULT_TIMEOUT_S)))
        return envelope.success(device_id=args["device_id"], trace_path=str(trace), **output.written())
    return envelope.failure(f"Unsupported android action: {action}", code="runtime_error")


def android_device(device_id: str) -> Device:
    if not devices.is_android(device_id):
        raise ValidationError(f"{device_id} is not an Android device; device.list shows the connected ones", {"device_id": device_id})
    return devices.open_device(device_id)
