"""device.* operations: the GPUs RenderDoc replays on, beside those other backends see."""

from __future__ import annotations

from typing import Any, Dict

from gpu_tool.backends.operations import device as shared
from gpu_tool.backends.renderdoc import devices, gpu_identity, replay_access
from gpu_tool.core import envelope
from gpu_tool.native_calls import offload


@replay_access._guard_rejection
async def dispatch(action: str, args: Dict[str, Any]) -> envelope.Outcome:
    if action == "list":
        external, unusable = await offload(shared.external_devices)
        return shared.listed([*await gpu_identity.host_devices(), *external], unusable)
    if action == "get_capabilities":
        if "session_id" in args:
            device = await devices.replay_device(args["session_id"])
            return shared.described(device, await devices.replay_capabilities(args["session_id"], device.vendor))
        for device in await gpu_identity.host_devices():
            if device.device_id == args["device_id"]:
                return shared.described(device, await offload(devices.host_capabilities, device))
    return await shared.dispatch(action, args)
