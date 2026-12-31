"""Primitives every POSIX host shares; ``_linux`` and ``_darwin`` add what differs between them."""

from __future__ import annotations

import errno
import fcntl
import os
import shlex
import signal
from pathlib import Path
from typing import Any, Callable, Sequence

_LOCK_BUSY = frozenset({errno.EWOULDBLOCK, errno.EAGAIN, errno.EACCES})


def assemble_and_validate_dxil(library, source):
    raise OSError("The DXIL compiler is unavailable on this host")


def try_lock(fd: int) -> bool:
    # flock is per open file description, matching per-handle Windows locks.
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError as exc:
        if exc.errno in _LOCK_BUSY:
            return False
        raise
    return True


def unlock(fd: int) -> None:
    fcntl.flock(fd, fcntl.LOCK_UN)


def prepare_loader(native_library: Path, binding_dir: Path, report: Any) -> None:
    # The binding's RUNPATH resolves the library as its DT_NEEDED dependency. Loading the library
    # first would run RenderDoc's constructor before the binding's replay marker exists, which
    # makes it install capture hooks and crash during replay, so nothing is preloaded here.
    if not native_library.is_file():
        report.errors.append(f"missing native library: {native_library}")
        return
    if not binding_dir.is_dir():
        report.errors.append(f"missing directory: {binding_dir}")
        return
    report.prepared.append(str(native_library.resolve()))


def single_library(file_name: str, paths: set[Path]) -> Path | None:
    """The one mapped file named ``file_name`` among a process's loaded images."""
    if len(paths) > 1:
        raise OSError(f"multiple {file_name} libraries are loaded: {sorted(map(str, paths))}")
    return next(iter(paths), None)


def _signal_confirmed(pid: int, birth: str, signum: int, process_birth: Callable[[int], str | None]) -> bool:
    # Re-read the identity right before signalling: a reused PID is never signalled.
    if process_birth(pid) != birth:
        return False
    try:
        os.kill(pid, signum)
    except ProcessLookupError:
        return False
    return True


def kill_tree(pid: int, process_birth: Callable[[int], str | None],
              children: Callable[[int, int], list[tuple[int, str]]]) -> bool:
    """Kill ``pid`` and its descendants; ``children(pid, session)`` lists live children still in that session.

    A child that started its own session detached itself on purpose (an adb
    server, for example) and is not part of the tree, exactly as a process
    group kill would leave it alone.
    """
    try:
        group = os.getpgid(pid)
    except ProcessLookupError:
        return False
    if group == pid and group != os.getpgrp():
        # A detached daemon leads its own group; its worker and tools share it.
        try:
            os.killpg(group, signal.SIGKILL)
        except ProcessLookupError:
            return False
        return True
    # A process inside a shared group (the worker in its daemon's group) is
    # killed with its descendants only. Each process is stopped before its
    # children are read so the tree cannot grow, then the tree is killed
    # leaves first, every signal behind a fresh identity check.
    root_birth = process_birth(pid)
    if root_birth is None or not _signal_confirmed(pid, root_birth, signal.SIGSTOP, process_birth):
        return False
    session = os.getsid(pid)
    tree = [(pid, root_birth)]
    index = 0
    while index < len(tree):
        for child, birth in children(tree[index][0], session):
            if _signal_confirmed(child, birth, signal.SIGSTOP, process_birth):
                tree.append((child, birth))
        index += 1
    for member, birth in reversed(tree):
        _signal_confirmed(member, birth, signal.SIGKILL, process_birth)
    return True


def popen_options(profile: str) -> dict[str, Any]:
    # A detached daemon leads its own group; its worker stays in that group so
    # one killpg reaps both, matching taskkill /T on Windows.
    return {"start_new_session": True} if profile == "daemon" else {}


def raw_command_line() -> str | None:
    return None


def launcher_argv(launcher: str) -> list[str]:
    return [launcher]


def join_arguments(arguments: Sequence[str]) -> str:
    return shlex.join(arguments)
