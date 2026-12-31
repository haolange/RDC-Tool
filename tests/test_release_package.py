from __future__ import annotations

import json
import zipfile
from pathlib import Path

import pytest

from scripts import package_release, verify_release_package


@pytest.fixture(autouse=True)
def _windows_package(pin_host):
    pin_host("windows-x64")  # these fixtures build windows-x64 packages


def _write(path: Path, content: str = "ok\n") -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def test_package_release_builds_self_contained_zip(tmp_path: Path, monkeypatch) -> None:
    root = tmp_path / "tools"
    for rel in (
        "AGENTS.md",
        "CHANGELOG.md",
        "LICENSE",
        "THIRD_PARTY_NOTICES.md",
        "README.md",
        "pyproject.toml",
        "bin/gpu-tool.cmd",
        "install.cmd",
        "bin/gpu-tool",
        "cli/run_cli.py",
        "docs/quickstart.md",
        "gpu_tool/__init__.py",
        "scripts/gpu_tool_install.ps1",
        "scripts/smoke_cli.sh",
        "scripts/verify_release_package.py",
        "spec/tool_catalog.json",
        "binaries/windows/x64/manifest.runtime.json",
        "binaries/android/arm64/org.renderdoc.renderdoccmd.arm64.apk",
        "binaries/android/arm32/org.renderdoc.renderdoccmd.arm32.apk",
        "binaries/linux/x64/lib/librenderdoc.so",
    ):
        _write(root / rel)
    _write(root / "binaries/windows/x64/manifest.runtime.json", "{}")
    # Only helpers the shared receipt pairs ship; the unpaired arm32 helper stays behind.
    _write(root / "binaries/native_build.json", json.dumps({"builds": [{"target": "windows-x64"}, {"target": "android-arm64"}]}))
    _write(root / "intermediate/logs/secret.log", "must not ship\n")
    _write(root / "tests/fixtures/sample.rdc", "fixture must not ship\n")
    _write(root / "docs/sample.rdc", "rdc suffix must not ship\n")

    monkeypatch.setattr(package_release, "tools_root", lambda: root)
    monkeypatch.setattr(package_release, '_source_revision', lambda root: 'a' * 40)
    # Archive layout is isolated here; mandatory qualification has separate tests.
    monkeypatch.setattr(package_release, '_qualify_source', lambda root: None)
    monkeypatch.setattr(package_release, '_qualify_package', lambda path: None)

    rc = package_release.main(["--out-dir", "dist"])

    assert rc == 0
    package = next((root / "dist").glob("gpu-tool-*-windows-x64.zip"))
    assert (root / "dist" / "SHA256SUMS").is_file()
    with zipfile.ZipFile(package) as zf:
        names = set(zf.namelist())
        assert "gpu-tool/RELEASE_MANIFEST.json" in names
        assert "gpu-tool/SBOM.json" in names
        assert "gpu-tool/LICENSE_INVENTORY.json" in names
        assert "gpu-tool/pyproject.toml" in names
        assert "gpu-tool/scripts/gpu_tool_install.ps1" in names
        assert "gpu-tool/THIRD_PARTY_NOTICES.md" in names
        assert "gpu-tool/uv.lock" not in names
        assert not any(name.startswith("gpu-tool/tests/") for name in names)
        assert not any(name.lower().endswith(".rdc") for name in names)
        assert "gpu-tool/intermediate/logs/secret.log" not in names
        assert {"gpu-tool/binaries/native_build.json", "gpu-tool/binaries/android/arm64/org.renderdoc.renderdoccmd.arm64.apk",
                "gpu-tool/binaries/windows/x64/manifest.runtime.json"} <= names
        assert not any(name.startswith(("gpu-tool/binaries/linux/", "gpu-tool/binaries/android/arm32/")) for name in names)
        manifest = json.loads(zf.read("gpu-tool/RELEASE_MANIFEST.json").decode("utf-8"))
        license_inventory = json.loads(zf.read("gpu-tool/LICENSE_INVENTORY.json").decode("utf-8"))
        sbom = json.loads(zf.read("gpu-tool/SBOM.json").decode("utf-8"))
    project_license = next(row for row in license_inventory if row["name"] == "gpu-tool")
    project_component = next(row for row in sbom["components"] if row["name"] == "gpu-tool")
    assert sbom["schema"] == "gpu-tool.sbom"
    assert project_license["license"] == "Apache-2.0"
    assert project_license["path"] == "LICENSE"
    assert project_component["license"] == "Apache-2.0"
    assert manifest["platform"] == "windows-x64"
    assert manifest["public_commands"] == ["gpu-tool"]
    assert sorted(manifest["entrypoints"]) == ["bin/gpu-tool", "bin/gpu-tool.cmd", "cli/run_cli.py", "install.cmd"]
    manifest_paths = {entry["path"] for entry in manifest["files"]}
    assert "pyproject.toml" in manifest_paths
    assert "uv.lock" not in manifest_paths
    assert not any(path == "tests" or path.startswith("tests/") for path in manifest_paths)
    assert not any(path.lower().endswith(".rdc") for path in manifest_paths)


def test_a_host_without_renderdoc_packages_only_its_own_runtime(tmp_path: Path, pin_host) -> None:
    pin_host("darwin-arm64")
    for rel in ("bin/gpu-tool", "binaries/darwin/arm64/adb/adb", "binaries/linux/x64/lib/librenderdoc.so",
                "binaries/android/arm64/org.renderdoc.renderdoccmd.arm64.apk"):
        _write(tmp_path / rel)
    _write(tmp_path / "binaries/native_build.json", json.dumps({"builds": [{"target": "android-arm64"}]}))

    shipped = {rel.as_posix() for _, rel in package_release.release_inputs(tmp_path)}

    assert shipped == {"bin/gpu-tool", "binaries/darwin/arm64/adb/adb"}


def test_verify_release_package_accepts_manifest_public_command_split(tmp_path: Path) -> None:
    root = tmp_path / "gpu-tool"
    for rel in ("bin/gpu-tool.cmd", "bin/gpu-tool", "cli/run_cli.py", "install.cmd"):
        _write(root / rel)
    manifest = {
        "name": "gpu-tool",
        "version": "1.0.0",
        "platform": "windows-x64",
        "public_commands": ["gpu-tool"],
        "entrypoints": ["bin/gpu-tool.cmd", "bin/gpu-tool", "cli/run_cli.py", "install.cmd"],
        "files": [
            {"path": "bin/gpu-tool.cmd", "size": 3, "sha256": "0" * 64},
            {"path": "bin/gpu-tool", "size": 3, "sha256": "0" * 64},
            {"path": "cli/run_cli.py", "size": 3, "sha256": "0" * 64},
            {"path": "install.cmd", "size": 3, "sha256": "0" * 64},
        ],
    }
    _write(root / "RELEASE_MANIFEST.json", json.dumps(manifest))

    verify_release_package._verify_release_manifest(root)


def test_verify_release_package_rejects_manifest_without_public_command(tmp_path: Path) -> None:
    root = tmp_path / "gpu-tool"
    for rel in ("bin/gpu-tool.cmd", "bin/gpu-tool", "cli/run_cli.py", "install.cmd"):
        _write(root / rel)
    manifest = {
        "name": "gpu-tool",
        "version": "1.0.0",
        "platform": "windows-x64",
        "entrypoints": ["bin/gpu-tool.cmd", "bin/gpu-tool", "cli/run_cli.py", "install.cmd"],
        "files": [
            {"path": "bin/gpu-tool.cmd", "size": 3, "sha256": "0" * 64},
            {"path": "bin/gpu-tool", "size": 3, "sha256": "0" * 64},
            {"path": "cli/run_cli.py", "size": 3, "sha256": "0" * 64},
            {"path": "install.cmd", "size": 3, "sha256": "0" * 64},
        ],
    }
    _write(root / "RELEASE_MANIFEST.json", json.dumps(manifest))

    with pytest.raises(RuntimeError, match="public_commands"):
        verify_release_package._verify_release_manifest(root)


def test_verify_release_package_rejects_manifest_with_rdc_fixture(tmp_path: Path) -> None:
    root = tmp_path / "gpu-tool"
    for rel in ("bin/gpu-tool.cmd", "bin/gpu-tool", "cli/run_cli.py", "install.cmd", "tests/fixtures/sample.rdc"):
        _write(root / rel)
    manifest = {
        "name": "gpu-tool",
        "version": "1.0.0",
        "platform": "windows-x64",
        "public_commands": ["gpu-tool"],
        "entrypoints": ["bin/gpu-tool.cmd", "bin/gpu-tool", "cli/run_cli.py", "install.cmd"],
        "files": [
            {"path": "bin/gpu-tool.cmd", "size": 3, "sha256": "0" * 64},
            {"path": "bin/gpu-tool", "size": 3, "sha256": "0" * 64},
            {"path": "cli/run_cli.py", "size": 3, "sha256": "0" * 64},
            {"path": "install.cmd", "size": 3, "sha256": "0" * 64},
            {"path": "tests/fixtures/sample.rdc", "size": 3, "sha256": "0" * 64},
        ],
    }
    _write(root / "RELEASE_MANIFEST.json", json.dumps(manifest))

    with pytest.raises(RuntimeError, match="test paths"):
        verify_release_package._verify_release_manifest(root)


def test_verify_release_package_checks_license_inventory_and_sbom(tmp_path: Path) -> None:
    root = tmp_path / "gpu-tool"
    _write(root / "LICENSE_INVENTORY.json", json.dumps([{"name": "gpu-tool", "version": "1.0.0", "license": "Apache-2.0", "path": "LICENSE"}]))
    components = [{"name": "gpu-tool", "version": "1.0.0", "license": "Apache-2.0", "path": "LICENSE"}]
    _write(root / "SBOM.json", json.dumps({"schema": "gpu-tool.sbom", "components": components}))

    verify_release_package._verify_license_inventory(root)

    # The SBOM identifier names the document kind; a versioned identifier is rejected.
    _write(root / "SBOM.json", json.dumps({"schema": "gpu-tool.sbom.v1", "components": components}))
    with pytest.raises(RuntimeError, match="SBOM schema"):
        verify_release_package._verify_license_inventory(root)
    _write(root / "SBOM.json", json.dumps({"schema": "gpu-tool.sbom", "components": components}))

    _write(root / "LICENSE_INVENTORY.json", json.dumps([{"name": "gpu-tool", "version": "1.0.0", "license": "MIT", "path": "LICENSE"}]))
    with pytest.raises(RuntimeError, match="license inventory mismatch"):
        verify_release_package._verify_license_inventory(root)


@pytest.mark.skipif(not hasattr(__import__("os"), "getuid"), reason="file modes are a POSIX property")
def test_package_extraction_restores_recorded_modes(tmp_path: Path) -> None:
    import os
    import stat
    source = tmp_path / "source/gpu-tool"
    _write(source / "cli/run_cli.py")
    _write(source / "bin/gpu-tool", "#!/bin/sh\n")
    os.chmod(source / "bin/gpu-tool", 0o755)
    archive = tmp_path / "package.zip"
    package_release._zip_dir(source, archive)
    verify_release_package._extract_package(archive, tmp_path / "out")
    assert (tmp_path / "out/gpu-tool/bin/gpu-tool").stat().st_mode & stat.S_IXUSR
    assert not (tmp_path / "out/gpu-tool/cli/run_cli.py").stat().st_mode & stat.S_IXUSR
