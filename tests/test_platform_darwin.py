"""The macOS primitives against a stand-in libproc; real behaviour needs the process tests on a Mac."""

from __future__ import annotations

import ctypes
import errno
import os
from pathlib import Path
from types import SimpleNamespace

import pytest

from gpu_tool.platform import host, process

pytestmark = pytest.mark.skipif(host.IS_WINDOWS, reason="the macOS primitives share the POSIX ones")

if not host.IS_WINDOWS:
    from gpu_tool.platform import _darwin


class _FakeLibSystem:
    """libproc and dyld over a table of processes, filling the structs the caller passes in."""

    def __init__(self) -> None:
        self.processes: dict[int, SimpleNamespace] = {}
        self.unreadable: set[int] = set()
        self.images: list[bytes] = []

    def add(self, pid: int, *, ppid: int = 1, status: int = 2, start: tuple[int, int] = (1700000000, 42), resident: int = 0):
        self.processes[pid] = SimpleNamespace(ppid=ppid, status=status, start=start, resident=resident)

    def proc_pidinfo(self, pid, flavor, arg, buffer, size):
        record = self.processes.get(pid)
        if pid in self.unreadable or record is None:
            ctypes.set_errno(errno.EPERM if pid in self.unreadable else errno.ESRCH)
            return 0
        info = buffer._obj
        if flavor == 3:  # PROC_PIDTBSDINFO
            info.pbi_pid, info.pbi_ppid, info.pbi_status = pid, record.ppid, record.status
            info.pbi_start_tvsec, info.pbi_start_tvusec = record.start
        else:
            assert flavor == 4  # PROC_PIDTASKINFO
            info.pti_resident_size = record.resident
        return size

    def proc_listpids(self, kind, ppid, buffer, size):
        assert kind == 6  # PROC_PPID_ONLY
        found = [pid for pid, record in self.processes.items() if record.ppid == ppid][:size // 4]
        buffer[:len(found)] = found
        return len(found) * 4

    def _dyld_image_count(self):
        return len(self.images)

    def _dyld_get_image_name(self, index):
        return self.images[index]


@pytest.fixture
def libsystem(monkeypatch):
    fake = _FakeLibSystem()
    monkeypatch.setattr(_darwin, "_libsystem", lambda: fake)
    return fake


def test_struct_layouts_match_the_proc_info_header():
    bsd, task = _darwin._ProcBsdInfo, _darwin._ProcTaskInfo
    assert ctypes.sizeof(bsd) == 136
    assert [getattr(bsd, name).offset for name in (
        "pbi_status", "pbi_ppid", "pbi_comm", "pbi_name", "pbi_nfiles", "pbi_nice", "pbi_start_tvsec", "pbi_start_tvusec",
    )] == [4, 16, 48, 64, 96, 116, 120, 128]
    assert ctypes.sizeof(task) == 96
    assert (task.pti_resident_size.offset, task.pti_policy.offset) == (8, 48)


def test_birth_is_the_start_time_and_identity_follows_the_process_contract(libsystem, monkeypatch):
    monkeypatch.setattr(process, "_os", _darwin)
    libsystem.add(100, start=(1700000000, 42))
    identity = process.identify(100)
    assert identity.birth == "darwin-start-time:1700000000.000042"
    assert process.probe(identity) is process.Liveness.ALIVE
    libsystem.add(100, start=(1700000000, 43))  # the PID was reused
    assert process.probe(identity) is process.Liveness.EXITED
    libsystem.add(100, status=5)  # SZOMB
    assert process.probe(identity) is process.Liveness.EXITED
    libsystem.unreadable.add(100)
    assert process.probe(identity) is process.Liveness.UNKNOWN
    libsystem.unreadable.clear()
    del libsystem.processes[100]
    assert process.probe(identity) is process.Liveness.EXITED


def test_a_short_answer_is_unreadable_not_exited(libsystem, monkeypatch):
    monkeypatch.setattr(libsystem, "proc_pidinfo", lambda *args: 8)
    with pytest.raises(OSError):
        _darwin.process_birth(100)


def test_children_are_the_confirmed_live_ones_of_the_same_session(libsystem, monkeypatch):
    for pid, status in ((11, 2), (12, 5), (13, 2), (14, 2)):
        libsystem.add(pid, ppid=10, status=status)
    libsystem.add(15, ppid=1)
    libsystem.unreadable.add(14)
    monkeypatch.setattr(os, "getsid", lambda pid: 999 if pid == 13 else 10)  # 13 detached itself
    assert _darwin._children(10, 10) == [(11, "darwin-start-time:1700000000.000042")]


def test_a_child_list_longer_than_the_first_buffer_is_read_whole(libsystem):
    for pid in range(1000, 1200):
        libsystem.add(pid, ppid=10)
    assert _darwin._child_pids(10) == list(range(1000, 1200))
    assert _darwin._child_pids(11) == []


def test_memory_is_the_resident_size(libsystem):
    libsystem.add(os.getpid(), resident=123 << 20)
    assert _darwin.memory_bytes() == 123 << 20
    libsystem.unreadable.add(os.getpid())
    assert _darwin.memory_bytes() is None


def test_loaded_library_is_observed_among_the_dyld_images(libsystem, tmp_path):
    libsystem.images = [b"/usr/lib/libSystem.B.dylib", os.fsencode(tmp_path / "a" / "libx.dylib")]
    assert _darwin.loaded_library_path("libx.dylib") == Path(tmp_path / "a" / "libx.dylib").resolve()
    assert _darwin.loaded_library_path("absent.dylib") is None
    libsystem.images.append(os.fsencode(tmp_path / "b" / "libx.dylib"))
    with pytest.raises(OSError, match="multiple"):
        _darwin.loaded_library_path("libx.dylib")
