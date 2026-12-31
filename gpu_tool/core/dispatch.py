"""Execute one operation: context bookkeeping, routing and the canonical result envelope."""

from __future__ import annotations

import asyncio
import time
from typing import Any, Dict, Optional

from gpu_tool import progress, runtime_process_identity
from gpu_tool.context_snapshot import normalize_context_id
from gpu_tool.core import artifact_index, context_store, envelope, oplog, routing, worker_state
from gpu_tool.core.artifact_publisher import ArtifactPublisher
from gpu_tool.core.catalog import OPERATION_INDEX
from gpu_tool.core.contracts import canonical_error, canonical_success, collect_artifact_candidates
from gpu_tool.core.worker_runtime import WorkerRuntime
from gpu_tool.errors import InternalToolError, map_exception
from gpu_tool.progress import ProgressReporter, ProgressSink

_publisher = ArtifactPublisher()
# Set by the envelope itself; an operation's meta cannot override them.
_ENVELOPE_META = frozenset({"trace_id", "transport", "duration_ms"})


async def dispatch_operation(
    runtime: WorkerRuntime,
    operation: str,
    args: Optional[Dict[str, Any]] = None,
    *,
    transport: str = "core",
    remote: bool = False,
    context_id: Optional[str] = None,
    progress_sink: Optional[ProgressSink] = None,
    trace_id: Optional[str] = None,
) -> Dict[str, Any]:
    await runtime.startup()
    call_args = dict(args or {})
    chosen_context_id = normalize_context_id(context_id or call_args.get("context_id") or worker_state.current_context_id())
    ctx = worker_state.ExecutionContext(transport=transport, remote=remote, metadata={"context_id": chosen_context_id})
    if trace_id:
        ctx.trace_id = str(trace_id)
    ctx.progress_reporter = ProgressReporter(trace_id=ctx.trace_id, operation=operation, sink=progress_sink)
    worker_state.logger.info("op.start transport=%s remote=%s op=%s trace_id=%s arg_keys=%s",
                             transport, remote, operation, ctx.trace_id, ",".join(sorted(call_args)) or "-")
    context_token = worker_state.CURRENT_CONTEXT_ID.set(chosen_context_id)
    progress_token = progress._CURRENT_PROGRESS_REPORTER.set(ctx.progress_reporter)
    context_store.refresh(chosen_context_id)
    scope = runtime.scope(operation, call_args, chosen_context_id)
    try:
        oplog.record_operation_start(chosen_context_id, trace_id=ctx.trace_id, operation=operation,
                                     transport=transport, args=call_args)
        try:
            context_store.sync_config(chosen_context_id)
            await scope.prepare()
            payload = await _execute(runtime, operation, call_args, ctx)
            _record_results(operation, call_args, payload, chosen_context_id)
        except Exception as exc:  # noqa: BLE001
            payload = _failed(operation, exc, ctx)
        await scope.settle(payload)
        oplog.record_operation_finish(chosen_context_id, trace_id=ctx.trace_id, payload=payload)
        meta = payload.setdefault("meta", {})
        meta["process_identity"] = runtime_process_identity.runtime_process_identity()
        worker_state.logger.info("op.done transport=%s op=%s trace_id=%s ok=%s duration_ms=%s", transport, operation,
                                 str(meta.get("trace_id") or ctx.trace_id), bool(payload.get("ok")), meta.get("duration_ms"))
        return payload
    except asyncio.CancelledError:
        # The operation history records the cancellation; the request owner
        # reports it as operation_cancelled.
        oplog.record_operation_finish(chosen_context_id, trace_id=ctx.trace_id, payload=canonical_error(
            result_kind=str(operation), code="operation_cancelled", category="runtime",
            message=f"{operation} was cancelled", trace_id=ctx.trace_id, transport=ctx.transport))
        raise
    finally:
        scope.close()
        progress._CURRENT_PROGRESS_REPORTER.reset(progress_token)
        worker_state.CURRENT_CONTEXT_ID.reset(context_token)


def _record_results(operation: str, args: Dict[str, Any], payload: Dict[str, Any], context_id: str) -> None:
    """Remember what an operation wrote and looked at, for artifact ownership and the context snapshot."""
    if payload.get("ok") and "artifact_write" in OPERATION_INDEX.get(operation, {}).get("effects", ()):
        data = payload.get("data") if isinstance(payload.get("data"), dict) else {}
        session_id = str(data.get("session_id") or args.get("session_id") or "")
        if session_id and session_id not in context_store.context_state(context_id).get("sessions", {}):
            session_id = ""
        if worker_state.artifact_store is not None:
            artifact_index.record_outputs(data, store_root=worker_state.artifact_store.root,
                                          context_id=context_id, session_id=session_id)
    artifacts = payload.get("artifacts")
    if isinstance(artifacts, list):
        context_store.append_artifacts(artifacts, operation, context_id=context_id)
    if payload.get("ok"):
        context_store.sync_focus(operation, args, context_id=context_id)


def _failed(operation: str, exc: Exception, ctx: worker_state.ExecutionContext, *, duration_ms: int = 0) -> Dict[str, Any]:
    core_exc = map_exception(exc)
    worker_state.logger.debug("Operation failed for %s: %s", operation, core_exc)
    return canonical_error(result_kind=str(operation), code=core_exc.code, category=core_exc.category,
                           message=core_exc.message, details=core_exc.details, trace_id=ctx.trace_id,
                           transport=ctx.transport, duration_ms=duration_ms)


async def _execute(runtime: WorkerRuntime, operation: str, args: Dict[str, Any],
                   ctx: worker_state.ExecutionContext) -> Dict[str, Any]:
    start = time.perf_counter()
    try:
        normalized = await _normalize(operation, await routing.route(runtime, operation, dict(args)), ctx)
    except Exception as exc:  # noqa: BLE001
        return _failed(operation, exc, ctx, duration_ms=int((time.perf_counter() - start) * 1000))
    meta = normalized.setdefault("meta", {})
    meta.setdefault("trace_id", ctx.trace_id)
    meta.setdefault("transport", ctx.transport)
    meta.setdefault("duration_ms", int((time.perf_counter() - start) * 1000))
    return normalized


async def _normalize(operation: str, outcome: Any, ctx: worker_state.ExecutionContext) -> Dict[str, Any]:
    if isinstance(outcome, envelope.Success):
        return canonical_success(
            result_kind=operation,
            data=outcome.data,
            artifacts=await _publisher.publish_candidates(collect_artifact_candidates(outcome.data)),
            projections=outcome.projections,
            meta={key: value for key, value in outcome.meta.items() if key not in _ENVELOPE_META},
            trace_id=ctx.trace_id,
            transport=ctx.transport,
        )
    if isinstance(outcome, envelope.Failure):
        return canonical_error(
            result_kind=operation,
            code=outcome.code,
            category=outcome.category,
            message=outcome.message,
            details=outcome.details,
            trace_id=ctx.trace_id,
            transport=ctx.transport,
        )
    raise InternalToolError(f"{operation} returned {type(outcome).__name__} instead of an operation outcome")
