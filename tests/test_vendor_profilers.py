"""Nsight, Streamline and Metal tools: the command lines they are given, and what is taken from their output."""
from __future__ import annotations

import asyncio
import json
import os
import shutil
import stat
from pathlib import Path

import pytest

from gpu_tool import progress
from gpu_tool.backends.nvidia import traces as nvidia_traces
from gpu_tool.backends.operations import apple, arm, nvidia, trace
from gpu_tool.computation.trace import CapturePass
from gpu_tool.core import exported_tables, worker_state
from gpu_tool.core.artifact_store import ArtifactStore
from gpu_tool.core.operations import artifact
from gpu_tool.errors import CoreError
from gpu_tool.host.program import ProgramResult
from gpu_tool.native import metal, programs, streamline
from gpu_tool.native.nsight import gpu_trace

EVENTS = ("Name\tGPU Duration (us)\tShader Busy (%)\tQueue\n"
          "Frame\t900\t60\tDirect\nShadow EID:17\t12.5\t80\tDirect\nEID:39 GBuffer\t1,250\t41.5\tDirect\n")


@pytest.fixture(autouse=True)
def scope(monkeypatch, tmp_path):
    token = progress._CURRENT_REQUEST.set(progress.RequestScope(request_id="r", trace_id="t"))
    monkeypatch.setattr(worker_state, "artifact_store", ArtifactStore(tmp_path / "artifacts"))
    yield
    progress._CURRENT_REQUEST.reset(token)


@pytest.fixture
def program(monkeypatch, tmp_path):
    """Stands in for a vendor program: records its command line and writes what the test gives it."""
    calls = []

    def install(module, *, writes=None, says=""):
        def run_checked(command, *, name, output_dir, timeout_s, cwd=None, env=None):
            calls.append((command, env))
            for file, text in (writes or {}).items():
                (output_dir / file).write_text(text)
            stdout, stderr = output_dir / f"{name}.stdout.txt", output_dir / f"{name}.stderr.txt"
            stdout.write_text(says)
            stderr.write_text("")
            return ProgramResult(command, 0, 1.0, stdout, stderr)

        monkeypatch.setattr(module, "run_checked", run_checked)
        monkeypatch.setattr(programs, "locate", lambda name: programs.Located(tmp_path / "vendor" / name, "path"))
        return calls

    return install


def _left_by_an_earlier_run(directory: Path, name: str, text: str) -> None:
    directory.mkdir()
    (directory / name).write_text(text)


def test_nsight_traces_an_application_and_its_tables_are_listed(program, pin_host, tmp_path):
    pin_host("windows-x64")
    calls = program(gpu_trace, writes={"D3DPERF_EVENTS.xls": EVENTS})
    _left_by_an_earlier_run(tmp_path / "out", "OLD.xls", EVENTS)
    data = asyncio.run(nvidia.dispatch("collect_gpu_trace", {
        "application": {"executable": "C:/game.exe", "arguments": ["-level", "a b"], "working_dir": str(tmp_path), "environment": {"A": "1"}},
        "frames": 2, "gpu_clocks": "boost", "metric_set_name": "Top-Level Triage", "output_dir": str(tmp_path / "out")})).data
    command = calls[0][0]
    for expected in ("--activity=GPU Trace Profiler", "--platform=Windows", "--exe=C:/game.exe", "--limit-to-frames=2", "--set-gpu-clocks=boost",
                     "--metric-set-name=Top-Level Triage", "--env=A=1;", "--auto-export", f"--output-dir={tmp_path / 'out'}"):
        assert expected in command
    assert next(item for item in command if item.startswith("--args=")) in {"--args=-level 'a b'", '--args=-level "a b"'}
    assert not any(item.startswith("--multi-pass") for item in command)
    assert [(table["table"], table["columns"], table["row_count"]) for table in data["tables"]] == [
        ("D3DPERF_EVENTS.xls", ["Name", "GPU Duration (us)", "Shader Busy (%)", "Queue"], 3)]


def test_labelled_rows_of_an_nsight_export_become_events(tmp_path):
    (tmp_path / "D3DPERF_EVENTS.xls").write_text(EVENTS)
    data = asyncio.run(trace.load({"path": str(tmp_path)}, passes=(CapturePass(0, "Shadow", 10, 21),))).data
    assert (data["source"], data["groupings"], data["gaps"]) == ("nsight", ["event", "pass", "span"], [])
    rows = asyncio.run(trace.dispatch("query", {"trace_id": data["trace_id"], "group_by": "event"})).data["rows"]
    busy = "nsight:D3DPERF_EVENTS.xls:Shader Busy (%)"
    assert [(row["group"]["event_id"], row["duration_s"], row["metrics"][busy]["value"]) for row in rows] == [
        (17, pytest.approx(12.5e-6), pytest.approx(80)), (39, pytest.approx(1250e-6), pytest.approx(41.5))]
    assert data["metrics"][0]["mapping"] == "native_only" and rows[0]["start_s"] is None
    with pytest.raises(CoreError):
        asyncio.run(trace.dispatch("query", {"trace_id": data["trace_id"], "group_by": "event", "time_range": {"start_s": 0, "end_s": 1}}))


@pytest.mark.parametrize("tables", [{}, {"FRAME.xls": "GPU Time (ms)\t16.6\nDraws\t120\n"}], ids=["nothing exported", "no labels"])
def test_an_export_that_names_no_event_is_not_interpreted(tmp_path, tables):
    for name, text in tables.items():
        (tmp_path / name).write_text(text)
    with pytest.raises(CoreError) as refused:
        nvidia_traces.load(tmp_path, conditions={})
    assert refused.value.code == "unrecognized_format"
    assert refused.value.details["raw_files"] == [str(tmp_path / name) for name in tables]


def test_a_duration_is_taken_only_from_a_column_that_says_so(tmp_path):
    (tmp_path / "events.csv").write_text("Label,Time Since Start (us),Duration\nEID:5,100,7\n")
    recorded = nvidia_traces.load(tmp_path, conditions={})
    assert recorded.trace.spans[0].duration_s is None and [gap["code"] for gap in recorded.gaps] == ["no_durations"]
    assert set(recorded.trace.spans[0].metrics.values()) == {100.0, 7.0}


@pytest.mark.parametrize("encoding", ["utf-8", "utf-8-sig", "utf-16"])
def test_exported_tables_are_returned_as_they_are_written(tmp_path, encoding):
    path = tmp_path / "t.csv"
    path.write_bytes('Name,"Bytes, total"\ndraw,"1,024"\n'.encode(encoding))
    data = asyncio.run(artifact.dispatch("read_table", {"path": str(path)})).data
    assert (data["columns"], data["rows"], data["row_count"]) == (["Name", "Bytes, total"], [["draw", "1,024"]], 1)
    (tmp_path / "t.xls").write_bytes(b"\xd0\xcf\x11\xe0" + bytes(64))
    assert exported_tables.read(tmp_path / "t.xls") is None


def test_streamline_reports_a_headless_capture(program, tmp_path):
    (tmp_path / "game.apc").mkdir()
    (tmp_path / "game.apc" / "session.xml").write_text("<session/>")
    zipped = shutil.make_archive(str(tmp_path / "com.game.apc"), "zip", tmp_path, "game.apc")
    calls = program(streamline, writes={"timeline.csv": "Index,Mali GPU cycles\n0,5\n"})
    _left_by_an_earlier_run(tmp_path / "out", "callpath.csv", "Index\n0\n")
    data = asyncio.run(arm.dispatch("report_streamline", {"capture_path": zipped, "output_dir": str(tmp_path / "out")})).data
    command = calls[0][0]
    assert command[1:-1] == ["-report", "-timeline", "-format", "csv", "-output", str(tmp_path / "out")]
    assert (Path(command[-1]) / "session.xml").is_file()
    assert [table["columns"] for table in data["tables"]] == [["Index", "Mali GPU cycles"]]


def test_streamline_profiles_an_android_package(program, monkeypatch, tmp_path):
    tools = tmp_path / "vendor" / "bin" / "android"
    tools.mkdir(parents=True)
    (tools / "streamline_me.py").write_text("")
    (tmp_path / "configuration.xml").write_text("<configurations/>")
    calls = program(streamline)

    class Phone:
        serial = "R5CT"

        def properties(self, *names):
            return dict.fromkeys(names, "arm64-v8a")

    monkeypatch.setattr(arm, "android_device", lambda device_id: Phone())
    data = asyncio.run(arm.dispatch("collect_streamline", {
        "device_id": "android:R5CT", "package": "com.game", "configuration_path": str(tmp_path / "configuration.xml"),
        "activity": ".Main", "output_dir": str(tmp_path / "out")})).data
    command, environment = calls[0]
    assert command[1:] == [str(tools / "streamline_me.py"), "--package", "com.game", "--daemon", str(tools / "arm64" / "gatord"), "--config",
                           str(tmp_path / "configuration.xml"), "--headless", data["capture_path"], "--package-activity", ".Main"]
    assert environment["ANDROID_SERIAL"] == "R5CT" and environment["PATH"].split(os.pathsep)[0] == str(tmp_path / "vendor")


def test_streamline_without_its_android_script_says_so(program, tmp_path):
    program(streamline)
    with pytest.raises(CoreError) as missing:
        streamline.headless_command("com.game", tmp_path, tmp_path, activity=None, activity_arguments=None, abi="arm64-v8a")
    assert missing.value.code == "native_tool_unavailable"


def test_metal_tools_answer_in_their_own_words(program, tmp_path):
    calls = program(metal, says="0: commandBuffer\n")
    (tmp_path / "a.gputrace").mkdir()
    data = asyncio.run(apple.dispatch("inspect_gputrace", {"trace_path": str(tmp_path / "a.gputrace"), "commands": ["go commands", "list"]})).data
    assert calls[0][0][1:] == ["--oneshot", "-t", str(tmp_path / "a.gputrace"), "-c", "go commands", "-c", "list"]
    assert (data["output"], data["output_truncated"]) == ("0: commandBuffer\n", False)


def test_metal_performance_records_come_with_apples_overview(program, tmp_path):
    calls = program(metal, writes={"day.atrc": ""}, says=json.dumps({"fps": 60}))
    _left_by_an_earlier_run(tmp_path / "out", "yesterday.atrc", "")
    data = asyncio.run(apple.dispatch("collect_performance", {"last": "5m", "output_dir": str(tmp_path / "out")})).data
    assert [command[1:] for command, _ in calls] == [
        ["collect", str(tmp_path / "out"), "--last", "5m"], ["overview", str(tmp_path / "out" / "day.atrc"), "--json"]]
    assert data["records"] == [{"record_path": str(tmp_path / "out" / "day.atrc"), "overview": {"fps": 60}}]


@pytest.mark.skipif(os.name == "nt", reason="the stand-in is a shell script")
def test_this_macs_gpu_is_a_device(monkeypatch, pin_host, tmp_path):
    from gpu_tool.backends.apple import devices

    pin_host("darwin-arm64")
    script = tmp_path / "system_profiler"
    script.write_text("""#!/bin/sh
echo '{"SPDisplaysDataType": [{"_name": "Apple M3 Max", "sppci_model": "Apple M3 Max", "sppci_cores": "40"}]}'
""")
    script.chmod(script.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setenv("PATH", os.pathsep.join([str(tmp_path), os.environ["PATH"]]))
    found, unusable = devices.list_devices()
    assert [(item.device_id, item.name, item.apis, item.architecture) for item in found] == [
        ("host:apple:0", "Apple M3 Max", ("Metal",), "40 cores")] and unusable == []
    assert {item.name: item.state for item in devices.capabilities()}["hardware_trace"] == "locked"
