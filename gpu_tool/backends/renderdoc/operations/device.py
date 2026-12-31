"""device.* operations."""

from __future__ import annotations

from typing import Any, Dict

from gpu_tool.backends.renderdoc import devices, gpu_identity, replay_access
from gpu_tool.core import envelope


@replay_access._guard_rejection
async def dispatch(action: str, args: Dict[str, Any]) -> envelope.Outcome:
    if action == "list":
        return envelope.success(devices=[device.payload() for device in await gpu_identity.host_devices()], unusable_backends=[])
    if action == "get_capabilities":
        if "session_id" in args:
            device = await devices.replay_device(args["session_id"])
            found = await devices.replay_capabilities(args["session_id"], device.vendor)
        else:
            device = next((item for item in await gpu_identity.host_devices() if item.device_id == args["device_id"]), None)
            if device is None:
                return envelope.failure(f"Unknown device: {args['device_id']}", code="device_not_found", category="not_found",
                                        details={"device_id": args["device_id"], "listed_by": "device.list"})
            found = devices.host_capabilities(device)
        return envelope.success(device=device.payload(), capabilities=[capability.payload() for capability in found])
    return envelope.failure(f"Unsupported device action: {action}", code="runtime_error")
