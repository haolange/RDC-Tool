"""Runtime path helpers for the standalone gpu-tool distribution."""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass
from pathlib import Path
from types import MappingProxyType
from typing import Mapping

from gpu_tool.platform import host as platform_host


@dataclass(frozen=True)
class HostLayout:
    """Where one host's runtime lives inside an installation (paths are relative)."""

    runtime_dir: str
    native_library: str
    binding_module: str
    python: Mapping[str, str]  # bundled interpreter role -> path; roles in PYTHON_DIRECTORIES are directories
    launcher: str
    host_tools: Mapping[str, str]
    host_tool_files: tuple[str, ...]
    counter_libraries: Mapping[str, str]  # vendor counter library RenderDoc loads -> its file or directory

    @property
    def has_renderdoc(self) -> bool:
        """A host without a RenderDoc build declares an empty native library and binding."""
        return bool(self.native_library)


PYTHON_DIRECTORIES = frozenset({"stdlib", "site_packages", "extension_modules"})

# python-build-standalone, the bundled interpreter of the Linux and macOS layouts.
_STANDALONE_PYTHON: Mapping[str, str] = MappingProxyType({
    "executable": "python/bin/python3.14",
    "path_config": "python/lib/python3.14/site-packages/gpu_tool_root.pth",
    "stdlib": "python/lib/python3.14",
    "site_packages": "python/lib/python3.14/site-packages",
    "extension_modules": "python/lib/python3.14/lib-dynload",
})

HOST_LAYOUTS: Mapping[str, HostLayout] = MappingProxyType({
    "windows-x64": HostLayout(
        runtime_dir="binaries/windows/x64",
        native_library="renderdoc.dll",
        binding_module="pymodules/renderdoc.pyd",
        python=MappingProxyType({
            "executable": "python/python.exe",
            "windowed_executable": "python/pythonw.exe",
            "stable_abi_library": "python/python3.dll",
            "runtime_library": "python/python314.dll",
            "path_config": "python/python314._pth",
            "stdlib": "python/Lib",
            "site_packages": "python/Lib/site-packages",
            "extension_modules": "python/DLLs",
        }),
        launcher="bin/gpu-tool.cmd",
        host_tools=MappingProxyType({"adb": "adb/adb.exe", "spirv_as": "spirv-tools/spirv-as.exe",
                                     "spirv_dis": "spirv-tools/spirv-dis.exe", "dxc": "dxc/dxc.exe",
                                     "dxcompiler": "dxc/dxcompiler.dll"}),
        host_tool_files=("adb/AdbWinApi.dll", "adb/AdbWinUsbApi.dll", "adb/NOTICE.txt", "adb/source.properties",
                         "spirv-tools/LICENSE.txt", "spirv-tools/SPIRV-Headers-LICENSE.txt", "dxc/LICENSE-LLVM.txt"),
        # RenderDoc looks for NvPerf beside the running executable and for GPUPerfAPI in its own plugin directories.
        counter_libraries=MappingProxyType({"nvperf": "python/plugins/nv/nvperf_grfx_host.dll",
                                            "gpuperfapi": "plugins/amd/counters"}),
    ),
    "linux-x64": HostLayout(
        runtime_dir="binaries/linux/x64",
        # The binding's RUNPATH ($ORIGIN/../lib/) resolves this path, so the library loads as the
        # binding's dependency and RenderDoc initialises in replay mode, not as a capture hook.
        native_library="lib/librenderdoc.so",
        binding_module="pymodules/renderdoc.so",
        python=_STANDALONE_PYTHON,
        launcher="bin/gpu-tool",
        host_tools=MappingProxyType({"adb": "adb/adb", "spirv_as": "spirv-tools/spirv-as",
                                     "spirv_dis": "spirv-tools/spirv-dis"}),
        host_tool_files=("adb/NOTICE.txt", "adb/source.properties", "spirv-tools/LICENSE.txt",
                         "spirv-tools/SPIRV-Headers-LICENSE.txt"),
        counter_libraries=MappingProxyType({"nvperf": "python/bin/plugins/nv/libnvperf_grfx_host.so",
                                            "gpuperfapi": "share/renderdoc/plugins/amd/counters"}),
    ),
    # RenderDoc has no macOS build, so there is no native library, binding or counter library here.
    "darwin-arm64": HostLayout(
        runtime_dir="binaries/darwin/arm64",
        native_library="",
        binding_module="",
        python=_STANDALONE_PYTHON,
        launcher="bin/gpu-tool",
        host_tools=MappingProxyType({"adb": "adb/adb"}),
        host_tool_files=("adb/NOTICE.txt", "adb/source.properties"),
        counter_libraries=MappingProxyType({}),
    ),
})


class UnsupportedHost(RuntimeError):
    code = "unsupported_host"

    def __init__(self, target: str) -> None:
        super().__init__(f"gpu-tool has no runtime layout for host {target}; supported: {', '.join(HOST_LAYOUTS)}")
        self.target = target


def tools_root() -> Path:
    """The installation root: the directory that contains the gpu_tool package."""
    return Path(__file__).resolve().parents[1]


def host_layout(target: str | None = None) -> HostLayout:
    chosen = target or platform_host.host_target()
    try:
        return HOST_LAYOUTS[chosen]
    except KeyError:
        raise UnsupportedHost(chosen) from None


def renderdoc_unsupported_reason() -> str:
    """Why this host can never load RenderDoc; empty when its layout includes it."""
    if host_layout().has_renderdoc:
        return ""
    return f"RenderDoc is not available for {platform_host.host_target()}: it has no build for this host."


def binaries_root() -> Path:
    """This host's runtime directory: native library, binding, bundled Python and tools."""
    return tools_root() / host_layout().runtime_dir


def pymodules_dir() -> Path:
    return binaries_root() / "pymodules"


def native_library_path() -> Path:
    return binaries_root() / host_layout().native_library


def binding_module_path() -> Path:
    return binaries_root() / host_layout().binding_module


def native_library_name() -> str:
    return Path(host_layout().native_library).name


def binding_module_name() -> str:
    return Path(host_layout().binding_module).name


def child_python_argv(module: str, *args: str) -> list[str]:
    """Run `module` in a Python child; -P keeps the working directory from shadowing this installation."""
    return [sys.executable, "-P", "-m", module, *args]


def child_python_env(base: Mapping[str, str]) -> dict[str, str]:
    """Environment for a Python child that must import this installation's gpu_tool first."""
    env = dict(base)
    env.pop("PYTHONHOME", None)
    inherited = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = os.pathsep.join([str(tools_root()), *([inherited] if inherited else [])])
    return env


def android_binaries_root() -> Path:
    """Directory containing packaged Android `RenderDocCmd` APKs."""
    return tools_root() / "binaries" / "android"


def intermediate_root() -> Path:
    override = os.environ.get("GPU_TOOL_INTERMEDIATE_ROOT", "").strip()
    return Path(override).expanduser().resolve() if override else tools_root() / "intermediate"


def runtime_root() -> Path:
    return intermediate_root() / "runtime"


def cli_runtime_dir() -> Path:
    return runtime_root() / "gpu_tool_cli"


def worker_state_dir() -> Path:
    return runtime_root() / "worker-state"


def artifacts_dir() -> Path:
    return intermediate_root() / "artifacts"


def pytest_dir() -> Path:
    return intermediate_root() / "pytest"


def logs_dir() -> Path:
    return intermediate_root() / "logs"


def ensure_runtime_dirs() -> None:
    for path in (
        intermediate_root(),
        runtime_root(),
        cli_runtime_dir(),
        worker_state_dir(),
        artifacts_dir(),
        pytest_dir(),
        logs_dir(),
    ):
        path.mkdir(parents=True, exist_ok=True)
