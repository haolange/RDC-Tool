"""The SDK against a fake daemon: errors, client-side validation, attribute resolution, cancel and experiments."""

from __future__ import annotations

import inspect
import signal
import threading

import pytest

from gpu_tool import sdk
from gpu_tool.core.catalog import OPERATION_INDEX
from gpu_tool.core.contracts import canonical_error, canonical_success
from gpu_tool.daemon.client import DaemonStartLockTimeout
from gpu_tool.sdk import client as sdk_client

SESSION = "session-1"


class FakeDaemon:
    """Just enough replay state to replace and revert shaders."""

    def __init__(self) -> None:
        self.sent: list[tuple[str, dict]] = []
        self.transports: set[str] = set()
        self.event_id = 10
        self.replacements: list[str] = []
        self.failures: dict[str, tuple[str, str]] = {}
        self.hooks: dict[str, object] = {}
        self.cancelled: list[str] = []

    def execute(self, operation, args, *, transport, context, request_id, no_progress_ms, on_frame):
        self.sent.append((operation, dict(args)))
        self.transports.add(transport)
        if on_frame is not None:
            on_frame({"kind": "progress", "operation": operation})
        hook = self.hooks.get(operation)
        if hook is not None:
            hook(args, request_id)
        if operation in self.failures:
            code, category = self.failures[operation]
            return canonical_error(result_kind=operation, code=code, category=category, message=code,
                                   details={"seen": True}, transport=transport)
        data: dict = {}
        if operation == "shader.list_replacements":
            data = {"replacements": [{"replacement_id": item} for item in self.replacements]}
        elif operation == "event.get_active":
            data = {"active_event_id": self.event_id}
        elif operation == "event.set_active":
            self.event_id = args["event_id"]
        elif operation == "metric.get_frame_timing":
            data = {"conditions": {"backend": "", "device": {}, "workload": {}},
                    "measurements": [{"metric": {}, "scope": "frame", "method": "", "samples": [1.0]}]}
        elif operation == "shader.edit_and_replace":
            self.replacements.append(args["replacement_id"])
            self.event_id = args.get("event_id", self.event_id)
        elif operation == "shader.revert_replacement":
            if args["replacement_id"] not in self.replacements:
                return canonical_error(result_kind=operation, code="replacement_not_found", category="runtime",
                                       message="unknown", transport=transport)
            self.replacements.remove(args["replacement_id"])
        return canonical_success(result_kind=operation, data=data, transport=transport)

    def cancel(self, *, context, request_id):
        self.cancelled.append(request_id)
        return {"request_id": request_id, "trace_id": "t", "outcome": "cancelled", "settled_at_ms": 1}


@pytest.fixture
def daemon(monkeypatch) -> FakeDaemon:
    fake = FakeDaemon()
    monkeypatch.setattr(sdk_client, "execute_operation", fake.execute)
    monkeypatch.setattr(sdk_client, "cancel_request", fake.cancel)
    monkeypatch.setattr(sdk_client, "ensure_daemon_state", lambda context: {})
    return fake


@pytest.fixture
def gpu(daemon):
    with sdk.connect("sdk-test") as connected:
        yield connected


def _replace(experiment):
    return experiment.replace(stage="ps", source_text="void main(){}", event_id=20)


def test_a_call_returns_the_data_with_the_rest_of_the_envelope(gpu, daemon):
    result = gpu.event.get_active(session_id=SESSION)
    assert result == {"active_event_id": 10} and isinstance(result, dict)
    assert (result.operation, result.artifacts, result.projections) == ("event.get_active", [], {})
    assert result.meta["transport"] == "sdk" and daemon.transports == {"sdk"}


@pytest.mark.parametrize("category, kind", [
    ("validation", sdk.OperationValidationError), ("not_found", sdk.OperationNotFoundError),
    ("capability", sdk.OperationCapabilityError), ("runtime", sdk.OperationError), ("io", sdk.OperationError),
])
def test_a_failed_envelope_raises_by_category(gpu, daemon, category, kind):
    daemon.failures["event.get_active"] = ("some_code", category)
    with pytest.raises(sdk.OperationError) as caught:
        gpu.event.get_active(session_id=SESSION)
    error = caught.value
    assert type(error) is kind
    assert (error.operation, error.code, error.category, error.message, error.details) == (
        "event.get_active", "some_code", category, "some_code", {"seen": True})


def test_a_daemon_that_cannot_be_reached_is_an_operation_error(daemon, monkeypatch):
    def refuse(context):
        raise DaemonStartLockTimeout(context, "file_lock", 30.0, 30.0)

    monkeypatch.setattr(sdk_client, "ensure_daemon_state", refuse)
    with pytest.raises(sdk.OperationError) as caught:
        sdk.connect("busy")
    assert (caught.value.code, caught.value.category) == ("daemon_start_lock_timeout", "runtime")


@pytest.mark.parametrize("call, code", [
    (lambda gpu: gpu.event.set_active(session_id=SESSION), "validation_error"),
    (lambda gpu: gpu.event.set_active(session_id=SESSION, event_id="3"), "validation_error"),
    (lambda gpu: gpu.event.get_active(session_id=SESSION, evnt=1), "validation_error"),
    (lambda gpu: gpu.call("event.get_acitve", session_id=SESSION), "operation_not_found"),
])
def test_a_wrong_request_is_refused_before_it_is_sent(gpu, daemon, call, code):
    with pytest.raises(sdk.OperationError) as caught:
        call(gpu)
    assert caught.value.code == code and daemon.sent == []


def test_the_connection_budget_is_checked_when_connecting(daemon):
    with pytest.raises(sdk.OperationValidationError, match="no_progress_ms"):
        sdk.connect(no_progress_ms=1)


def test_the_context_comes_from_the_argument_then_the_environment(daemon, monkeypatch):
    monkeypatch.delenv("GPU_TOOL_CONTEXT", raising=False)
    assert sdk.connect().context == "default"
    monkeypatch.setenv("GPU_TOOL_CONTEXT", "shell")
    assert sdk.connect().context == "shell"
    assert sdk.connect("explicit").context == "explicit"


def test_every_operation_is_an_attribute_described_by_its_definition(gpu):
    names = []
    for namespace in {name.split(".")[0] for name in OPERATION_INDEX}:
        assert namespace in dir(gpu)
        for action in dir(getattr(gpu, namespace)):
            bound = getattr(getattr(gpu, namespace), action)
            definition = OPERATION_INDEX[f"{namespace}.{action}"]
            assert set(inspect.signature(bound).parameters) == set(definition["input_schema"].get("properties", {}))
            assert definition["description"] in bound.__doc__
            names.append(f"{namespace}.{action}")
    assert sorted(names) == sorted(OPERATION_INDEX) == sorted(gpu.operations())
    assert gpu.operations("event") == [name for name in OPERATION_INDEX if name.startswith("event.")]
    signature = inspect.signature(gpu.event.set_active)
    assert all(item.default is inspect.Parameter.empty for item in signature.parameters.values())
    assert gpu.describe("event.set_active")["name"] == "event.set_active"


def test_an_unknown_name_says_what_is_close(gpu):
    with pytest.raises(AttributeError, match="did you mean shader"):
        gpu.shadr
    with pytest.raises(AttributeError, match="get_source"):
        gpu.shader.get_sourc
    with pytest.raises(sdk.OperationNotFoundError):
        gpu.operations("shadr")
    with pytest.raises(sdk.OperationNotFoundError):
        gpu.describe("shader.nothing")


def test_progress_frames_reach_the_callback_and_its_failure_cancels(daemon):
    frames: list = []
    sdk.connect(on_progress=frames.append).event.get_active(session_id=SESSION)
    assert frames == [{"kind": "progress", "operation": "event.get_active"}]

    def broken(frame):
        raise KeyError("callback")

    with pytest.raises(KeyError, match="callback"):
        sdk.connect(on_progress=broken).event.get_active(session_id=SESSION)
    assert len(daemon.cancelled) == 1


def test_a_started_call_can_be_awaited_and_cancelled(gpu, daemon):
    entered, release = threading.Event(), threading.Event()

    def block(args, request_id):
        entered.set()
        release.wait(5)

    daemon.hooks["event.get_active"] = block
    pending = gpu.start("event.get_active", session_id=SESSION)
    assert entered.wait(5) and not pending.done()
    with pytest.raises(TimeoutError):
        pending.result(timeout=0.05)
    assert pending.cancel()["outcome"] == "cancelled" and daemon.cancelled == [pending.request_id]
    release.set()
    assert pending.result(5) == {"active_event_id": 10} and pending.done()


def test_ctrl_c_during_a_call_cancels_the_request_and_re_raises(gpu, daemon, monkeypatch):
    release = threading.Event()

    def interrupt(args, request_id):
        signal.raise_signal(signal.SIGINT)
        release.wait(5)

    def cancel(*, context, request_id):
        release.set()
        return daemon.cancel(context=context, request_id=request_id)

    daemon.hooks["event.get_active"] = interrupt
    monkeypatch.setattr(sdk_client, "cancel_request", cancel)
    with pytest.raises(KeyboardInterrupt):
        gpu.event.get_active(session_id=SESSION)
    assert len(daemon.cancelled) == 1


def test_closing_cancels_what_is_still_running_and_refuses_more(daemon, monkeypatch):
    release = threading.Event()
    daemon.hooks["event.get_active"] = lambda args, request_id: release.wait(5)

    def cancel(*, context, request_id):
        release.set()
        return daemon.cancel(context=context, request_id=request_id)

    monkeypatch.setattr(sdk_client, "cancel_request", cancel)
    with sdk.connect() as gpu:
        pending = gpu.start("event.get_active", session_id=SESSION)
    assert pending.done()
    with pytest.raises(RuntimeError, match="closed"):
        gpu.start("event.get_active", session_id=SESSION)


def test_an_experiment_restores_shaders_and_event(gpu, daemon):
    with gpu.experiment(SESSION) as experiment:
        _replace(experiment)
        assert daemon.replacements and daemon.event_id == 20
        experiment.restore()
        assert daemon.replacements == [] and daemon.event_id == 10
        experiment.restore()
        _replace(experiment)
    assert daemon.replacements == [] and daemon.event_id == 10
    sent = len(daemon.sent)
    experiment.restore()
    assert len(daemon.sent) == sent
    with pytest.raises(RuntimeError):
        _replace(experiment)


@pytest.mark.parametrize("failure", [ZeroDivisionError("measure"), KeyboardInterrupt()])
def test_an_experiment_restores_when_the_block_raises(gpu, daemon, failure):
    with pytest.raises(type(failure)):
        with gpu.experiment(SESSION) as experiment:
            _replace(experiment)
            raise failure
    assert daemon.replacements == [] and daemon.event_id == 10


def test_a_replacement_whose_reply_was_lost_is_still_reverted(gpu, daemon):
    def applied_then_lost(args, request_id):
        daemon.replacements.append(args["replacement_id"])
        daemon.failures["shader.edit_and_replace"] = ("daemon_unresponsive", "runtime")

    daemon.hooks["shader.edit_and_replace"] = applied_then_lost
    with pytest.raises(sdk.OperationError, match="daemon_unresponsive"):
        with gpu.experiment(SESSION) as experiment:
            _replace(experiment)
    assert daemon.replacements == []


def test_ctrl_c_during_the_rollback_waits_for_it_to_finish(gpu, daemon):
    daemon.hooks["shader.revert_replacement"] = lambda args, request_id: signal.raise_signal(signal.SIGINT)
    with pytest.raises(KeyboardInterrupt):
        with gpu.experiment(SESSION) as experiment:
            _replace(experiment)
            _replace(experiment)
    assert daemon.replacements == [] and daemon.event_id == 10
    assert signal.getsignal(signal.SIGINT) is signal.default_int_handler


def test_a_measured_experiment_compares_each_change_with_both_ends(gpu, daemon):
    states: list[int] = []

    def measure():
        states.append(len(daemon.replacements))
        return gpu.metric.get_frame_timing(session_id=SESSION)

    with gpu.experiment(SESSION, measure=measure) as experiment:
        _replace(experiment)
        experiment.measure()
        _replace(experiment)
        experiment.measure()
    assert states == [0, 1, 2, 0] and len(experiment.comparisons) == 2
    compared = [args for operation, args in daemon.sent if operation == "metric.compare"]
    assert [sorted(args) for args in compared] == [["baseline", "candidate", "restored"]] * 2
    with pytest.raises(RuntimeError, match="measure"):
        with gpu.experiment(SESSION) as unmeasured:
            unmeasured.measure()


def test_an_experiment_refuses_a_session_that_already_has_replacements(gpu, daemon):
    daemon.replacements.append("someone-else")
    with pytest.raises(sdk.OperationValidationError) as caught:
        with gpu.experiment(SESSION):
            pytest.fail("entered")
    assert caught.value.details["replacement_ids"] == ["someone-else"] and daemon.replacements == ["someone-else"]


@pytest.mark.parametrize("broken", ["shader.revert_replacement", "event.set_active", "shader.list_replacements",
                                    "foreign_replacement"])
@pytest.mark.parametrize("block_fails", [False, True])
def test_an_unproven_rollback_is_reported(gpu, daemon, broken, block_fails):
    with pytest.raises(sdk.ExperimentNotRestored) as caught:
        with gpu.experiment(SESSION) as experiment:
            _replace(experiment)
            if broken == "foreign_replacement":
                daemon.replacements.append("made-outside-the-experiment")
            else:
                daemon.failures[broken] = ("broken", "runtime")
            if block_fails:
                raise ZeroDivisionError("measure")
    assert caught.value.session_id == SESSION and caught.value.details["original_event_id"] == 10
    original = caught.value.__cause__
    assert isinstance(original, ZeroDivisionError) if block_fails else original is None
