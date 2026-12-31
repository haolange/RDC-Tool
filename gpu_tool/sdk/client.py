"""The SDK's handle on one daemon context: synchronous calls, cancellable calls and discovery."""

from __future__ import annotations

import os
import threading
from typing import Any, Callable, Dict, List, Optional

from gpu_tool import timeout_policy
from gpu_tool.context_snapshot import normalize_context_id
from gpu_tool.core.catalog import OPERATION_INDEX, describe_operation, validate_operation_arguments
from gpu_tool.core.contracts import canonical_exception
from gpu_tool.daemon.client import cancel_request, ensure_daemon_state, execute_operation, new_request_id
from gpu_tool.sdk.errors import OperationError, OperationNotFoundError, OperationValidationError, operation_error
from gpu_tool.sdk.experiment import Experiment
from gpu_tool.sdk.interrupts import interrupts_deferred
from gpu_tool.sdk.namespaces import NAMESPACES, Namespace, unknown_name

ProgressCallback = Callable[[Dict[str, Any]], None]

# How often a cancel is repeated while the daemon has not yet seen the request.
_CANCEL_RETRY_S = 0.05
# Waits are sliced so that Ctrl-C reaches the waiting thread on every host.
_WAIT_SLICE_S = 0.1


class Result(dict):
    """The ``data`` of a successful operation, with the rest of its envelope as attributes."""

    def __init__(self, envelope: Dict[str, Any]) -> None:
        super().__init__(envelope["data"])
        self.operation: str = envelope["result_kind"]
        self.artifacts: List[Dict[str, Any]] = envelope["artifacts"]
        self.meta: Dict[str, Any] = envelope["meta"]
        self.projections: Dict[str, Any] = envelope["projections"]


class PendingCall:
    """One request running on a thread of the client that started it."""

    def __init__(self, gpu: "GpuTool", operation: str, arguments: Dict[str, Any]) -> None:
        self.request_id = new_request_id()
        self._gpu = gpu
        self._operation = operation
        self._arguments = arguments
        self._done = threading.Event()
        self._cancel_requested = threading.Event()
        self._result: Optional[Result] = None
        self._error: Optional[BaseException] = None
        self._thread = threading.Thread(target=self._run, name=f"gpu-tool-sdk-{self.request_id}", daemon=True)

    def done(self) -> bool:
        return self._done.is_set()

    def result(self, timeout: Optional[float] = None) -> Result:
        """Wait for the outcome. ``TimeoutError`` leaves the request running."""
        remaining = timeout
        while not self._done.wait(_WAIT_SLICE_S if remaining is None else min(_WAIT_SLICE_S, max(0.0, remaining))):
            if remaining is not None:
                remaining -= _WAIT_SLICE_S
                if remaining <= 0:
                    raise TimeoutError(f"{self._operation} ({self.request_id}) is still running")
        if self._error is not None:
            raise self._error
        assert self._result is not None
        return self._result

    def cancel(self) -> Dict[str, Any]:
        """Cancel through the daemon and return its receipt; ``outcome`` says how the request ended."""
        self._cancel_requested.set()
        while True:
            try:
                receipt = cancel_request(context=self._gpu.context, request_id=self.request_id)
            except Exception as exc:  # noqa: BLE001
                raise self._gpu._failure("daemon.cancel", exc) from exc
            # `not_found` while the thread still runs: the request has not reached the daemon yet.
            if receipt["outcome"] != "not_found" or self._done.wait(_CANCEL_RETRY_S):
                return receipt

    def _run(self) -> None:
        try:
            self._result = self._execute()
        except BaseException as exc:  # noqa: BLE001 - handed to whoever asks for the result
            self._error = exc
        finally:
            self._done.set()
            self._gpu._pending.discard(self)

    def _execute(self) -> Result:
        callback_errors: List[BaseException] = []

        def on_frame(frame: Dict[str, Any]) -> None:
            try:
                self._gpu._on_progress(frame)  # type: ignore[misc]
            except BaseException as exc:
                callback_errors.append(exc)
                raise

        if self._cancel_requested.is_set():
            raise OperationError(self._operation, "operation_cancelled", "runtime",
                                 f"{self._operation} was cancelled before it was sent",
                                 {"request_id": self.request_id, "outcome": "not_started"})
        try:
            envelope = execute_operation(
                self._operation, self._arguments, transport="sdk", context=self._gpu.context,
                request_id=self.request_id, no_progress_ms=self._gpu._no_progress_ms,
                on_frame=None if self._gpu._on_progress is None else on_frame)
        except Exception as exc:
            if callback_errors:
                # The callback broke the wait, not the request: do not leave it running unobserved.
                try:
                    cancel_request(context=self._gpu.context, request_id=self.request_id)
                except Exception as cancel_error:  # noqa: BLE001
                    exc.add_note(f"cancel of {self.request_id} failed: {cancel_error}")
                raise
            raise self._gpu._failure(self._operation, exc) from exc
        if not envelope["ok"]:
            raise operation_error(self._operation, envelope["error"])
        return Result(envelope)


class GpuTool:
    """Operations of one daemon context. The daemon and its state are shared with the CLI."""

    def __init__(self, context: str, *, on_progress: Optional[ProgressCallback], no_progress_ms: Optional[int]) -> None:
        self.context = context
        self._on_progress = on_progress
        self._no_progress_ms = no_progress_ms
        self._pending: set[PendingCall] = set()
        self._namespaces: Dict[str, Namespace] = {}
        self._closed = False

    def call(self, operation: str, /, **arguments: Any) -> Result:
        """Run one operation and return its data; a failure raises ``OperationError``.

        Ctrl-C while waiting cancels the request and re-raises once the daemon
        has said how the request ended.
        """
        pending = self._prepare(operation, arguments)
        try:
            self._launch(pending)
            return pending.result()
        except KeyboardInterrupt as interrupt:
            if pending._thread.ident is not None and not pending.done():
                try:
                    pending.cancel()
                except OperationError as exc:
                    interrupt.add_note(f"cancel of {pending.request_id} failed: {exc}")
            raise

    def start(self, operation: str, /, **arguments: Any) -> PendingCall:
        """Send one operation without waiting for it."""
        pending = self._prepare(operation, arguments)
        self._launch(pending)
        return pending

    def _prepare(self, operation: str, arguments: Dict[str, Any]) -> PendingCall:
        """Check a request completely before anything of it is sent."""
        if self._closed:
            raise RuntimeError("this GpuTool is closed")
        if operation not in OPERATION_INDEX:
            raise OperationNotFoundError(operation, "operation_not_found", "not_found",
                                         unknown_name("gpu", "operation", operation, list(OPERATION_INDEX)))
        try:
            validate_operation_arguments(operation, arguments)
        except ValueError as exc:
            raise OperationValidationError(operation, "validation_error", "validation", str(exc)) from exc
        return PendingCall(self, operation, arguments)

    def _launch(self, pending: PendingCall) -> None:
        # Interrupted halfway, a request could be running with nobody left to cancel it.
        with interrupts_deferred():
            self._pending.add(pending)
            pending._thread.start()

    def experiment(self, session_id: str, *, measure: Optional[Callable[[], Result]] = None) -> Experiment:
        """A context manager for one shader replacement experiment that always puts the session back.

        ``measure`` runs one ``metric`` operation on the session and returns its result.
        """
        return Experiment(self, session_id, measure)

    def operations(self, namespace: Optional[str] = None) -> List[str]:
        """The names of all operations, or of one namespace's."""
        if namespace is None:
            return list(OPERATION_INDEX)
        if namespace not in NAMESPACES:
            raise OperationNotFoundError(namespace, "operation_not_found", "not_found",
                                         unknown_name("gpu", "namespace", namespace, list(NAMESPACES)))
        return [f"{namespace}.{action}" for action in NAMESPACES[namespace]]

    def describe(self, operation: str) -> Dict[str, Any]:
        """One operation's definition: description, input schema, prerequisites and result."""
        try:
            return describe_operation(operation)
        except ValueError as exc:
            raise OperationNotFoundError(operation, "operation_not_found", "not_found", str(exc)) from exc

    def close(self) -> None:
        """Cancel the requests this client still runs. The daemon and the context stay as they are."""
        self._closed = True
        for pending in list(self._pending):
            pending.cancel()
            pending._thread.join()

    def _failure(self, operation: str, exc: Exception) -> OperationError:
        return operation_error(operation, canonical_exception(operation, exc, transport="sdk")["error"])

    def __enter__(self) -> "GpuTool":
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.close()

    def __getattr__(self, name: str) -> Namespace:
        if name.startswith("_"):
            raise AttributeError(name)
        if name not in NAMESPACES:
            raise AttributeError(unknown_name("gpu", "namespace", name, list(NAMESPACES)))
        return self._namespaces.setdefault(name, Namespace(self.call, name))

    def __dir__(self) -> List[str]:
        return [*(name for name in super().__dir__() if not name.startswith("_")), *NAMESPACES]


def connect(context: Optional[str] = None, *, on_progress: Optional[ProgressCallback] = None,
            no_progress_ms: Optional[int] = None) -> GpuTool:
    """Connect to a context's daemon, starting it if needed.

    ``context`` defaults to ``GPU_TOOL_CONTEXT``, else ``default``. ``on_progress``
    receives the daemon's progress, native-call and heartbeat frames, on the
    thread that runs the request. ``no_progress_ms`` is the budget of every call.
    """
    operation = "gpu_tool.sdk.connect"
    try:
        timeout_policy.validate_no_progress_ms(no_progress_ms)
    except timeout_policy.NoProgressBudgetError as exc:
        raise OperationValidationError(operation, exc.code, exc.category, str(exc), exc.details) from exc
    chosen = normalize_context_id(os.environ.get("GPU_TOOL_CONTEXT") if context is None else context)
    gpu = GpuTool(chosen, on_progress=on_progress, no_progress_ms=no_progress_ms)
    try:
        ensure_daemon_state(chosen)
    except Exception as exc:
        raise gpu._failure(operation, exc) from exc
    return gpu
