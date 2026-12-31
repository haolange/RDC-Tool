"""Arm Streamline through its command line and its Android script."""

from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path
from typing import Dict, List, Sequence

from gpu_tool.errors import CoreError
from gpu_tool.host.program import ProgramResult, run_checked
from gpu_tool.native import programs
from gpu_tool.native.android.adb import Device

# The tables `-report` can write; `-all` is every one of them.
REPORTS = ("timeline", "callpath", "function", "log", "opencl", "bookmarks")


def _opened(capture: Path, directory: Path) -> Path:
    """An .apc capture is a directory. streamline_me.py leaves it in a zip, which only the graphical Streamline is documented to open."""
    if capture.suffix.lower() != ".zip":
        return capture
    unpacked = directory / capture.stem
    shutil.unpack_archive(capture, unpacked)
    return next(iter(sorted(unpacked.glob("*.apc"))), unpacked)


def report(capture: Path, reports: Sequence[str], output_dir: Path, *, timeout_s: float) -> ProgramResult:
    """Write the chosen reports of a capture as CSV files into the directory."""
    command = [str(programs.locate("streamline-cli").path), "-report", *(f"-{name}" for name in reports), "-format", "csv",
               "-output", str(output_dir), str(_opened(capture, output_dir))]
    return run_checked(command, name="streamline-cli", output_dir=output_dir, timeout_s=timeout_s)


def _android_files() -> Path:
    directory = programs.locate("streamline-cli").path.resolve().parent / "bin" / "android"
    if not (directory / "streamline_me.py").is_file():
        raise CoreError(code="native_tool_unavailable", category="capability",
                        message=f"This Streamline installation has no {directory / 'streamline_me.py'}, which profiles Android applications",
                        details={"tool": "streamline_me.py", "vendor": "arm", "override": programs.known("streamline-cli").override})
    return directory


def headless_command(package: str, configuration: Path, capture: Path, *, activity: str | None, activity_arguments: str | None,
                     abi: str) -> List[str]:
    directory = _android_files()
    daemon = directory / ("arm64" if abi.startswith("arm64") else "arm") / "gatord"
    return [sys.executable, str(directory / "streamline_me.py"), "--package", package, "--daemon", str(daemon),
            "--config", str(configuration), "--headless", str(capture),
            *(["--package-activity", activity] if activity else []), *(["--package-arguments", activity_arguments] if activity_arguments else [])]


def device_environment(serial: str) -> Dict[str, str]:
    """streamline_me.py runs the adb on PATH; adb itself reads the serial to talk to from ANDROID_SERIAL."""
    adb = programs.locate("adb").path
    return {**os.environ, "ANDROID_SERIAL": serial, "PATH": os.pathsep.join([str(adb.parent), os.environ.get("PATH", "")])}


def capture_android(device: Device, package: str, configuration: Path, output_dir: Path, *, activity: str | None,
                    activity_arguments: str | None, timeout_s: float) -> Path:
    """Profile an application until it exits. A package that is not debuggable needs a rooted device."""
    capture = output_dir / f"{package}.apc.zip"
    run_checked(headless_command(package, configuration, capture, activity=activity, activity_arguments=activity_arguments,
                                 abi=device.properties("ro.product.cpu.abi")["ro.product.cpu.abi"]),
                name="streamline_me", output_dir=output_dir, timeout_s=timeout_s, env=device_environment(device.serial))
    return capture
