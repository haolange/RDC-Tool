"""The GPUs a RenderDoc library can replay on, as the library reports them."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Sequence, Tuple

from gpu_tool.native.renderdoc.native_values import native_value


@dataclass(frozen=True)
class Gpu:
    vendor: str
    pci_device_id: int
    driver: str
    name: str
    apis: Tuple[str, ...]


def read_gpus(rd: Any, access: Any) -> list[Gpu]:
    """`access` is a capture file for this host, or a remote server connection for the machine it reaches."""
    return [Gpu(vendor=str(native_value(gpu.vendor)).lower(), pci_device_id=int(gpu.deviceID), driver=str(gpu.driver),
                name=str(gpu.name), apis=tuple(str(native_value(rd.GraphicsAPI(int(api)))) for api in gpu.apis))
            for gpu in access.GetAvailableGPUs()]


def replaying_on(gpus: Sequence[Gpu], vendor: str, api: str) -> list[Gpu]:
    """Every GPU the replay may be running on; the library names the vendor and API of the one in use, not the GPU."""
    return [gpu for gpu in gpus if gpu.vendor == vendor and (not gpu.apis or api in gpu.apis)]


def replay_options(rd: Any, gpu: Gpu | None) -> Any:
    options = rd.ReplayOptions()
    if gpu is not None:
        options.forceGPUVendor = next(member for member in rd.GPUVendor if member.name.lower() == gpu.vendor)
        options.forceGPUDeviceID = gpu.pci_device_id
        options.forceGPUDriverName = gpu.driver
    return options
