"""Linux primitives behind the platform contracts, over procfs."""

from __future__ import annotations

from functools import cache
from pathlib import Path

from gpu_tool.platform import _posix
from gpu_tool.platform._posix import (  # noqa: F401 - part of this backend's primitives
    assemble_and_validate_dxil, join_arguments, launcher_argv, popen_options, prepare_loader, raw_command_line, try_lock, unlock,
)


def loaded_library_path(file_name: str) -> Path | None:
    paths = set()
    for line in Path("/proc/self/maps").read_text(encoding="utf-8", errors="replace").splitlines():
        fields = line.split(None, 5)
        if len(fields) == 6 and Path(fields[5]).name == file_name:
            paths.add(Path(fields[5]).resolve())
    return _posix.single_library(file_name, paths)


_PROC = Path("/proc")


@cache
def _boot_id() -> str:
    return (_PROC / "sys/kernel/random/boot_id").read_text(encoding="ascii").strip()


def _stat_fields(pid: int) -> list[str] | None:
    """The /proc stat fields after the command name, or ``None`` once the process is gone."""
    try:
        stat = (_PROC / str(pid) / "stat").read_text(encoding="utf-8", errors="replace")
    except (FileNotFoundError, ProcessLookupError):
        # ESRCH: the process was reaped between open and read. It is gone, not unreadable.
        return None
    return stat[stat.rindex(")") + 2:].split()


def process_birth(pid: int) -> str | None:
    if not (_PROC / "self/stat").is_file():
        raise OSError("process birth requires /proc")
    fields = _stat_fields(pid)
    if fields is None or fields[0] in {"Z", "X"}:
        return None
    return f"linux-start-ticks:{_boot_id()}:{fields[19]}"


def _children(pid: int, session: int) -> list[tuple[int, str]]:
    found = []
    for entry in _PROC.iterdir():
        if not entry.name.isdigit():
            continue
        fields = _stat_fields(int(entry.name))
        if fields is None or fields[0] in {"Z", "X"} or fields[1] != str(pid) or fields[3] != str(session):
            continue
        found.append((int(entry.name), f"linux-start-ticks:{_boot_id()}:{fields[19]}"))
    return found


def kill_tree(pid: int) -> bool:
    return _posix.kill_tree(pid, process_birth, _children)


def memory_bytes() -> int | None:
    try:
        status = (_PROC / "self/status").read_text(encoding="ascii", errors="replace")
    except OSError:
        return None
    for line in status.splitlines():
        if line.startswith("VmRSS:"):
            return int(line.split()[1]) * 1024
    return None
