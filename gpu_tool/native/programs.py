"""The vendors' own command line programs: which ones GPU Tool knows and where this host has them.

GPU Tool never ships them. An explicit override wins, then PATH, then the
places the vendor's installer uses.
"""

from __future__ import annotations

import os
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from types import MappingProxyType
from typing import Dict, List, Mapping, Tuple

from gpu_tool.errors import CoreError
from gpu_tool.host_tools import OVERRIDE_VARIABLES, HostToolUnavailableError, resolve_host_tool
from gpu_tool.platform import host, process

_VERSION_TIMEOUT_S = 20.0


@dataclass(frozen=True)
class HostProgram:
    """One host's names for the program's executable, and glob patterns of its usual installation, newest version last."""

    executables: Tuple[str, ...]
    installed: Tuple[str, ...] = ()


@dataclass(frozen=True)
class NativeProgram:
    name: str
    vendor: str
    purpose: str
    hosts: Mapping[str, HostProgram]
    documentation: str
    # Arguments that print a version and exit, where the vendor documents them.
    version_arguments: Tuple[str, ...] = ()
    # An MCP server serves until it is told to stop, so it is connected to, not run to completion.
    mcp: Mapping[str, object] = field(default_factory=dict)
    # A program GPU Tool bundles is resolved by host_tools, under the name and override defined there.
    bundled: str = ""

    @property
    def override(self) -> str:
        return OVERRIDE_VARIABLES[self.bundled] if self.bundled else f"GPU_TOOL_{self.name.upper().replace('-', '_')}_PATH"


@dataclass(frozen=True)
class Located:
    path: Path
    source: str  # explicit | path | installed | bundled


# The Nsight guide documents the directory below the installation, not the installation root; the
# roots here are the installer's defaults. Set the override when Nsight lives elsewhere.
_NSIGHT_WINDOWS = "{ProgramFiles}/NVIDIA Corporation/Nsight Graphics */host/windows-desktop-nomad-x64/"
_NSIGHT_LINUX = "{HOME}/nvidia/NVIDIA-Nsight-Graphics-*/host/linux-desktop-nomad-x64/"
_NSIGHT_GUIDE = "https://docs.nvidia.com/nsight-graphics/UserGuide/"


def _nsight(name: str, purpose: str, *, linux: bool = True, mcp: Mapping[str, object] | None = None) -> NativeProgram:
    hosts = {"windows-x64": HostProgram((f"{name}.exe",), (f"{_NSIGHT_WINDOWS}{name}.exe",))}
    if linux:
        hosts["linux-x64"] = HostProgram((name,), (f"{_NSIGHT_LINUX}{name}",))
    return NativeProgram(name, "nvidia", purpose, MappingProxyType(hosts), _NSIGHT_GUIDE, mcp=mcp or {})


def _apple(name: str, purpose: str) -> NativeProgram:
    return NativeProgram(name, "apple", purpose, MappingProxyType({"darwin-arm64": HostProgram((name,))}),
                         "https://developer.apple.com/documentation/xcode/metal-command-line-tools")


_STREAMLINE = NativeProgram(
    "streamline-cli", "arm", "Capture and report Streamline profiles of Arm CPUs and Mali GPUs",
    MappingProxyType({
        "windows-x64": HostProgram(("Streamline-cli.exe",), ("{ProgramFiles}/Arm/Arm Performance Studio */streamline/Streamline-cli.exe",)),
        "linux-x64": HostProgram(("Streamline-cli", "streamline-cli")),
        "darwin-arm64": HostProgram(("Streamline-cli", "streamline-cli")),
    }), "https://developer.arm.com/documentation/101816/latest/Use-Streamline-from-the-command-line", version_arguments=("-version",))

_ANDROID_HOSTS = ("windows-x64", "linux-x64", "darwin-arm64")
PROGRAMS: Mapping[str, NativeProgram] = MappingProxyType({program.name: program for program in (
    _nsight("ngfx", "Run Nsight Graphics activities such as GPU Trace on an application"),
    _nsight("ngfx-capture", "Capture an application into an Nsight Graphics capture"),
    _nsight("ngfx-replay", "Replay an Nsight Graphics capture and report its metadata and performance"),
    _nsight("ngfx-mcp", "Nsight Graphics' own MCP server", linux=False,
            mcp={"arguments": ["--profile", "native", "--transport", "stdio"], "http_endpoint": "http://127.0.0.1:7661/mcp"}),
    _apple("gpucapture", "Capture the Metal work of a running process"),
    _apple("gpudebug", "Inspect a Metal GPU trace"),
    _apple("metalperftrace", "Collect and summarise Metal performance over time"),
    _STREAMLINE,
    NativeProgram("adb", "android", "Talk to Android devices, including the Perfetto tracing service on them",
                  MappingProxyType({target: HostProgram(("adb",)) for target in _ANDROID_HOSTS}),
                  "https://developer.android.com/tools/adb", version_arguments=("version",), bundled="adb"),
)})


class ProgramUnavailable(CoreError):
    def __init__(self, program: NativeProgram, message: str) -> None:
        super().__init__(code="native_tool_unavailable", message=message, category="capability", details={
            "tool": program.name, "vendor": program.vendor, "override": program.override, "documentation": program.documentation})


def known(name: str) -> NativeProgram:
    try:
        return PROGRAMS[name]
    except KeyError:
        raise CoreError(code="native_tool_unknown", category="validation", message=f"Unknown native tool: {name}",
                        details={"tool": name, "known_tools": sorted(PROGRAMS)}) from None


def _installed(pattern: str) -> Path | None:
    """The last match of a glob whose first component is an environment variable naming a directory."""
    variable, _, relative = pattern.partition("}/")
    root = os.environ.get(variable.lstrip("{"), "")
    matches = sorted(Path(root).glob(relative)) if root and Path(root).is_dir() else []
    return matches[-1] if matches else None


def locate(name: str) -> Located:
    program = known(name)
    override = os.environ.get(program.override, "").strip()
    if program.bundled:
        try:
            return Located(resolve_host_tool(program.bundled), "explicit" if override else "bundled")
        except HostToolUnavailableError as exc:
            raise ProgramUnavailable(program, str(exc)) from exc
    if override:
        path = Path(override).expanduser()
        if not path.is_absolute() or not path.is_file():
            raise ProgramUnavailable(program, f"{program.override} must be the absolute path of the {name} executable: {override}")
        return Located(path, "explicit")
    target = host.host_target()
    here = program.hosts.get(target)
    if here is None:
        raise ProgramUnavailable(program, f"{name} does not run on {target}; it needs {' or '.join(sorted(program.hosts))}")
    for executable in here.executables:
        found = shutil.which(executable)
        if found:
            return Located(Path(found), "path")
    for pattern in here.installed:
        installed = _installed(pattern)
        if installed is not None:
            return Located(installed, "installed")
    raise ProgramUnavailable(program, f"{name} is not on PATH or in its usual installation directory; install it or set {program.override}")


def _version(program: NativeProgram, path: Path) -> str:
    if not program.version_arguments:
        return ""
    try:
        completed = process.run_tool([str(path), *program.version_arguments], capture_output=True, text=True, encoding="utf-8",
                                     errors="replace", timeout=_VERSION_TIMEOUT_S, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    lines = [line.strip() for line in completed.stdout.splitlines() if line.strip()]
    return lines[0] if completed.returncode == 0 and lines else ""


def describe(name: str) -> Dict[str, object]:
    """One program on this host. A version the program was not asked for, or did not tell, is empty."""
    program = known(name)
    entry: Dict[str, object] = {"tool": name, "vendor": program.vendor, "purpose": program.purpose, "available": False, "path": "",
                                "source": "", "version": "", "reason": "", "override": program.override,
                                "documentation": program.documentation}
    try:
        located = locate(name)
    except ProgramUnavailable as exc:
        entry["reason"] = str(exc)
    else:
        entry.update(available=True, path=str(located.path), source=located.source, version=_version(program, located.path))
        if program.mcp:
            entry["mcp"] = {"command": str(located.path), **program.mcp}
    return entry


def describe_all() -> List[Dict[str, object]]:
    return [describe(name) for name in PROGRAMS]
