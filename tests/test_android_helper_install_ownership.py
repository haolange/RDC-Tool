from types import SimpleNamespace

import pytest

from gpu_tool.native.renderdoc import remote_bootstrap as rb


def result(apk_path="unused.apk"):
    return rb.AndroidBootstrapResult(adb_path="adb", device_serial="device", package_name="org.renderdoc.renderdoccmd.arm64",
        activity_name="helper.Loader", abi="arm64-v8a", host="127.0.0.1", port=1, remote_port=2,
        apk_path=apk_path, forward_spec="tcp:1")


def runner(monkeypatch, package_output, *, probe_code=0, install_code=0, install_error=""):
    commands = []
    def run(cmd, **kwargs):
        commands.append(cmd)
        if cmd[-3:] == ["dumpsys", "package", "installs"]:
            return SimpleNamespace(returncode=0, stdout="Active install sessions:\n", stderr="")
        if "shell" in cmd and "pm" in cmd:
            return SimpleNamespace(returncode=probe_code, stdout=package_output, stderr="probe denied" if probe_code else "")
        return SimpleNamespace(returncode=install_code, stdout="Success" if not install_code else "", stderr=install_error)
    monkeypatch.setattr(rb.subprocess, "run", run)
    return commands


def test_installed_stopped_helper_is_reused_without_install_or_local_apk(monkeypatch):
    commands = runner(monkeypatch, "package:org.renderdoc.renderdoccmd.arm64\n")
    value = result()
    rb._ensure_android_helper_installed(value, rb.AndroidBootstrapOptions())
    assert not any("install" in cmd or "uninstall" in cmd for cmd in commands)
    assert value.installed_apk is False
    assert value.uninstalled_existing is False
    assert value.install_mode == "existing"
    assert value.cleanup_actions == []


@pytest.mark.parametrize("output,code", [("", 1), ("Error: inaccessible", 0), ("unrecognized output", 0)])
def test_unknown_package_state_fails_before_any_install(monkeypatch, output, code):
    commands = runner(monkeypatch, output, probe_code=code)
    with pytest.raises(rb.AndroidRemoteBootstrapError) as caught:
        rb._ensure_android_helper_installed(result(), rb.AndroidBootstrapOptions())
    assert caught.value.code == "android_package_probe_failed"
    assert not any("install" in cmd or "uninstall" in cmd for cmd in commands)


def test_absent_helper_is_installed_once_without_replace_flag(monkeypatch, tmp_path):
    apk = tmp_path / "helper.apk"
    apk.write_bytes(b"fixture")
    monkeypatch.setattr(rb, "read_apk_identity", lambda _: {"package_name": result().package_name, "version_code": 145, "apk_sha256": "a" * 64})
    commands = runner(monkeypatch, "")
    value = result(str(apk))
    rb._ensure_android_helper_installed(value, rb.AndroidBootstrapOptions())
    installs = [cmd for cmd in commands if "install" in cmd]
    assert len(installs) == 1
    assert "-r" not in installs[0]
    assert not any("uninstall" in cmd for cmd in commands)
    assert value.installed_apk is True
    assert value.uninstalled_existing is False


@pytest.mark.parametrize("failure", ["INSTALL_FAILED_UPDATE_INCOMPATIBLE", "INSTALL_FAILED_VERSION_DOWNGRADE", "INSTALL_FAILED_ALREADY_EXISTS"])
def test_install_failure_or_package_race_never_uninstalls_or_retries(monkeypatch, tmp_path, failure):
    apk = tmp_path / "helper.apk"
    apk.write_bytes(b"fixture")
    monkeypatch.setattr(rb, "read_apk_identity", lambda _: {"package_name": result().package_name, "version_code": 145, "apk_sha256": "a" * 64})
    commands = runner(monkeypatch, "", install_code=1, install_error=failure)
    with pytest.raises(rb.AndroidRemoteBootstrapError) as caught:
        rb._ensure_android_helper_installed(result(str(apk)), rb.AndroidBootstrapOptions())
    assert caught.value.code == "android_apk_install_failed"
    assert len([cmd for cmd in commands if "install" in cmd]) == 1
    assert not any("uninstall" in cmd or "-r" in cmd for cmd in commands)


def test_package_probe_stderr_cannot_be_treated_as_absent(monkeypatch):
    commands = []
    def run(cmd, **kwargs):
        commands.append(cmd)
        return SimpleNamespace(returncode=0, stdout="", stderr="permission denied")
    monkeypatch.setattr(rb.subprocess, "run", run)
    with pytest.raises(rb.AndroidRemoteBootstrapError) as caught:
        rb._ensure_android_helper_installed(result(), rb.AndroidBootstrapOptions())
    assert caught.value.code == "android_package_probe_failed"
    assert not any("install" in cmd for cmd in commands)


@pytest.mark.parametrize("fresh_install", [False, True])
def test_starting_process_does_not_acquire_existing_installation_config(monkeypatch, fresh_install):
    value = result()
    value.apk_sha256 = "a" * 64
    config_writes = []
    shell_commands = []
    forward_commands = []
    def ensure(item, options):
        item.installed_apk = fresh_install
    def shell(adb, serial, *args, **kwargs):
        assert (adb, serial) == (value.adb_path, value.device_serial)
        shell_commands.append(args)
        if args[:2] == ("am", "start"):
            output = "Starting: Intent"
        elif args == ("pm", "path", value.package_name):
            output = "package:/data/app/helper/base.apk\n"
        elif args == ("sha256sum", "/data/app/helper/base.apk"):
            output = "b" * 64 + "  /data/app/helper/base.apk\n"
        else:
            pytest.fail(f"Unexpected helper shell command: {args!r}")
        return SimpleNamespace(returncode=0, stdout=output, stderr="")
    def forward(cmd, **kwargs):
        forward_commands.append(cmd)
        assert cmd == ["adb", "-s", "device", "forward", "--no-rebind", "tcp:1", "localabstract:renderdoc_2"]
        return SimpleNamespace(returncode=0, stdout="", stderr="")
    monkeypatch.setattr(rb, "_ensure_android_helper_installed", ensure)
    monkeypatch.setattr(rb, "_ensure_renderdoc_conf", lambda item: config_writes.append(item.package_name))
    monkeypatch.setattr(rb, "_list_renderdoc_socket_ports", lambda *args: [2])
    monkeypatch.setattr(rb, "_package_pids", lambda *args: [91])
    monkeypatch.setattr(rb, "_adb_shell", shell)
    monkeypatch.setattr(rb, "_run_subprocess", forward)
    observed = rb._prepare_android_service_steps(value, rb.AndroidBootstrapOptions(), False, "helper/.Loader")
    assert observed.started_activity is True
    assert observed.owned_pids == [91]
    assert observed.created_forward is True
    assert bool(config_writes) is fresh_install
    assert len(shell_commands) == 3
    assert shell_commands[0][:2] == ("am", "start")
    assert len(forward_commands) == 1
    assert observed.installed_apk is fresh_install
    assert observed.uninstalled_existing is False
    assert observed.cleanup_actions == ["activity-started", "adb-forward"]
    assert observed.apk_sha256 == "a" * 64
    assert observed.installed_apk_sha256 == "b" * 64
    assert observed.apk_identity_status == "different"


@pytest.fixture(autouse=True)
def short_install_wait_budget(monkeypatch):
    monkeypatch.setattr(rb, "_request_budget", lambda cancelled=None: rb.ConnectionBudget(5, cancelled))
