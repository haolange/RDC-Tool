from __future__ import annotations

import io
import json
import os
from pathlib import Path

import pytest

from gpu_tool.backends import workers
from gpu_tool.backends.renderdoc.worker import RUNTIME
from gpu_tool.core import dispatch as runtime_dispatch
from gpu_tool.host import worker_main, worker_process as daemon_worker, worker_state
from gpu_tool.host.worker_process import WorkerProcess, WorkerSpec


ROOT = Path(__file__).resolve().parents[1]


def test_worker_process_runs_the_runtime_module_of_its_spec(monkeypatch) -> None:
    from gpu_tool.platform import host
    host.host_target()  # Resolve the actual host before replacing subprocess.Popen.
    captured: dict[str, object] = {}

    class _FakeProcess:
        pid = 12345
        stdin = io.StringIO()
        stdout = io.StringIO('{"kind":"ready","runtime":{"binaries_dir":"/library"}}\n')
        stderr = io.StringIO("worker started\n")

        def poll(self):  # type: ignore[no-untyped-def]
            return None

    def _fake_popen(cmd, **kwargs):  # type: ignore[no-untyped-def]
        captured["cmd"] = cmd
        captured["env"] = kwargs["env"]
        captured["kwargs"] = kwargs
        return _FakeProcess()

    monkeypatch.setattr(daemon_worker.subprocess, "Popen", _fake_popen)
    verified: list[bool] = []
    spec = WorkerSpec("sample", "sample.backend", verify=lambda: verified.append("cmd" not in captured))
    worker = WorkerProcess(spec, context_id="pytest-worker")
    worker._spawn()
    try:
        assert verified == [True]  # The runtime was checked before the process existed.
        assert captured["cmd"][-4:] == ["--runtime", "sample.backend", "--context-id", "pytest-worker"]
        # stderr is piped and drained into the bounded worker log, never discarded.
        assert captured["kwargs"]["stderr"] == daemon_worker.subprocess.PIPE
        worker._stderr_thread.join(2)
        assert worker._stack_log(0)["tail"] == "worker started"
        assert worker.log_path.endswith("worker_sample_pytest-worker.log")
        env = captured["env"]
        assert isinstance(env, dict)
        assert env["PYTHONPATH"].split(os.pathsep)[0] == str(ROOT)
        assert env["GPU_TOOL_DAEMON_PID"] == str(os.getpid())
        assert env["GPU_TOOL_DAEMON_BIRTH"] == daemon_worker.process.self_identity().birth
        if os.name == "nt":
            options = captured["kwargs"]
            assert options["creationflags"] == (daemon_worker.subprocess.CREATE_NEW_CONSOLE | daemon_worker.subprocess.CREATE_NEW_PROCESS_GROUP)
            assert not options["creationflags"] & (daemon_worker.subprocess.CREATE_NO_WINDOW | daemon_worker.subprocess.DETACHED_PROCESS)
            assert options["startupinfo"].dwFlags & daemon_worker.subprocess.STARTF_USESHOWWINDOW
            assert options["startupinfo"].wShowWindow == daemon_worker.subprocess.SW_HIDE
            assert options["stdin"] == daemon_worker.subprocess.PIPE
            assert options["stdout"] == daemon_worker.subprocess.PIPE

        recorded = json.loads(worker_state.worker_state_path("sample", "pytest-worker").read_text(encoding="utf-8"))
        assert (recorded["context_id"], recorded["running"], recorded["pid"]) == ("pytest-worker", True, 12345)
        assert recorded["binaries_dir"] == "/library"
    finally:
        worker._proc = None
        worker._close_log()
        worker_state.clear_worker_state("sample", "pytest-worker")
        Path(worker.log_path).unlink(missing_ok=True)


def test_renderdoc_worker_rejects_an_invalid_native_set_before_spawn(monkeypatch):
    monkeypatch.setattr(workers, "native_manifest_status", lambda root: {"status": "invalid", "reason": "native bytes differ"})
    monkeypatch.setattr(daemon_worker.subprocess, "Popen", lambda *a, **kw: pytest.fail("unverified runtime was spawned"))
    worker = WorkerProcess(workers.RENDERDOC, context_id="invalid-native")
    with pytest.raises(RuntimeError, match="integrity failed before worker"):
        worker._spawn()
    assert worker._proc is None


def test_mixed_loaded_runtime_rejects_new_work_but_keeps_cleanup_available(monkeypatch):
    from gpu_tool.native.renderdoc import runtime_identity
    monkeypatch.setenv("GPU_TOOL_CONTEXT_ID", "default")
    called = []
    async def dispatch(runtime, operation, *args, **kwargs):
        called.append(operation)
        return {"closed": True}
    async def shutdown(**kwargs):
        called.append("shutdown")
    monkeypatch.setattr(runtime_dispatch, "dispatch_operation", dispatch)
    monkeypatch.setattr(RUNTIME, "shutdown", shutdown)
    monkeypatch.setattr(runtime_identity, "loaded_runtime_identity", lambda *args: {"status": "mismatch"})
    requests = [
        {"id": "query", "method": "exec", "params": {"operation": "texture.get_pixel_history"}},
        {"id": "clear", "method": "clear_context"},
        {"id": "stop", "method": "shutdown"},
    ]
    monkeypatch.setattr(worker_main.sys, "stdin", io.StringIO("\n".join(json.dumps(item) for item in requests)))
    outputs = []
    monkeypatch.setattr(worker_main, "_emit", outputs.append)
    assert worker_main.serve(RUNTIME, "mixed-runtime") == 0
    assert outputs[1]["ok"] is False
    assert "configured runtime" in outputs[1]["error"]["message"]
    assert called == ["session.clear_context", "shutdown"]


def test_worker_keeps_loop_and_native_thread_across_requests_and_shutdown(monkeypatch):
    import asyncio
    import threading
    import time
    monkeypatch.setenv("GPU_TOOL_CONTEXT_ID", "default")
    loops=[]
    native_threads=[]
    def native():
        native_threads.append(threading.get_ident())
        time.sleep(0.002)
    async def dispatch(*args, **kwargs):
        loops.append(id(asyncio.get_running_loop()))
        await asyncio.gather(asyncio.to_thread(native), asyncio.to_thread(native))
        return {"success": True}
    async def shutdown(**kwargs):
        loops.append(id(asyncio.get_running_loop()))
        await asyncio.to_thread(native)
    monkeypatch.setattr(runtime_dispatch, "dispatch_operation", dispatch)
    monkeypatch.setattr(RUNTIME, "shutdown", shutdown)
    requests=[{"id":str(i),"method":method,"params":{"operation":"test.operation"}} for i,method in enumerate(["exec","exec","shutdown"])]
    monkeypatch.setattr(worker_main.sys,"stdin",io.StringIO("\n".join(json.dumps(x) for x in requests)))
    outputs=[]
    monkeypatch.setattr(worker_main, "_emit",outputs.append)
    assert worker_main.serve(RUNTIME, "thread-test") == 0
    assert len(loops) == 3 and len(set(loops)) == 1
    assert len(native_threads) == 5 and len(set(native_threads)) == 1
    assert outputs[-1]["result"] == {"stopped": True}


def test_worker_eof_shuts_down_before_thread_executor_closes(monkeypatch):
    monkeypatch.setenv("GPU_TOOL_CONTEXT_ID", "default")
    closed=[]
    async def shutdown(**kwargs): closed.append(kwargs)
    monkeypatch.setattr(RUNTIME, "shutdown", shutdown)
    monkeypatch.setattr(worker_main.sys,"stdin",io.StringIO(""))
    monkeypatch.setattr(worker_main, "_emit",lambda result: None)
    assert worker_main.serve(RUNTIME, "eof-test") == 0
    assert closed == [{}]


def test_request_does_not_implicitly_spawn_a_missing_worker(monkeypatch):
    worker = WorkerProcess(workers.TOOLS, context_id="owned-context")
    monkeypatch.setattr(worker, "ensure_started", lambda: pytest.fail("request must not replace its controller"))
    with pytest.raises(RuntimeError, match="unavailable"):
        worker.request("exec", {"operation": "export.texture"}, no_progress_s=5)
