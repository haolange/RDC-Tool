"""What GPUs are reachable and what each one lets us observe."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any, Dict, Tuple

from gpu_tool.core.metrics import UNKNOWN

# Kinds of observation a GPU may allow. Backends answer for the ones they implement.
CAPABILITIES = ("event_timing", "frame_timing", "pipeline_statistics", "hardware_counters", "hardware_trace",
                "shader_debug", "pixel_history", "native_isa")
# available: works now. locked: works after the listed steps. unverified: only a run on the device can tell.
# unsupported: this device, driver or API does not have it.
STATES = ("available", "locked", "unverified", "unsupported")


@dataclass(frozen=True)
class Device:
    device_id: str
    vendor: str
    name: str
    driver: str
    backend: str
    location: str
    apis: Tuple[str, ...] = ()
    pci_device_id: str = ""
    architecture: str = UNKNOWN

    def payload(self) -> Dict[str, Any]:
        return asdict(self)

    def identity(self) -> Dict[str, Any]:
        """The part that decides whether two measurements come from the same GPU and driver."""
        return {key: getattr(self, key) for key in ("vendor", "name", "driver", "pci_device_id", "architecture")}


@dataclass(frozen=True)
class Capability:
    name: str
    state: str
    backend: str
    source: str
    operations: Tuple[str, ...]
    reason: str = ""
    unlock: Tuple[str, ...] = ()

    def payload(self) -> Dict[str, Any]:
        return asdict(self)
