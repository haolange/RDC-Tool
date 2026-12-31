"""session.* operations on the context record itself; they need no replay."""

from __future__ import annotations

from typing import Any, Dict

from gpu_tool import coerce, daemon_state
from gpu_tool.context_snapshot import normalize_context_id, update_user_context
from gpu_tool.core import context_store, discovery, envelope, settings, worker_state
from gpu_tool.runtime_process_identity import runtime_process_identity
from gpu_tool.runtime_state import list_context_ids


def state_fields(state: Dict[str, Any]) -> Dict[str, Any]:
    """The session records every context-level result carries."""
    return {
        "current_session_id": str(state.get("current_session_id") or ""),
        "sessions": list(state.get("sessions", {}).values()),
        "recovery": dict(state.get("recovery") or {}),
        "limits": dict(state.get("limits") or {}),
    }


def _active_operation(context_id: str) -> Dict[str, Any]:
    try:
        return dict(daemon_state.load_state(context=context_id).get("active_operation") or {})
    except Exception:
        return {}


async def dispatch(action: str, args: Dict[str, Any]) -> envelope.Outcome:
    context_id = normalize_context_id(args.get("context_id") or worker_state.current_context_id())

    if action == "get_context":
        snapshot = context_store.snapshot(context_id)
        state = context_store.sync_metrics(context_id)
        remote = dict(snapshot.get("remote") or {})
        return envelope.success(
            **snapshot,
            **state_fields(state),
            session_locator=discovery.session_locator(snapshot, state),
            active_operation=_active_operation(context_id),
            process_identity=runtime_process_identity(),
            recent_operations=list(state.get("recent_operations") or []),
            remote_capability_matrix={},
            remote_context_locality=str(remote.get("context_locality") or "strict"),
            remote_handle_origin_context=str(remote.get("origin_context_id") or ""),
            remote_handle_reuse_policy=str(remote.get("reuse_policy") or "must_reconnect"),
        )

    if action == "create_context":
        requested_context = normalize_context_id(args["new_context_id"])
        context_store.ensure_capacity(requested_context)
        state = context_store.store_state(context_store.context_state(requested_context), requested_context)
        return envelope.success(**context_store.sync_snapshot_from_state(requested_context), **state_fields(state))

    if action == "list_contexts":
        context_ids = sorted({normalize_context_id(item) for item in list_context_ids()} | {context_id})
        return envelope.success(context_id=context_id, contexts=[discovery.context_summary(item) for item in context_ids])

    if action == "clear_context":
        requested_context = normalize_context_id(args.get("target_context_id") or context_id)
        snapshot = context_store.reset_context(requested_context)
        return envelope.success(**snapshot, **state_fields(context_store.context_state(requested_context)))

    if action == "update_context":
        coerce._require(args, "key")
        try:
            snapshot = update_user_context(context_store.snapshot(context_id), str(args["key"] or "").strip(),
                                           args.get("value"), retention=settings.snapshot_retention())
        except ValueError as exc:
            return envelope.failure(str(exc), code="validation_error", category="validation")
        return envelope.success(**context_store.store_snapshot(snapshot, context_id))

    if action == "list_sessions":
        state = context_store.sync_metrics(context_id)
        snapshot = context_store.snapshot(context_id)
        return envelope.success(context_id=context_id, backend=str(snapshot.get("backend") or "local"), **state_fields(state))

    return envelope.failure(f"Unsupported session action: {action}", code="runtime_error")
