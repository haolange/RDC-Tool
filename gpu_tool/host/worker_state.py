"""The state and log files of one context's workers."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, Optional

from gpu_tool.context_snapshot import context_file_token, normalize_context_id
from gpu_tool.daemon_state import load_json_with_status
from gpu_tool.io_utils import atomic_write_json
from gpu_tool.platform.process import ProcessIdentity
from gpu_tool.runtime_paths import worker_state_dir


def _file(prefix: str, worker: str, context: Optional[str], suffix: str) -> Path:
    ctx = normalize_context_id(context)
    token = "" if ctx == "default" else f"_{context_file_token(ctx)}"
    return worker_state_dir() / f"{prefix}_{worker}{token}{suffix}"


def worker_state_path(worker: str, context: Optional[str] = "default") -> Path:
    return _file("worker_state", worker, context, ".json")


def worker_log_path(worker: str, context: Optional[str] = "default") -> Path:
    """The worker's stderr: fatal-signal and no-progress stack dumps land here."""
    return _file("worker", worker, context, ".log")


def recorded_worker(worker: str, context: Optional[str] = "default") -> ProcessIdentity:
    """The process recorded for this worker; pid 0 when none is, RuntimeError when the record cannot be trusted."""
    ctx = normalize_context_id(context)
    status, record = load_json_with_status(worker_state_path(worker, ctx))
    if status == "missing":
        return ProcessIdentity(0)
    if (status != "ok" or record.get("context_id") != ctx or type(record.get("pid")) is not int
            or record["pid"] <= 0 or not isinstance(record.get("birth", ""), str)):
        raise RuntimeError("Worker identity record is invalid; preserve it for recovery")
    return ProcessIdentity(record["pid"], record.get("birth", ""))


def save_worker_state(worker: str, payload: Dict[str, Any], context: Optional[str] = "default") -> None:
    path = worker_state_path(worker, context)
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write_json(path, dict(payload))


def clear_worker_state(worker: str, context: Optional[str] = "default") -> None:
    try:
        worker_state_path(worker, context).unlink(missing_ok=True)
    except Exception:
        pass
