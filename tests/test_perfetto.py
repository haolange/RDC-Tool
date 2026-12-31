"""Android's tracing service: reading its traces, recording one, and what the shared trace model makes of it.

The traces come from ``fixtures/perfetto/generate.py``, which writes them with perfetto's own protobuf classes.
"""
from __future__ import annotations

import asyncio
import shutil
import sys
import textwrap
from pathlib import Path

import pytest

from gpu_tool import progress
from gpu_tool.backends.android import devices as android_devices
from gpu_tool.backends.android import traces as android_traces
from gpu_tool.backends.operations import android, device, metric, trace
from gpu_tool.computation.trace import CapturePass
from gpu_tool.core import worker_state
from gpu_tool.core.artifact_store import ArtifactStore
from gpu_tool.errors import CoreError
from gpu_tool.native.android.adb import Device
from gpu_tool.native.perfetto import gpu_trace, service

FIXTURES = Path(__file__).parent / "fixtures" / "perfetto"
LABELLED, INDEXED = FIXTURES / "labelled.pftrace", FIXTURES / "indexed.pftrace"
PASSES = (CapturePass(0, "Shadow", 10, 21), CapturePass(1, "GBuffer", 22, 40))
BUSY, READ_BYTES, BANDWIDTH = "perfetto:1", "perfetto:2", "perfetto:3"


@pytest.fixture(autouse=True)
def artifacts(monkeypatch, tmp_path):
    monkeypatch.setattr(worker_state, "artifact_store", ArtifactStore(tmp_path / "artifacts"))


def query(trace_id: str, group_by: str, **arguments):
    return asyncio.run(trace.dispatch("query", {"trace_id": trace_id, "group_by": group_by, **arguments}))


def loaded(path: Path, **names) -> dict:
    return asyncio.run(trace.load({"path": str(path)}, **names)).data


def test_every_packet_lands_on_the_boot_clock():
    recorded = gpu_trace.read(LABELLED)
    frame = [stage for stage in recorded.stages if stage.start_ns < 1_010_000_000]
    assert [(stage.name, stage.start_ns, stage.duration_ns, stage.process_id, stage.nested) for stage in frame] == [
        ("EID:17", 1_000_000_000, 2_000_000, 4242, False), ("GBuffer EID:39", 1_003_000_000, 4_000_000, 4242, False),
        ("GBuffer EID:39", 1_004_000_000, 1_000_000, 4242, True), ("Resolve", 1_008_000_000, 1_000_000, 4242, False),
        ("Game", 1_009_000_000, 1_000_000, 77, False)]
    assert {(sample.timestamp_ns - 1_000_000_000) // 1_000_000 for sample in recorded.samples} == set(range(31))
    assert not recorded.dropped and not recorded.undated


def test_the_older_form_names_queues_and_stages_by_index():
    recorded = gpu_trace.read(INDEXED)
    assert [(stage.queue, stage.stage, stage.start_ns) for stage in recorded.stages] == [
        ("Fragment", "Render", 1_000_000_000), ("Fragment", "Render", 1_020_000_000)]
    assert recorded.undated == 1 and recorded.dropped and recorded.messages == ["driver: counter group already in use"]
    assert [sample.value for sample in recorded.samples] == [-3.0, -3.0]


@pytest.mark.parametrize("content", [b"", b"PK\x03\x04 not a trace", b"\x0a\xff\xff\xff\x7f", b"\x00" * 64])
def test_other_files_are_refused_and_named(tmp_path, content):
    (tmp_path / "x.pftrace").write_bytes(content)
    with pytest.raises(CoreError) as refused:
        loaded(tmp_path / "x.pftrace")
    assert refused.value.code == "unrecognized_format" and refused.value.details["raw_files"] == [str(tmp_path / "x.pftrace")]


def test_work_and_counters_are_attributed_to_the_labelled_events():
    data = loaded(LABELLED, passes=PASSES, event_names={17: "vkCmdDraw(36)", 39: "vkCmdDraw(6)"})
    assert data["groupings"] == ["event", "pass", "span", "interval"] and data["labelled_events"] == 2 and data["gaps"] == []
    shadow, gbuffer = query(data["trace_id"], "event").data["rows"]
    assert shadow["group"] == {"event_id": 17, "name": "vkCmdDraw(36)", "pass_index": 0}
    assert (shadow["occurrences"], shadow["duration_s"], shadow["duration_per_occurrence_s"]) == (3, pytest.approx(6e-3), pytest.approx(2e-3))
    assert shadow["metrics"][BUSY]["value"] == pytest.approx(80) and gbuffer["metrics"][BUSY]["value"] == pytest.approx(40)
    # Read Bytes says that its samples are amounts: 1000 per millisecond, over 3 x 2 ms.
    assert (shadow["metrics"][READ_BYTES]["aggregate"], shadow["metrics"][READ_BYTES]["value"]) == ("sum", pytest.approx(6000))
    # Read Bandwidth samples describe the time after them.
    assert gbuffer["metrics"][BANDWIDTH]["value"] == pytest.approx(5e9) and shadow["metrics"][BANDWIDTH]["value"] == pytest.approx(0)
    assert shadow["metrics"][BUSY]["coverage"] == pytest.approx(1) and not shadow["metrics"][BUSY]["undersampled"]


def test_time_of_a_draw_inside_its_render_pass_is_counted_once():
    trace_id = loaded(LABELLED, passes=PASSES)["trace_id"]
    rows = {row["group"]["name"]: row for row in query(trace_id, "pass", order_by="duration").data["rows"]}
    assert list(rows)[0] == "GBuffer" and rows["GBuffer"]["duration_s"] == pytest.approx(12e-3)
    assert rows["GBuffer"]["group"] == {"index": 1, "name": "GBuffer", "begin_event_id": 22, "end_event_id": 40}


def test_time_can_be_cut_into_intervals_and_windows():
    trace_id = loaded(LABELLED)["trace_id"]
    rows = query(trace_id, "interval", interval_s=0.01).data["rows"]
    assert [(row["duration_s"], row["occupied_s"]) for row in rows] == [(pytest.approx(1e-2), pytest.approx(8e-3))] * 3
    clipped = query(trace_id, "event", time_range={"start_s": 0.001, "end_s": 0.004}, metric_ids=["memory_read_bandwidth"]).data
    assert [(row["group"]["event_id"], row["duration_s"]) for row in clipped["rows"]] == [
        (17, pytest.approx(1e-3)), (39, pytest.approx(1e-3))]
    assert [(item["unified"], item["category"]) for item in clipped["metrics"]] == [("memory_read_bandwidth", "bandwidth")]
    assert query(trace_id, "interval").data["pagination"]["total"] == 100
    with pytest.raises(CoreError):
        query(trace_id, "interval", interval_s=1e-6)


def test_without_labels_no_event_is_guessed():
    data = loaded(INDEXED, passes=PASSES)
    assert data["groupings"] == ["pass", "span", "interval"]
    assert {gap["code"] for gap in data["gaps"]} == {"driver_message", "undated_events", "data_lost", "no_event_labels"}
    refused = query(data["trace_id"], "event")
    assert (refused.code, refused.details["groupings"]) == ("trace_grouping_unavailable", data["groupings"])
    assert query(data["trace_id"], "pass").data["rows"][0]["group"] == {"native_pass": "render pass 0x51", "name": "render pass 0x51"}


# A device with the perfetto command, its files in a local directory.
_DEVICE = """
    import pathlib, shutil, sys, time
    fixtures, files, *command = sys.argv[1:]
    if command[:2] == ["perfetto", "--query-raw"]:
        sys.stdout.buffer.write((pathlib.Path(fixtures) / "service_state.pb").read_bytes())
    elif command[0] == "perfetto":
        config = sys.stdin.read()
        if "drawcall_stages" in config:
            sys.exit("config has an unknown field")
        time.sleep(0.6)
        shutil.copy(pathlib.Path(fixtures) / "labelled.pftrace", pathlib.Path(files) / pathlib.Path(command[-1]).name)
    elif command[0] == "rm":
        (pathlib.Path(files) / pathlib.Path(command[-1]).name).unlink(missing_ok=True)
    elif command[0] == "getprop":
        print({"ro.soc.model": "SM8550", "persist.traced.enable": "1"}.get(command[1], ""))
    elif command[0] == "dumpsys":
        print("  GLES: Qualcomm, Adreno (TM) 740, OpenGL ES 3.2 V@0744.0")
"""


class LocalDevice(Device):
    def __init__(self, files: Path) -> None:
        self.serial, self.files = "R5CT", files
        files.mkdir()

    def shell_command(self, *arguments: str) -> list[str]:
        return [sys.executable, "-c", textwrap.dedent(_DEVICE), str(FIXTURES), str(self.files), *arguments]

    def pull(self, remote: str, local: Path, *, timeout: float = 300.0) -> None:
        shutil.copy(self.files / Path(remote).name, local)


@pytest.fixture
def phone(monkeypatch, tmp_path) -> LocalDevice:
    token = progress._CURRENT_REQUEST.set(progress.RequestScope(request_id="r", trace_id="t"))
    found = LocalDevice(tmp_path / "device")
    monkeypatch.setattr(android_devices, "open_device", lambda device_id: found)
    yield found
    progress._CURRENT_REQUEST.reset(token)


def test_the_drivers_data_sources_are_found_under_their_own_names(phone):
    sources = service.gpu_data_sources(phone)
    assert list(sources.counters) == ["gpu.counters.adreno"] and list(sources.render_stages) == ["gpu.renderstages.adreno"]
    listed = asyncio.run(android.dispatch("list_gpu_data_sources", {"device_id": "android:R5CT"})).data
    assert [item["name"] for item in listed["counters"][0]["metrics"]] == ["Shader Busy", "Read Bytes", "Read Bandwidth", "Temperature"]


def test_a_devices_metrics_are_listed_without_a_replay(phone):
    rows = asyncio.run(metric.dispatch("list", {"device_id": "android:R5CT"})).data["metrics"]
    assert [(row["metric_id"], row["category"], row["unit"], row["mapping"]) for row in rows] == [
        (BUSY, "compute", "percentage", "approximate"), (READ_BYTES, "memory", "bytes", "approximate"),
        (BANDWIDTH, "bandwidth", "bytes/seconds", "equivalent"), ("perfetto:4", None, "celsius", "native_only")]
    described = asyncio.run(metric.dispatch("describe", {"device_id": "android:R5CT", "metric_id": BUSY})).data["metric"]
    assert described["description"] == "Shader Busy of the test GPU"


def test_a_device_reports_its_gpu_and_what_can_be_recorded(phone):
    data = asyncio.run(device.dispatch("get_capabilities", {"device_id": "android:R5CT"})).data
    assert (data["device"]["vendor"], data["device"]["name"], data["device"]["architecture"]) == ("qualcomm", "Adreno (TM) 740", "SM8550")
    states = {item["name"]: item["state"] for item in data["capabilities"]}
    assert (states["hardware_counters"], states["hardware_trace"], states["event_timing"]) == ("available", "available", "unverified")


def test_recording_runs_beside_the_work_and_leaves_nothing_on_the_device(phone, tmp_path):
    rounds = 0

    async def work():
        nonlocal rounds
        rounds += 1
        await asyncio.sleep(0.02)

    recorded = asyncio.run(android_traces.collect(
        phone, tmp_path, metric_ids=[BUSY], duration_s=0.5, period_us=500, per_draw=False, work=work, conditions={}, process_ids={4242}))
    assert rounds > 3 and list(phone.files.iterdir()) == []
    assert {span.name for span in recorded.trace.spans} == {"Render", "Draw"} and len(recorded.trace.spans) == 12
    config = (tmp_path / "config.pbtx").read_text()
    assert "counter_period_ns: 500000 counter_ids: 1 }" in config and '"gpu.renderstages.adreno"' in config


def test_a_refused_config_reports_the_devices_own_words(phone, tmp_path):
    with pytest.raises(CoreError) as refused:
        asyncio.run(android_traces.collect(phone, tmp_path, metric_ids=None, duration_s=0.5, period_us=500, per_draw=True,
                                           work=lambda: asyncio.sleep(0.01), conditions={}))
    assert refused.value.code == "perfetto_failed" and "unknown field" in refused.value.details["stderr_tail"]


def test_a_device_can_be_recorded_as_it_is(phone):
    data = asyncio.run(trace.dispatch("collect", {"device_id": "android:R5CT", "duration_s": 0.5})).data
    assert data["conditions"]["workload"] == {"kind": "device_activity"} and data["conditions"]["device"]["name"] == "Adreno (TM) 740"
    assert query(data["trace_id"], "event").data["rows"][0]["group"]["event_id"] == 17


def test_a_driver_without_gpu_data_sources_is_an_unsupported_device(phone, monkeypatch, tmp_path):
    monkeypatch.setattr(service, "gpu_data_sources", lambda device: service.GpuDataSources(others=["vulkan.memory_tracker"]))
    with pytest.raises(CoreError) as unavailable:
        asyncio.run(trace.dispatch("collect", {"device_id": "android:R5CT"}))
    assert (unavailable.value.code, unavailable.value.category) == ("gpu_tracing_unavailable", "capability")
