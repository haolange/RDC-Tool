"""system.* operations about the worker, its context records and the catalog."""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Dict, List

from gpu_tool import coerce
from gpu_tool.core import context_store, discovery, envelope, settings, worker_state
from gpu_tool.runtime_state import read_runtime_logs


def artifact_dir_check() -> Dict[str, Any]:
    artifact_dir = Path(settings.serialize()["artifact_dir"])
    try:
        artifact_dir.mkdir(parents=True, exist_ok=True)
        probe = artifact_dir / ".healthcheck.tmp"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink(missing_ok=True)
    except Exception as exc:
        return {"name": "artifact_dir_writable", "ok": False, "detail": str(exc)}
    return {"name": "artifact_dir_writable", "ok": True}


def health_outcome(checks: List[Dict[str, Any]]) -> envelope.Outcome:
    if not all(bool(item.get("ok")) for item in checks):
        return envelope.failure("healthcheck failed", code="runtime_error", details={"checks": checks})
    return envelope.success(checks=checks)


async def dispatch(action: str, args: Dict[str, Any]) -> envelope.Outcome:
    if action == "set_config":
        coerce._require(args, "config")
        cfg = coerce._as_dict(args.get("config"))
        return envelope.success(applied=context_store.update_config(cfg))

    if action == "get_config":
        return envelope.success(config=settings.serialize())

    if action == "set_log_level":
        level = str(args.get("level", "info")).upper()
        logging.getLogger().setLevel(level)
        context_store.update_config({"log_level": level})
        return envelope.success()

    if action == "get_logs":
        since_ms = args.get("since_ms")
        level_min = str(args.get("level_min", "")).lower().strip()
        max_lines = coerce._as_int(args.get("max_lines"), 500)
        levels = ["trace", "debug", "info", "warn", "warning", "error"]
        if level_min and level_min in levels:
            cutoff = levels.index("warning" if level_min == "warn" else level_min)
        else:
            cutoff = 0
        out: List[Dict[str, Any]] = []
        log_records = read_runtime_logs(worker_state.current_context_id(), since_ms=coerce._as_int(since_ms) if since_ms is not None else None, max_lines=max_lines * 4)
        if not log_records:
            log_records = list(worker_state.logs)
        for item in log_records:
            if since_ms is not None and int(item.get("ts_ms", 0)) < int(since_ms):
                continue
            lv = str(item.get("level", "info")).lower()
            lv = "warning" if lv == "warn" else lv
            idx = levels.index(lv) if lv in levels else 0
            if idx < cutoff:
                continue
            out.append(item)
        return envelope.success(logs=out[-max_lines:])

    if action == "get_operation_history":
        state = context_store.context_state(worker_state.current_context_id())
        max_items = coerce._as_int(args.get("max_items"), 32)
        since_ms = coerce._as_int(args.get("since_ms"), 0)
        operation_name = str(args.get("operation") or "").strip().lower()
        status_filter = str(args.get("status") or "").strip().lower()
        items = []
        for entry in state.get("recent_operations", []):
            if not isinstance(entry, dict):
                continue
            if since_ms and int(entry.get("updated_at_ms") or 0) < since_ms:
                continue
            if operation_name and operation_name not in str(entry.get("operation") or "").lower():
                continue
            if status_filter and status_filter != str(entry.get("status") or "").lower():
                continue
            items.append(entry)
        return envelope.success(context_id=worker_state.current_context_id(), operations=items[:max_items])

    if action == "get_runtime_metrics":
        return envelope.success(**discovery.runtime_metrics(worker_state.current_context_id()))

    if action == "list_tools":
        detail_level = str(args.get("detail_level") or "summary").strip().lower() or "summary"
        tools = discovery.filter_tool_profiles(
            query=str(args.get("query") or ""),
            namespace=str(args.get("namespace") or ""),
            group=str(args.get("group") or ""),
            capability=str(args.get("capability") or ""),
            role=str(args.get("role") or ""),
            intent=str(args.get("intent") or ""),
            mutates_state=(
                bool(args.get("mutates_state"))
                if args.get("mutates_state") is not None
                else None
            ),
            detail_level="full" if detail_level == "full" else "summary",
        )
        return envelope.success(tool_count=len(tools), tools=tools)

    if action == "get_tool_graph":
        return envelope.success(
            **discovery.tool_graph(
                query=str(args.get("query") or ""),
                namespace=str(args.get("namespace") or ""),
                capability=str(args.get("capability") or ""),
                role=str(args.get("role") or ""),
                intent=str(args.get("intent") or ""),
            )
        )

    if action == "healthcheck":
        return health_outcome([artifact_dir_check()])

    return envelope.failure(f"Unsupported system action: {action}", code="runtime_error")
