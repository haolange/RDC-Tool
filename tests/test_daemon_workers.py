"""One daemon, several workers: routing by backend, and one worker's end never reaching the other."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

from gpu_tool.backends import workers
from gpu_tool.daemon import server as daemon_server
from gpu_tool.host import worker_process as daemon_worker
from gpu_tool.platform import process
from gpu_tool.platform.ipc import Endpoint
from gpu_tool.runtime_state import load_context_state, save_context_state

FAKES = Path(__file__).resolve().parent / "fakes"


@pytest.fixture
def daemon(monkeypatch):
    runtime = daemon_server.DaemonRuntime(endpoint=Endpoint("fixture"), token="fixture", daemon_context="two-workers")
    monkeypatch.setattr(runtime, "_persist_state", lambda: None)
    yield runtime
    for worker in runtime._workers.values():
        worker.stop()
        for path in Path(worker.log_path).parent.glob("worker_*_two-workers.log*"):
            path.unlink(missing_ok=True)


def _call(daemon, operation, args=None):
    channel = daemon_server._ClientChannel(None, f"req-{operation}", stream=False)
    return daemon._run_exec(operation, args or {}, transport="cli", remote=False, request_id=channel.request_id,
                            no_progress_ms=60000, channel=channel)["result"]


def test_a_host_without_renderdoc_serves_everything_that_needs_none(monkeypatch, daemon, tmp_path):
    monkeypatch.setattr(workers, "renderdoc_missing", lambda: "RenderDoc is not installed for this host")
    context = _call(daemon, "session.get_context")
    assert context["ok"] is True, context
    assert context["data"]["process_identity"]["worker"]["pid"] == daemon._workers["tools"].previous_identity().pid
    assert _call(daemon, "system.healthcheck")["data"]["checks"] == [{"name": "artifact_dir_writable", "ok": True}]
    refused = _call(daemon, "capture.open_file", {"file_path": str(tmp_path / "frame.rdc")})
    assert (refused["error"]["code"], refused["error"]["category"]) == ("backend_unavailable", "capability")
    assert refused["error"]["details"]["outcome"] == "not_started" and refused["error"]["details"]["backend"] == "renderdoc"
    assert set(daemon._workers) == {"tools"}


def test_configuration_reaches_every_worker_of_the_context(monkeypatch, daemon, tmp_path):
    monkeypatch.setattr(workers, "renderdoc_missing", lambda: "")
    artifacts = str((tmp_path / "artifacts").resolve())
    assert _call(daemon, "system.set_config", {"config": {"artifact_dir": artifacts}})["ok"] is True
    # The RenderDoc worker answers this one; it was never told about the change itself.
    capabilities = _call(daemon, "system.get_capabilities")
    assert capabilities["data"]["capabilities"]["artifact_dir"] == artifacts
    assert set(daemon._workers) == {"tools", "renderdoc"}


@pytest.mark.parametrize("lost, kept", [("tools", "renderdoc"), ("renderdoc", "tools")])
def test_losing_one_worker_leaves_the_other_running(monkeypatch, daemon, lost, kept):
    monkeypatch.setattr(workers, "renderdoc_missing", lambda: "")
    monkeypatch.setattr(daemon_worker, "child_python_argv",
                        lambda module, *args: [sys.executable, str(FAKES / "scripted_worker.py"), *args])
    operations = {"tools": "artifact.list", "renderdoc": "event.list_passes"}
    for operation in operations.values():
        assert _call(daemon, operation)["ok"] is True
    save_context_state({"sessions": {"owned": {"session_id": "owned", "is_live": True}}, "captures": {}}, "two-workers")
    before = {name: worker.previous_identity() for name, worker in daemon._workers.items()}
    assert process.kill_tree(before[lost]) and daemon._workers[lost]._proc.wait(timeout=5) is not None

    assert _call(daemon, operations[kept])["ok"] is True
    assert daemon._workers[kept].previous_identity() == before[kept]
    status = daemon._context_status()["result"]["workers"]
    assert (status[lost]["state"], status[kept]["state"]) == ("exited", "alive")
    # The lost worker starts again with its next request; only a lost replay needs a restart.
    assert _call(daemon, operations[lost])["ok"] is True
    assert daemon._workers[lost].previous_identity() != before[lost]
    recovery = load_context_state("two-workers")["sessions"]["owned"]["recovery"]
    assert (recovery["status"] == "requires_restart") is (lost == "renderdoc")
