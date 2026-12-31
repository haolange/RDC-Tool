"""macOS primitives behind the platform contracts, over libproc and dyld.

Layouts and constants follow ``<sys/proc_info.h>``, ``<libproc.h>`` and ``<mach-o/dyld.h>``.
"""

from __future__ import annotations

import ctypes
import errno
import os
from functools import cache
from pathlib import Path
from typing import Any

from gpu_tool.platform import _posix
from gpu_tool.platform._posix import (  # noqa: F401 - part of this backend's primitives
    assemble_and_validate_dxil, join_arguments, launcher_argv, popen_options, prepare_loader, raw_command_line, try_lock, unlock,
)

_PROC_PIDTBSDINFO = 3
_PROC_PIDTASKINFO = 4
_PROC_PPID_ONLY = 6
_SZOMB = 5


class _ProcBsdInfo(ctypes.Structure):
    """``struct proc_bsdinfo``."""

    _fields_ = [
        *((name, ctypes.c_uint32) for name in (
            "pbi_flags", "pbi_status", "pbi_xstatus", "pbi_pid", "pbi_ppid", "pbi_uid", "pbi_gid", "pbi_ruid",
            "pbi_rgid", "pbi_svuid", "pbi_svgid", "rfu_1")),
        ("pbi_comm", ctypes.c_char * 16),
        ("pbi_name", ctypes.c_char * 32),
        *((name, ctypes.c_uint32) for name in ("pbi_nfiles", "pbi_pgid", "pbi_pjobc", "e_tdev", "e_tpgid")),
        ("pbi_nice", ctypes.c_int32),
        ("pbi_start_tvsec", ctypes.c_uint64),
        ("pbi_start_tvusec", ctypes.c_uint64),
    ]


class _ProcTaskInfo(ctypes.Structure):
    """``struct proc_taskinfo``."""

    _fields_ = [
        *((name, ctypes.c_uint64) for name in (
            "pti_virtual_size", "pti_resident_size", "pti_total_user", "pti_total_system", "pti_threads_user",
            "pti_threads_system")),
        *((name, ctypes.c_int32) for name in (
            "pti_policy", "pti_faults", "pti_pageins", "pti_cow_faults", "pti_messages_sent", "pti_messages_received",
            "pti_syscalls_mach", "pti_syscalls_unix", "pti_csw", "pti_threadnum", "pti_numrunning", "pti_priority")),
    ]


@cache
def _libsystem() -> Any:
    library = ctypes.CDLL("/usr/lib/libSystem.B.dylib", use_errno=True)
    library.proc_pidinfo.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_uint64, ctypes.c_void_p, ctypes.c_int]
    library.proc_pidinfo.restype = ctypes.c_int
    library.proc_listpids.argtypes = [ctypes.c_uint32, ctypes.c_uint32, ctypes.c_void_p, ctypes.c_int]
    library.proc_listpids.restype = ctypes.c_int
    library._dyld_image_count.argtypes = []
    library._dyld_image_count.restype = ctypes.c_uint32
    library._dyld_get_image_name.argtypes = [ctypes.c_uint32]
    library._dyld_get_image_name.restype = ctypes.c_char_p
    return library


def _pid_info(pid: int, flavor: int, info: ctypes.Structure) -> bool:
    """Fill ``info``; ``False`` once the process is gone (libproc reports a zombie as gone too)."""
    ctypes.set_errno(0)
    written = _libsystem().proc_pidinfo(pid, flavor, 0, ctypes.byref(info), ctypes.sizeof(info))
    if written == ctypes.sizeof(info):
        return True
    error = ctypes.get_errno()
    if error == errno.ESRCH:
        return False
    raise OSError(error, f"proc_pidinfo could not read process {pid}")


def _live_bsd_info(pid: int) -> _ProcBsdInfo | None:
    info = _ProcBsdInfo()
    if not _pid_info(pid, _PROC_PIDTBSDINFO, info) or info.pbi_status == _SZOMB:
        return None
    return info


def _birth(info: _ProcBsdInfo) -> str:
    return f"darwin-start-time:{info.pbi_start_tvsec}.{info.pbi_start_tvusec:06d}"


def process_birth(pid: int) -> str | None:
    info = _live_bsd_info(pid)
    return None if info is None else _birth(info)


def _child_pids(pid: int) -> list[int]:
    capacity = 64
    while True:
        buffer = (ctypes.c_int * capacity)()
        ctypes.set_errno(0)
        # proc_listpids returns bytes used; a full buffer may have cut the list short.
        used = _libsystem().proc_listpids(_PROC_PPID_ONLY, pid, buffer, ctypes.sizeof(buffer))
        if used <= 0 and ctypes.get_errno():
            raise OSError(ctypes.get_errno(), f"proc_listpids could not list the children of {pid}")
        count = used // ctypes.sizeof(ctypes.c_int)
        if count < capacity:
            return [child for child in buffer[:count] if child > 0]
        capacity *= 2


def _children(pid: int, session: int) -> list[tuple[int, str]]:
    found = []
    for child in _child_pids(pid):
        try:
            info = _live_bsd_info(child)
            if info is None or info.pbi_ppid != pid or os.getsid(child) != session:
                continue
        except OSError:
            continue  # exited meanwhile, or unreadable: an unconfirmed identity is never signalled
        found.append((child, _birth(info)))
    return found


def kill_tree(pid: int) -> bool:
    return _posix.kill_tree(pid, process_birth, _children)


def memory_bytes() -> int | None:
    info = _ProcTaskInfo()
    try:
        if not _pid_info(os.getpid(), _PROC_PIDTASKINFO, info):
            return None
    except OSError:
        return None
    return int(info.pti_resident_size)


def loaded_library_path(file_name: str) -> Path | None:
    library = _libsystem()
    paths = set()
    for index in range(library._dyld_image_count()):
        name = library._dyld_get_image_name(index)
        if name and Path(os.fsdecode(name)).name == file_name:
            paths.add(Path(os.fsdecode(name)).resolve())
    return _posix.single_library(file_name, paths)
