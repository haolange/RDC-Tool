from __future__ import annotations

import argparse
import json
from pathlib import Path

import pytest

from gpu_tool import cli, host_tools, runtime_paths
from gpu_tool.backends import workers
from gpu_tool.runtime_paths import HOST_LAYOUTS, UnsupportedHost

ROOT = Path(__file__).resolve().parents[1]


def test_tools_root_is_the_installation():
    assert runtime_paths.tools_root() == ROOT


@pytest.mark.parametrize("target", sorted(HOST_LAYOUTS))
def test_runtime_paths_follow_the_host_layout(pin_host, target):
    pin_host(target)
    layout = HOST_LAYOUTS[target]
    assert runtime_paths.binaries_root() == ROOT / layout.runtime_dir
    assert layout.has_renderdoc is (target != "darwin-arm64")
    if layout.has_renderdoc:
        assert runtime_paths.native_library_path() == ROOT / layout.runtime_dir / layout.native_library
        assert runtime_paths.binding_module_path() == ROOT / layout.runtime_dir / layout.binding_module
    tools = {"windows-x64": {"adb", "spirv_as", "spirv_dis", "dxc", "dxcompiler"},
             "linux-x64": {"adb", "spirv_as", "spirv_dis"}, "darwin-arm64": {"adb"}}
    assert set(layout.host_tools) == tools[target]


def test_unknown_host_is_rejected_by_name(pin_host):
    pin_host("plan9-mips")
    with pytest.raises(UnsupportedHost, match="plan9-mips"):
        runtime_paths.binaries_root()


def test_doctor_reports_unsupported_host(monkeypatch, capsys):
    monkeypatch.setattr(cli, "host_layout", lambda: (_ for _ in ()).throw(UnsupportedHost("plan9-mips")))
    code = cli._cmd_doctor(argparse.Namespace(daemon_context="default"))
    payload = json.loads(capsys.readouterr().out)
    assert code == cli.EXIT_RUNTIME_ERR
    assert payload["error"]["code"] == "unsupported_host"
    assert payload["error"]["details"]["supported_hosts"] == sorted(HOST_LAYOUTS)


def test_a_host_without_renderdoc_routes_to_the_tools_worker_and_refuses_replay(pin_host):
    pin_host("darwin-arm64")
    assert workers.route("metric.compare") is workers.TOOLS
    assert workers.route("system.healthcheck") is workers.TOOLS
    with pytest.raises(workers.BackendUnavailable, match="capture.open_file needs RenderDoc.*not available for darwin-arm64"):
        workers.route("capture.open_file")


def test_doctor_on_a_host_without_renderdoc_checks_only_what_the_host_has(monkeypatch, capsys, tmp_path, pin_host):
    pin_host("darwin-arm64")
    for relative in ("bin/gpu-tool", "cli/run_cli.py"):
        (tmp_path / relative).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / relative).write_bytes(b"fixture")
    monkeypatch.setattr(cli, "tools_root", lambda: tmp_path)
    monkeypatch.setattr(runtime_paths, "tools_root", lambda: tmp_path)
    monkeypatch.setattr(cli, "_daemon_status_payload", lambda context: {"ok": True, "data": {"running": False}})
    monkeypatch.setattr(cli, "missing_dependencies", lambda: [])
    monkeypatch.setattr(cli, "validate_bundled_python_layout", lambda: (True, [], {}))
    monkeypatch.setattr(host_tools, "host_tools_status", lambda: {"adb": {"available": True, "path": "adb"}})
    monkeypatch.setattr(host_tools, "validate_bundled_host_tools", lambda: (True, []))

    code = cli._cmd_doctor(argparse.Namespace(daemon_context="default"))
    payload = json.loads(capsys.readouterr().out)

    assert code == cli.EXIT_OK, payload
    details = payload["data"]
    assert details["renderdoc"]["available"] is False
    assert "not available for darwin-arm64" in details["renderdoc"]["reason"]
    assert details["renderdoc"]["failures"] == [] and details["android_apk_failures"] == []
    assert details["renderdoc"]["native_build"]["status"] == "not_applicable"
    assert details["renderdoc"]["loaded_runtime"]["status"] == "not_applicable"
    assert details["shader_tools"]["spirv_as"]["available"] is False


def test_python_children_import_this_installation_even_from_a_shadowing_cwd(tmp_path):
    import os
    import subprocess
    shadow = tmp_path / "gpu_tool"
    shadow.mkdir()
    (shadow / "__init__.py").write_text("raise ImportError('shadow package imported from the working directory')\n")
    probe = runtime_paths.child_python_argv("gpu_tool.runtime_paths")
    assert probe[1] == "-P"
    result = subprocess.run(probe, cwd=tmp_path, env=runtime_paths.child_python_env(os.environ),
                            capture_output=True, text=True, timeout=60, check=False)
    assert result.returncode == 0, result.stderr
