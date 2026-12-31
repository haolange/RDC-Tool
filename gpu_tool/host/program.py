"""Run programs that are not part of GPU Tool: bounded with output in files, or on the caller's own console."""

from __future__ import annotations

import os
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from types import TracebackType
from typing import IO, List, Mapping, Sequence

from gpu_tool import progress
from gpu_tool.errors import CoreError
from gpu_tool.platform import process

_POLL_S = 0.1
# A program inside its own time limit counts as progress, however long it stays silent.
_REPORT_INTERVAL_S = 5.0
_EXIT_GRACE_S = 5.0


@dataclass(frozen=True)
class ProgramResult:
    command: List[str]
    exit_code: int
    duration_s: float
    stdout_path: Path
    stderr_path: Path


def read_tail(path: Path, limit: int) -> tuple[str, bool]:
    """The end of a text file, and whether earlier text was left out."""
    size = path.stat().st_size
    with path.open("rb") as stream:
        stream.seek(max(0, size - limit))
        return stream.read(limit).decode("utf-8", errors="replace"), size > limit


class Program:
    """One running external program. Leaving the ``with`` block ends it with everything it started, if it still runs.

    What a program that ended by itself left running, such as adb's server or a launched application, is its own decision.
    """

    def __init__(self, command: Sequence[str], *, name: str, output_dir: Path, timeout_s: float,
                 cwd: Path | None = None, env: Mapping[str, str] | None = None, stdin_path: Path | None = None) -> None:
        self.command = [str(item) for item in command]
        self.name = name
        self.timeout_s = timeout_s
        self.stdout_path = output_dir / f"{name}.stdout.txt"
        self.stderr_path = output_dir / f"{name}.stderr.txt"
        output_dir.mkdir(parents=True, exist_ok=True)
        self._started = time.monotonic()
        with self.stdout_path.open("wb") as stdout, self.stderr_path.open("wb") as stderr, open(stdin_path or os.devnull, "rb") as stdin:
            self._child = self._spawn(stdin, stdout, stderr, cwd or output_dir, env)
        self._reported = self._started

    def _spawn(self, stdin: IO[bytes], stdout: IO[bytes], stderr: IO[bytes], cwd: Path, env: Mapping[str, str] | None) -> subprocess.Popen:
        try:
            child = process.start_tool(self.command, stdin=stdin, stdout=stdout, stderr=stderr, cwd=str(cwd),
                                       env=None if env is None else dict(env))
        except OSError as exc:
            raise CoreError(code="external_tool_not_started", category="runtime", message=f"{self.name} could not be started: {exc}",
                            details={"tool": self.name, "command": self.command}) from exc
        try:
            self._identity = process.identify(child.pid)
        except ProcessLookupError:
            self._identity = process.ProcessIdentity(child.pid)  # Already gone; there is nothing left to stop.
        return child

    def __enter__(self) -> Program:
        return self

    def __exit__(self, kind: type[BaseException] | None, error: BaseException | None, traceback: TracebackType | None) -> None:
        self.stop()

    @property
    def elapsed_s(self) -> float:
        return time.monotonic() - self._started

    def running(self) -> bool:
        """Whether the program still runs. Enforces the time limit and cancellation, and reports progress."""
        if self._child.poll() is not None:
            return False
        if progress.cancel_requested():
            raise self._stopped("external_tool_cancelled", f"{self.name} was stopped because its request was cancelled")
        if self.elapsed_s > self.timeout_s:
            raise self._stopped("external_tool_timeout", f"{self.name} did not finish within {self.timeout_s:g} s and was stopped")
        if time.monotonic() - self._reported > _REPORT_INTERVAL_S:
            self._reported = time.monotonic()
            reporter = progress.current_reporter()
            if reporter is not None:
                reporter.emit("external_tool", f"{self.name} is running",
                              details={"tool": self.name, "elapsed_s": round(self.elapsed_s, 1), "timeout_s": self.timeout_s})
        return True

    def _stopped(self, code: str, message: str) -> CoreError:
        self.stop()
        return CoreError(code=code, category="runtime", message=message, details=self.output_details())

    def output_details(self) -> dict[str, object]:
        """What a failed run leaves for diagnosis."""
        return {"tool": self.name, "command": self.command, "exit_code": self._child.poll(), "duration_s": round(self.elapsed_s, 3),
                "stdout_tail": read_tail(self.stdout_path, 4096)[0], "stderr_tail": read_tail(self.stderr_path, 4096)[0],
                "stdout_path": str(self.stdout_path), "stderr_path": str(self.stderr_path)}

    def wait(self) -> ProgramResult:
        while self.running():
            time.sleep(_POLL_S)
        return ProgramResult(self.command, int(self._child.returncode), self.elapsed_s, self.stdout_path, self.stderr_path)

    def stop(self) -> None:
        """End the program and everything it started, if it still runs."""
        if self._child.poll() is None:
            process.kill_tree(self._identity)
            try:
                self._child.wait(_EXIT_GRACE_S)
            except subprocess.TimeoutExpired as exc:
                raise CoreError(code="external_tool_not_stopped", category="runtime",
                                message=f"{self.name} (pid {self._child.pid}) did not exit after it was killed",
                                details={"tool": self.name, "pid": self._child.pid}) from exc


def run(command: Sequence[str], *, name: str, output_dir: Path, timeout_s: float, cwd: Path | None = None,
        env: Mapping[str, str] | None = None) -> ProgramResult:
    """Run to completion. Blocking: async callers enter through ``native_calls.offload``."""
    with Program(command, name=name, output_dir=output_dir, timeout_s=timeout_s, cwd=cwd, env=env) as program:
        return program.wait()


def run_checked(command: Sequence[str], *, name: str, output_dir: Path, timeout_s: float, cwd: Path | None = None,
                env: Mapping[str, str] | None = None) -> ProgramResult:
    """Run to completion and treat a non-zero exit status as failure."""
    with Program(command, name=name, output_dir=output_dir, timeout_s=timeout_s, cwd=cwd, env=env) as program:
        result = program.wait()
        if result.exit_code != 0:
            raise CoreError(code="external_tool_failed", category="runtime", message=f"{name} exited with status {result.exit_code}",
                            details=program.output_details())
        return result


def run_foreground(command: Sequence[str]) -> int:
    """Hand this console to the program and return its exit status."""
    try:
        child = subprocess.Popen([str(item) for item in command])
    except OSError as exc:
        raise CoreError(code="external_tool_not_started", category="runtime", message=f"{command[0]} could not be started: {exc}",
                        details={"command": list(command)}) from exc
    while True:
        try:
            return child.wait()
        except KeyboardInterrupt:
            continue  # The console delivered Ctrl-C to the program as well; it decides how to end.
