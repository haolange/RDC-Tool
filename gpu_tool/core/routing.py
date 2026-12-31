"""Validate an operation's arguments and prerequisites, then hand it to the worker's namespace module."""

from __future__ import annotations

from typing import Any, Dict

from gpu_tool.core import context_store, envelope
from gpu_tool.core.catalog import OPERATION_INDEX, validate_operation_arguments
from gpu_tool.core.worker_runtime import WorkerRuntime
from gpu_tool.errors import NotFoundError


def _when_applies(args: Dict[str, Any], when: str) -> bool:
    if not when:
        return True
    if when == "options.remote_id_present":
        options = args.get("options")
        return isinstance(options, dict) and str(options.get("remote_id") or "").strip() != ""
    return False


def _has_prerequisite(runtime: WorkerRuntime, requirement: str, args: Dict[str, Any]) -> bool:
    snapshot = context_store.snapshot()
    recorded = snapshot.get("runtime", {})
    if requirement == "capture_file_id":
        return bool(str(args.get("capture_file_id") or recorded.get("capture_file_id") or "").strip())
    if requirement == "session_id":
        return bool(str(args.get("session_id") or recorded.get("session_id") or "").strip())
    if requirement == "remote_id":
        if str(args.get("remote_id") or "").strip():
            return True
        options = args.get("options")
        if isinstance(options, dict) and str(options.get("remote_id") or "").strip():
            return True
        return bool(str(snapshot.get("remote", {}).get("remote_id") or "").strip())
    if requirement == "active_event_id":
        return int(args.get("event_id") or recorded.get("active_event_id") or 0) > 0
    if requirement.startswith("capability."):
        return runtime.has_capability(requirement.removeprefix("capability."))
    return True


def _unmet_prerequisite(runtime: WorkerRuntime, operation: str, args: Dict[str, Any]) -> envelope.Failure | None:
    for item in OPERATION_INDEX[operation].get("prerequisites", []):
        requirement = str(item.get("requires") or "").strip()
        # This global listing supports omission of session_id despite the frozen
        # catalog's unconditional prerequisite. Explicit IDs are checked by the operation.
        if operation == "artifact.list" and requirement == "session_id":
            continue
        if (not requirement or not _when_applies(args, str(item.get("when") or "").strip())
                or _has_prerequisite(runtime, requirement, args)):
            continue
        return envelope.failure(
            f"{operation} requires {requirement} before execution",
            code=f"missing_prerequisite_{requirement.replace('.', '_')}",
            details={
                "prerequisite": requirement,
                "via_tools": [str(name).strip() for name in item.get("via_tools", []) if str(name).strip()],
                "reason": str(item.get("reason") or "").strip(),
                "tool_name": operation,
            },
        )
    return None


async def route(runtime: WorkerRuntime, operation: str, args: Dict[str, Any]) -> envelope.Outcome:
    if operation not in OPERATION_INDEX:
        raise NotFoundError(f"Unsupported operation: {operation}")
    try:
        validate_operation_arguments(operation, args)
    except ValueError as exc:
        return envelope.failure(str(exc), code="validation_error", category="validation")
    unmet = _unmet_prerequisite(runtime, operation, args)
    if unmet is not None:
        return unmet
    return await runtime.run(operation, dict(args))
