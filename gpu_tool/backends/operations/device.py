"""device.* operations for GPUs that need no RenderDoc: Android devices over adb, and this Mac."""

from __future__ import annotations

from typing import Any, Dict, List, Tuple

from gpu_tool.backends import workers
from gpu_tool.backends.android import devices as android
from gpu_tool.backends.apple import devices as apple
from gpu_tool.core import envelope
from gpu_tool.core.devices import Capability, Device
from gpu_tool.errors import CoreError
from gpu_tool.native_calls import offload


async def dispatch(action: str, args: Dict[str, Any]) -> envelope.Outcome:
    if action == "list":
        devices, unusable = await offload(external_devices)
        return listed(devices, [*unusable, {"backend": "renderdoc", "reason": workers.renderdoc_missing()}])
    if action == "get_capabilities":
        if "session_id" in args:
            raise workers.session_needs_renderdoc(args["session_id"])
        device, found = await offload(external_capabilities, args["device_id"])
        return described(device, found)
    return envelope.failure(f"Unsupported device action: {action}", code="runtime_error")


def listed(devices: List[Device], unusable: List[Dict[str, Any]]) -> envelope.Outcome:
    return envelope.success(devices=[device.payload() for device in devices], unusable_backends=unusable)


def described(device: Device, capabilities: List[Capability]) -> envelope.Outcome:
    return envelope.success(device=device.payload(), capabilities=[capability.payload() for capability in capabilities])


def external_devices() -> Tuple[List[Device], List[Dict[str, Any]]]:
    android_devices, android_unusable = android.list_devices()
    apple_devices, apple_unusable = apple.list_devices()
    return [*android_devices, *apple_devices], [*android_unusable, *apple_unusable]


def external_capabilities(device_id: str) -> Tuple[Device, List[Capability]]:
    if android.is_android(device_id):
        device = android.open_device(device_id)
        return android.describe(device), android.capabilities(device)
    if apple.is_apple(device_id):
        for device in apple.list_devices()[0]:
            if device.device_id == device_id:
                return device, apple.capabilities()
    raise CoreError(code="device_not_found", category="not_found", message=f"Unknown device: {device_id}",
                    details={"device_id": device_id, "listed_by": "device.list"})
