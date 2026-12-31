import asyncio
from enum import Enum
from types import SimpleNamespace as NS

import pytest

from gpu_tool.backends.renderdoc import devices, gpu_identity, live_state, metrics, replay_access
from gpu_tool.backends.renderdoc.operations import device
from gpu_tool.errors import CoreError
from gpu_tool.native.renderdoc.gpus import Gpu, replay_options
from gpu_tool.native.renderdoc.counters import Counter, CounterCatalog

GPUVendor = Enum("GPUVendor", "Unknown AMD nVidia Intel Software")
GraphicsAPI = Enum("GraphicsAPI", "D3D11 D3D12 OpenGL Vulkan")

RTX = Gpu("nvidia", 0x2B85, "", "NVIDIA GeForce RTX 5090", ("D3D11", "D3D12", "Vulkan"))
RTX_70 = Gpu("nvidia", 0x2782, "", "NVIDIA GeForce RTX 4070 Ti", ("D3D11", "D3D12", "Vulkan"))
RADEON = Gpu("amd", 0x7550, "RADV", "AMD Radeon RX 9070 XT", ("Vulkan",))


class Sessions:
    def __init__(self, gpus, chosen=None, remote=False):
        self.gpus, self.state = gpus, NS(gpu=chosen, capabilities=NS(remote=remote))

    async def host_gpus(self):
        return self.gpus

    async def session_gpus(self, session_id):
        return self.gpus

    def get_state(self, session_id):
        return self.state


@pytest.fixture
def replay(monkeypatch):
    """A replay on an NVIDIA GPU under Vulkan; `sessions` says which GPUs the machine has."""
    controller = NS(GetAPIProperties=lambda: NS(vendor=GPUVendor.nVidia, pipelineType=GraphicsAPI.Vulkan, shaderDebugging=True,
                                                  pixelHistory=False),
                    GetDisassemblyTargets=lambda with_pipeline: ["SPIR-V (RenderDoc)", "AMD GCN ISA"])

    async def get_controller(session_id):
        return controller

    monkeypatch.setattr(replay_access, "_get_controller", get_controller)
    return lambda **options: monkeypatch.setattr(live_state, "_session_manager", Sessions(**options))


def counter(counter_id, name="Counter"):
    return Counter(handle=counter_id, counter_id=counter_id, name=name, category="", description="", unit="seconds", value_type=(1, 8), uuid="")


def test_a_device_id_names_one_gpu_and_leads_back_to_it(replay):
    replay(gpus=[RTX, RADEON])
    listed = asyncio.run(device.dispatch("list", {})).data["devices"]
    assert [(item["device_id"], item["name"]) for item in listed] == [
        ("host:nvidia:2b85", RTX.name), ("host:amd:7550:radv", RADEON.name)]
    assert asyncio.run(gpu_identity.host_gpu("host:amd:7550:radv")) == RADEON
    with pytest.raises(CoreError) as missing:
        asyncio.run(gpu_identity.host_gpu("host:intel:e20b"))
    assert (missing.value.code, missing.value.details["available_device_ids"]) == (
        "device_not_found", ["host:amd:7550:radv", "host:nvidia:2b85"])


@pytest.mark.parametrize("options, name", [
    ({"gpus": [RTX, RADEON]}, RTX.name),
    ({"gpus": [RTX, RTX_70]}, "unknown"),
    ({"gpus": [RTX, RTX_70], "chosen": RTX_70}, RTX_70.name),
], ids=["only candidate", "two candidates", "chosen by the caller"])
def test_the_replay_gpu_is_named_only_when_it_is_certain(replay, options, name):
    replay(**options)
    found = asyncio.run(devices.replay_device("sess"))
    assert (found.vendor, found.name) == ("nvidia", name)


def capabilities(monkeypatch, catalog, vendor):
    async def list_counters(controller):
        return catalog

    monkeypatch.setattr(devices, "list_counters", list_counters)
    return {item.name: item for item in asyncio.run(devices.replay_capabilities("sess", vendor))}


def test_capabilities_are_what_the_replay_reports(replay, monkeypatch):
    replay(gpus=[RTX])
    found = capabilities(monkeypatch, CounterCatalog((counter(1), counter(8)), {"nvperf": "Could not find Nsight Perf SDK library"}), "nvidia")
    assert {name: item.state for name, item in found.items()} == {
        "event_timing": "available", "frame_timing": "unsupported", "pipeline_statistics": "available", "shader_debug": "available",
        "pixel_history": "unsupported", "native_isa": "unsupported", "hardware_counters": "locked", "hardware_trace": "locked"}
    assert all(item.reason for item in found.values() if item.state != "available")


def test_a_locked_counter_library_comes_with_the_exact_place_to_put_it(replay, monkeypatch, tmp_path):
    replay(gpus=[RTX])
    monkeypatch.setattr(devices, "binaries_root", lambda: tmp_path)
    locked = capabilities(monkeypatch, CounterCatalog((), {"nvperf": "Could not find Nsight Perf SDK library"}), "nvidia")["hardware_counters"]
    assert any(str(tmp_path) in step and "nvperf_grfx_host" in step for step in locked.unlock)


@pytest.mark.parametrize("vendor, state", [("software", "unsupported"), ("amd", "locked"), ("intel", "unsupported")])
def test_timestamps_are_never_passed_off_as_hardware_counters(replay, monkeypatch, tmp_path, vendor, state):
    replay(gpus=[RTX])
    monkeypatch.setattr(devices, "binaries_root", lambda: tmp_path)
    found = capabilities(monkeypatch, CounterCatalog((counter(1), counter(7), counter(8)), {}), vendor)
    assert found["hardware_counters"].state == state


def test_a_closed_gpu_reports_what_only_a_replay_can_tell(replay):
    replay(gpus=[RTX])
    found = asyncio.run(device.dispatch("get_capabilities", {"device_id": "host:nvidia:2b85"})).data["capabilities"]
    assert {item["state"] for item in found if item["name"] not in {"hardware_counters", "hardware_trace"}} == {"unverified"}


def test_metrics_are_selected_by_native_id_or_unified_name():
    available = {metrics.describe(item).metric_id: item for item in (counter(1), counter(3_000_010))}
    chosen = metrics.select(available, ["gpu_duration", "renderdoc:1", "renderdoc:3000010"])
    assert [item.counter_id for item in chosen] == [1, 3_000_010]
    with pytest.raises(CoreError) as missing:
        metrics.select(available, ["gpu_duration", "l2_hit_rate"])
    assert (missing.value.code, missing.value.details["unknown_metrics"]) == ("metric_not_found", ["l2_hit_rate"])


def test_choosing_a_gpu_forces_the_replay_onto_it():
    rd = NS(ReplayOptions=lambda: NS(forceGPUVendor=None, forceGPUDeviceID=0, forceGPUDriverName=""), GPUVendor=GPUVendor)
    options = replay_options(rd, RADEON)
    assert (options.forceGPUVendor, options.forceGPUDeviceID, options.forceGPUDriverName) == (GPUVendor.AMD, 0x7550, "RADV")
    assert replay_options(rd, None).forceGPUDeviceID == 0
