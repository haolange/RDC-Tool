"""Stable ids for the GPUs RenderDoc can replay on."""

from __future__ import annotations

from typing import List

from gpu_tool.backends.renderdoc import live_state
from gpu_tool.core.devices import Device
from gpu_tool.errors import CoreError
from gpu_tool.native.renderdoc.gpus import Gpu

BACKEND = "renderdoc"


def describe_gpu(gpu: Gpu, location: str) -> Device:
    parts = [location, gpu.vendor, f"{gpu.pci_device_id:04x}", *([gpu.driver.lower().replace(" ", "-")] if gpu.driver else [])]
    return Device(device_id=":".join(parts), vendor=gpu.vendor, name=gpu.name, driver=gpu.driver, backend=BACKEND, location=location,
                  apis=gpu.apis, pci_device_id=f"{gpu.pci_device_id:04x}")


async def host_devices() -> List[Device]:
    return [describe_gpu(gpu, "host") for gpu in await live_state._session_manager.host_gpus()]


async def host_gpu(device_id: str) -> Gpu:
    """The GPU behind a device_id of this host, to replay on it."""
    gpus = {describe_gpu(gpu, "host").device_id: gpu for gpu in await live_state._session_manager.host_gpus()}
    if device_id not in gpus:
        raise CoreError(code="device_not_found", message=f"This host has no GPU {device_id}", category="not_found",
                        details={"device_id": device_id, "available_device_ids": sorted(gpus)})
    return gpus[device_id]
