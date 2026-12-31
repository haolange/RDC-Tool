"""Finding and running programs that are not part of GPU Tool."""
from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import textwrap
import threading
import time
from pathlib import Path

import pytest

from gpu_tool import progress
from gpu_tool.backends.operations import native
from gpu_tool.core import worker_state
from gpu_tool.core.artifact_store import ArtifactStore
from gpu_tool.errors import CoreError
from gpu_tool.host import program
from gpu_tool.native import programs
from gpu_tool.platform import host, process


def python(script: str, *arguments: str) -> list[str]:
    return [sys.executable, "-c", textwrap.dedent(script), *arguments]


def ended(pid: int, timeout: float = 5.0) -> bool:
    try:
        return process.wait_exit(process.identify(pid), timeout)
    except ProcessLookupError:
        return True


def test_output_goes_to_files_and_the_exit_status_is_kept(tmp_path):
    result = program.run(python("import sys; print('out'); print('err', file=sys.stderr); sys.exit(3)"), name="tool",
                         output_dir=tmp_path, timeout_s=30)
    assert result.exit_code == 3
    assert result.stdout_path.read_text().strip() == "out" and result.stderr_path.read_text().strip() == "err"


def test_a_failure_carries_what_the_program_said(tmp_path):
    with pytest.raises(CoreError) as failed:
        program.run_checked(python("import sys; print('no such metric', file=sys.stderr); sys.exit(2)"), name="tool",
                            output_dir=tmp_path, timeout_s=30)
    assert failed.value.code == "external_tool_failed"
    assert failed.value.details["exit_code"] == 2 and "no such metric" in failed.value.details["stderr_tail"]


def test_a_program_that_cannot_start_is_an_error(tmp_path):
    with pytest.raises(CoreError) as failed:
        program.run([str(tmp_path / "missing")], name="tool", output_dir=tmp_path, timeout_s=30)
    assert failed.value.code == "external_tool_not_started"


# A program that starts a child of its own, as profilers do with the application they launch.
_PARENT = """
    import subprocess, sys, time
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    print(child.pid, flush=True)
    time.sleep(60)
"""


def _child_pid(output: Path) -> int:
    deadline = time.monotonic() + 10
    while time.monotonic() < deadline:
        text = output.read_text().strip() if output.exists() else ""
        if text:
            return int(text)
        time.sleep(0.05)
    pytest.fail("the program never started its child")


def test_the_time_limit_ends_the_whole_process_tree(tmp_path):
    with pytest.raises(CoreError) as failed:
        program.run(python(_PARENT), name="tool", output_dir=tmp_path, timeout_s=1.5)
    assert failed.value.code == "external_tool_timeout"
    assert ended(_child_pid(tmp_path / "tool.stdout.txt"))


def test_cancelling_the_request_ends_the_whole_process_tree(tmp_path):
    scope = progress.RequestScope(request_id="r", trace_id="t")
    failures = []

    def run():
        progress._CURRENT_REQUEST.set(scope)  # A new thread has a context of its own.
        try:
            program.run(python(_PARENT), name="tool", output_dir=tmp_path, timeout_s=60)
        except CoreError as exc:
            failures.append(exc.code)

    thread = threading.Thread(target=run)
    thread.start()
    child = _child_pid(tmp_path / "tool.stdout.txt")
    scope.cancelled.set()
    thread.join(10)
    assert failures == ["external_tool_cancelled"]
    assert ended(child)


@pytest.fixture
def executable(tmp_path):
    """A stand-in vendor program: writes a report next to itself and echoes its arguments."""
    script = tmp_path / "tool.py"
    script.write_text("import json, pathlib, sys\npathlib.Path('report.txt').write_text('data')\nprint(json.dumps(sys.argv[1:]))\n")
    if host.IS_WINDOWS:
        launcher = tmp_path / "ngfx.cmd"
        launcher.write_text(f'@"{sys.executable}" "{script}" %*\n')
    else:
        launcher = tmp_path / "ngfx"
        launcher.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{script}" "$@"\n')
        launcher.chmod(0o755)
    return launcher


@pytest.fixture
def no_programs(monkeypatch, tmp_path, pin_host):
    """A host with nothing installed, whatever the machine running the tests has."""
    pin_host("linux-x64")
    empty = tmp_path / "empty"
    empty.mkdir()
    monkeypatch.setenv("PATH", str(empty))
    monkeypatch.setenv("HOME", str(empty))
    for known in programs.PROGRAMS.values():
        monkeypatch.delenv(known.override, raising=False)
    return empty


def test_an_override_wins_and_a_wrong_one_is_not_replaced_by_a_search(no_programs, executable, monkeypatch):
    monkeypatch.setenv("GPU_TOOL_NGFX_PATH", str(executable))
    assert programs.locate("ngfx") == programs.Located(executable, "explicit")
    monkeypatch.setenv("GPU_TOOL_NGFX_PATH", str(executable) + ".missing")
    monkeypatch.setenv("PATH", str(executable.parent))
    with pytest.raises(programs.ProgramUnavailable, match="GPU_TOOL_NGFX_PATH"):
        programs.locate("ngfx")


def test_the_newest_usual_installation_is_found(no_programs):
    for version in ("2025.5", "2026.4"):
        directory = no_programs / f"nvidia/NVIDIA-Nsight-Graphics-{version}/host/linux-desktop-nomad-x64"
        directory.mkdir(parents=True)
        (directory / "ngfx").write_text("")
    found = programs.locate("ngfx")
    assert found.source == "installed" and "2026.4" in str(found.path)


def test_every_program_says_why_it_is_missing(no_programs):
    entries = {entry["tool"]: entry for entry in programs.describe_all()}
    assert not entries["ngfx"]["available"] and "GPU_TOOL_NGFX_PATH" in entries["ngfx"]["reason"]
    assert "does not run on linux-x64" in entries["gpudebug"]["reason"]
    assert all(entry["available"] or entry["reason"] for entry in entries.values())


@pytest.fixture
def artifacts(tmp_path, monkeypatch):
    monkeypatch.setattr(worker_state, "artifact_store", ArtifactStore(tmp_path / "artifacts"))


@pytest.mark.usefixtures("artifacts")
def test_native_run_passes_arguments_through_and_registers_what_was_written(executable, monkeypatch):
    monkeypatch.setenv("GPU_TOOL_NGFX_PATH", str(executable))
    arguments = ["--activity=GPU Trace Profiler", "--env", 'FOO=1; "BAR"=0;'] if not host.IS_WINDOWS else ["--activity=x"]
    outcome = asyncio.run(native.dispatch("run", {"tool": "ngfx", "arguments": arguments}))
    assert outcome.ok, outcome
    assert json.loads(outcome.data["stdout"]) == arguments
    assert "report.txt" in {Path(path).name for path in outcome.data["saved_paths"]}


@pytest.mark.usefixtures("artifacts")
def test_native_run_does_not_run_a_server():
    outcome = asyncio.run(native.dispatch("run", {"tool": "ngfx-mcp", "arguments": []}))
    assert not outcome.ok and outcome.code == "native_tool_is_server"


@pytest.mark.skipif(host.IS_WINDOWS, reason="a file is executable by its suffix there")
def test_the_command_line_says_when_the_program_cannot_be_started(executable):
    executable.chmod(0o644)
    root = Path(__file__).resolve().parents[1]
    completed = subprocess.run([sys.executable, str(root / "cli" / "run_cli.py"), "native", "ngfx"],
                               env={**os.environ, "GPU_TOOL_NGFX_PATH": str(executable)}, capture_output=True, text=True, timeout=60)
    assert completed.returncode == 1 and json.loads(completed.stdout)["error"]["code"] == "external_tool_not_started"


def test_the_command_line_hands_over_the_console(executable):
    env = {**os.environ, "GPU_TOOL_NGFX_PATH": str(executable)}
    root = Path(__file__).resolve().parents[1]
    completed = subprocess.run([sys.executable, str(root / "cli" / "run_cli.py"), "native", "ngfx", "--", "--help", "-x"],
                               cwd=executable.parent, env=env, capture_output=True, text=True, timeout=60)
    assert completed.returncode == 0, completed.stderr
    assert json.loads(completed.stdout) == ["--help", "-x"]
