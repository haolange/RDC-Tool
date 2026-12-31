from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

from gpu_tool import cli

ROOT = Path(__file__).resolve().parents[1]
LAUNCHER = ROOT / "cli" / "run_cli.py"


def _run(*args, code=None):
    command = [sys.executable, "-c", code, *args] if code else [sys.executable, str(LAUNCHER), *args]
    return subprocess.run(command, capture_output=True, encoding="utf-8", timeout=60, cwd=ROOT)


def test_launcher_and_package_entry_share_one_version_payload():
    result = _run("version", "--json")
    assert result.returncode == 0, result.stderr
    payload = json.loads(result.stdout)
    expected = cli._version_payload()
    assert payload["data"] == expected["data"]
    assert payload["schema_version"] == expected["schema_version"]


def test_version_reports_the_served_catalog_identity():
    payload = json.loads(_run("version", "--json").stdout)
    listed = json.loads(_run("tools", "list", "--json").stdout)["data"]
    assert payload["data"]["catalog"] == {
        "schema_version": listed["schema_version"],
        "fingerprint": listed["fingerprint"],
        "tool_count": listed["tool_count"],
    }


def test_launcher_has_no_private_options():
    result = _run("--context-id", "x", "version")
    assert result.returncode != 0
    assert "unrecognized arguments" in result.stderr or "invalid choice" in result.stderr


def test_subcommand_help_is_reachable():
    result = _run("daemon", "--help")
    assert result.returncode == 0
    assert "start" in result.stdout and "stop" in result.stdout


def test_completion_covers_every_subcommand_and_long_option():
    words = set(cli._completion_words())
    assert {"batch", "describe", "run", "update", "--namespace", "--owner-pid", "--daemon-context"} <= words
    assert "pipeline.get_state" in words


def test_doctor_reports_missing_dependencies_without_crashing():
    # -S skips site-packages, so every third-party dependency is genuinely absent.
    code = f"import sys; sys.path.insert(0, {str(ROOT)!r}); sys.argv = ['gpu-tool', '--json', 'doctor']; from gpu_tool.cli import main; main()"
    result = subprocess.run([sys.executable, "-S", "-c", code], capture_output=True, encoding="utf-8", timeout=60, cwd=ROOT)
    payload = json.loads(result.stdout)
    assert payload["result_kind"] == "gpu_tool.doctor"
    assert payload["ok"] is False
    missing = set(payload["error"]["details"]["dependencies"]["missing"])
    assert {"numpy", "Pillow", "pydantic", "aiofiles"} <= missing


def _script(tmp_path, body):
    path = tmp_path / "probe.py"
    path.write_text(body, encoding="utf-8")
    return path


def _run_script(tmp_path, *args, env=None):
    return subprocess.run([sys.executable, str(LAUNCHER), *args], capture_output=True, encoding="utf-8", timeout=60,
                          cwd=tmp_path, env=env)


def test_run_gives_the_script_its_own_argv_main_module_imports_and_exit_status(tmp_path):
    (tmp_path / "scripts").mkdir()
    (tmp_path / "scripts" / "sibling.py").write_text("VALUE = 41\n", encoding="utf-8")
    script = _script(tmp_path / "scripts", "import os, sys, pickle, sibling, gpu_tool.sdk\n"
                     "class Kept: pass\n"
                     "pickle.dumps(Kept())\n"
                     "print(__name__, sys.argv[1:], sibling.VALUE, os.environ.get('GPU_TOOL_CONTEXT'))\n"
                     "sys.exit(7)\n")
    env = {key: value for key, value in os.environ.items() if key != "GPU_TOOL_CONTEXT"}
    result = _run_script(tmp_path, "--daemon-context", "chosen", "run", "scripts/probe.py", "--daemon-context", "-h", env=env)
    assert (result.returncode, result.stderr) == (7, "")
    assert result.stdout == "__main__ ['--daemon-context', '-h'] 41 chosen\n"
    inherited = _run_script(tmp_path, "run", str(script), env={**env, "GPU_TOOL_CONTEXT": "from-shell"})
    assert inherited.stdout == "__main__ [] 41 from-shell\n"


def test_run_compiles_the_script_without_the_launchers_future_imports(tmp_path):
    result = _run_script(tmp_path, "run", str(_script(tmp_path, "def f(x: int): pass\nprint(f.__annotations__['x'] is int)\n")))
    assert result.stdout == "True\n", result.stderr


def test_run_traceback_starts_at_the_script(tmp_path):
    result = _run_script(tmp_path, "run", str(_script(tmp_path, "def fail():\n    raise KeyError('x')\nfail()\n")))
    assert result.returncode == 1 and result.stdout == ""
    frames = [line for line in result.stderr.splitlines() if line.startswith("  File ")]
    assert len(frames) == 2 and all("probe.py" in line for line in frames), result.stderr
    broken = _run_script(tmp_path, "run", str(_script(tmp_path, "def (:\n")))
    assert broken.returncode == 1 and "SyntaxError" in broken.stderr and "cli_run" not in broken.stderr


def test_run_of_a_missing_script_is_a_validation_error(tmp_path):
    result = _run_script(tmp_path, "run", "absent.py")
    payload = json.loads(result.stdout)
    assert result.returncode == cli.EXIT_RUNTIME_ERR
    assert (payload["result_kind"], payload["error"]["code"], payload["error"]["category"]) == (
        "gpu_tool.run", "script_not_found", "validation")
