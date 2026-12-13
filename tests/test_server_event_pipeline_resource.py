from __future__ import annotations

import asyncio
import hashlib
import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest

from rdc_tool.context_snapshot import clear_context_snapshot
from rdc_tool.core import pipeline_service as pipeline_module
from rdc_tool.core.errors import CoreError
from rdc_tool.models import ShaderStage
from rdc_tool.runtime import artifact_payloads, context_records, dispatch, envelope, live_state, preview_sync, renderdoc_api, replay_access, shader_values, texture_export, texture_naming, truth_matrix, visual_target
from rdc_tool.runtime.operations import capture as capture_ops
from rdc_tool.runtime.operations import event as event_ops
from rdc_tool.runtime.operations import export as export_ops
from rdc_tool.runtime.operations import macro as macro_ops
from rdc_tool.runtime.operations import pipeline as pipeline_ops
from rdc_tool.runtime.operations import resource as resource_ops
from rdc_tool.runtime.operations import shader as shader_ops
from rdc_tool.runtime.operations import texture as texture_ops
from rdc_tool.runtime.operations import vfs as vfs_ops


def _execute_routed(operation, args):
    """Run an operation through the real catalog router and envelope, without the process wrapper."""
    return dispatch._execute(operation, args, live_state.ExecutionContext())


class _FakeActionFlags:
    Drawcall = 1
    Draw = 1
    Dispatch = 2
    MeshDispatch = 4
    DispatchRay = 8
    SetMarker = 16
    PushMarker = 32
    PopMarker = 64
    Copy = 128
    Resolve = 256
    Clear = 512
    Present = 1024
    PassBoundary = 2048


class _FakeShaderStage:
    Vertex = "vs"
    Hull = "hs"
    Domain = "ds"
    Geometry = "gs"
    Pixel = "ps"
    Compute = "cs"
    Mesh = "ms"
    Amplification = "as"


class _FakeAction:
    def __init__(
        self,
        event_id: int,
        *,
        name: str = "",
        flags: int = 0,
        children: list[_FakeAction] | None = None,
        outputs: list[str] | None = None,
    ) -> None:
        self.eventId = event_id
        self.customName = name or f"event_{event_id}"
        self.name = self.customName
        self.flags = flags
        self.children = list(children or [])
        self.outputs = list(outputs or [])
        self.numIndices = 0
        self.numInstances = 1


class _FakeUsageEntry:
    def __init__(self, event_id: int, usage: str) -> None:
        self.eventId = event_id
        self.usage = usage


class _FakePipe:
    def __init__(self, event_id: int) -> None:
        self._event_id = int(event_id)

    def GetShader(self, stage: object) -> str:
        return f"shader@{self._event_id}"

    def GetShaderReflection(self, stage: object) -> SimpleNamespace:
        return SimpleNamespace(entryPoint=f"main_{self._event_id}", encoding="dxil")

    def GetVBuffers(self) -> list[object]:
        return []

    def GetIBuffer(self) -> SimpleNamespace:
        return SimpleNamespace(resourceId="", byteOffset=0, byteStride=0)


class _FakeController:
    def __init__(
        self,
        *,
        roots: list[_FakeAction],
        usage_entries: list[_FakeUsageEntry] | None = None,
        resources: list[object] | None = None,
    ) -> None:
        self._roots = list(roots)
        self._usage_entries = list(usage_entries or [])
        self._resources = list(resources or [])
        self.current_event = 0
        self.set_frame_calls: list[int] = []

    def GetRootActions(self) -> list[_FakeAction]:
        return self._roots

    def SetFrameEvent(self, event_id: int, apply: bool) -> None:
        self.current_event = int(event_id)
        self.set_frame_calls.append(int(event_id))

    def GetPipelineState(self) -> _FakePipe:
        return _FakePipe(self.current_event)

    def GetUsage(self, resource_id: object) -> list[_FakeUsageEntry]:
        return list(self._usage_entries)

    def GetTextures(self) -> list[object]:
        return list(self._resources)

    def GetBuffers(self) -> list[object]:
        return []

    def GetDescriptorStores(self) -> list[object]:
        return []

    def GetResources(self) -> list[object]:
        return []


class _FakeSnapshot:
    def __init__(self, event_id: int) -> None:
        self._event_id = int(event_id)

    def model_dump(self, mode: str = "json") -> dict[str, object]:
        return {
            "api": "Vulkan",
            "shaders": [{"stage": "ps", "resource_id": f"shader@{self._event_id}"}],
            "render_targets": [{"resource_id": f"rt@{self._event_id}"}],
            "bindings": [{"resource_id": f"bind@{self._event_id}"}],
            "topology": "trianglelist",
            "viewports": [{"index": 0, "enabled": True, "x": 0.0, "y": 0.0}],
            "blend_states": [],
            "depth_stencil": {},
            "depth_target": {"resource_id": f"depth@{self._event_id}"},
        }


class _FakeBinding:
    def __init__(self, event_id: int, binding_type: str) -> None:
        self.type = binding_type
        self._event_id = int(event_id)

    def model_dump(self, mode: str = "json") -> dict[str, object]:
        return {
            "resource_id": f"{self.type.lower()}@{self._event_id}",
            "type": self.type,
        }


class _FakePipelineService:
    def __init__(self) -> None:
        self.snapshot_calls: list[tuple[int, tuple[str, ...]]] = []
        self.binding_calls: list[int] = []
        self.binding_stages: list[object] = []

    async def snapshot_pipeline(self, session_id: str, event_id: int, session_manager: object, *, sections: list[str] | None = None) -> _FakeSnapshot:
        self.snapshot_calls.append((int(event_id), tuple(sections or [])))
        return _FakeSnapshot(event_id)

    async def get_resource_bindings(self, session_id: str, event_id: int, session_manager: object, *, stage: object = None) -> list[_FakeBinding]:
        self.binding_calls.append(int(event_id))
        self.binding_stages.append(stage)
        return [
            _FakeBinding(event_id, "SRV"),
            _FakeBinding(event_id, "UAV"),
        ]


class _FakeSessionManager:
    def __init__(self) -> None:
        self.closed_sessions: list[str] = []

    async def close_session(self, session_id: str) -> None:
        self.closed_sessions.append(str(session_id))


def _install_common_env(monkeypatch: pytest.MonkeyPatch, controller: _FakeController) -> None:
    async def _inline_offload(fn, *args, **kwargs):  # type: ignore[no-untyped-def]
        return fn(*args, **kwargs)

    async def _fake_get_controller(session_id: str) -> _FakeController:
        return controller

    fake_rd = SimpleNamespace(
        ActionFlags=_FakeActionFlags,
        ShaderStage=_FakeShaderStage,
    )
    monkeypatch.setattr(renderdoc_api, "_offload", _inline_offload)
    monkeypatch.setattr(replay_access, "_get_controller", _fake_get_controller)
    monkeypatch.setattr(renderdoc_api, "_get_rd", lambda: fake_rd)


def _seed_capture(capture_file_id: str = "capf_demo") -> None:
    live_state._runtime.captures = {
        capture_file_id: live_state.CaptureFileHandle(
            capture_file_id=capture_file_id,
            file_path="capture.rdc",
            read_only=True,
        )
    }


def _seed_session(active_event_id: int, *, session_id: str = "sess_demo", capture_file_id: str = "capf_demo") -> None:
    live_state._runtime.replays = {
        session_id: live_state.ReplayHandle(
            session_id=session_id,
            capture_file_id=capture_file_id,
            frame_index=0,
            active_event_id=active_event_id,
        )
    }
    context_records._set_context_runtime_session(
        session_id,
        capture_file_id=capture_file_id,
        backend_type="local",
        frame_index=0,
        active_event_id=active_event_id,
    )


def _poison_active_event(event_id: int) -> None:
    live_state._runtime.replays["sess_demo"].active_event_id = int(event_id)
    context_records._set_context_active_event("sess_demo", int(event_id))


@pytest.fixture(autouse=True)
def _reset_server_state() -> None:
    original_captures = dict(live_state._runtime.captures)
    original_replays = dict(live_state._runtime.replays)
    original_contexts = dict(live_state._runtime.context_snapshots)
    original_pipeline_service = live_state._pipeline_service
    original_session_manager = live_state._session_manager
    clear_context_snapshot()
    live_state._runtime.context_snapshots.clear()
    try:
        yield
    finally:
        clear_context_snapshot()
        live_state._runtime.context_snapshots.clear()
        live_state._runtime.captures = original_captures
        live_state._runtime.replays = original_replays
        live_state._runtime.context_snapshots.update(original_contexts)
        live_state._pipeline_service = original_pipeline_service
        live_state._session_manager = original_session_manager


def test_event_set_active_validates_before_mutating_state(monkeypatch: pytest.MonkeyPatch) -> None:
    controller = _FakeController(
        roots=[
            _FakeAction(101, flags=_FakeActionFlags.Drawcall),
            _FakeAction(202, flags=_FakeActionFlags.Drawcall),
        ]
    )
    _install_common_env(monkeypatch, controller)
    _seed_capture()
    _seed_session(202)
    monkeypatch.setattr(live_state._runtime, "hydrated_contexts", {live_state._runtime_context_id()})
    monkeypatch.setattr(live_state, "_runtime_bootstrapped", True)

    invalid = asyncio.run(dispatch.dispatch_operation("rd.event.set_active", {"session_id": "sess_demo", "event_id": 53}, transport="test"))
    assert invalid["ok"] is False
    assert invalid["error"]["code"] == "event_not_found"
    assert invalid["error"]["category"] == "validation"
    assert invalid["error"]["details"] == {"session_id": "sess_demo", "event_id": 53, "failure_stage": "validate_event",
                                             "previous_event_id": None, "next_event_id": 101, "last_event_id": 202,
                                             "effects_attempted": False, "context_preserved": True}
    assert controller.set_frame_calls == []
    assert live_state._runtime.replays["sess_demo"].active_event_id == 202
    assert context_records._context_snapshot()["runtime"]["active_event_id"] == 202

    valid = asyncio.run(dispatch.dispatch_operation("rd.event.set_active", {"session_id": "sess_demo", "event_id": 101}, transport="test"))
    assert valid["ok"] is True
    assert valid["data"]["active_event_id"] == 101
    assert controller.set_frame_calls == [101]
    assert live_state._runtime.replays["sess_demo"].active_event_id == 101
    assert context_records._context_snapshot()["runtime"]["active_event_id"] == 101


@pytest.mark.parametrize('action', ['get_action_details', 'get_callstack', 'get_action_tree'])
def test_missing_action_reports_preserved_replay_after_read_only_lookup(monkeypatch, action):
    controller = _FakeController(roots=[_FakeAction(101)])
    _install_common_env(monkeypatch, controller)
    _seed_capture()
    _seed_session(101)
    replay = live_state._runtime.replays['sess_demo']
    result = asyncio.run(event_ops.dispatch(action, {'session_id': 'sess_demo', 'event_id': 999}))
    assert not result.ok
    assert result.code == 'event_not_found'
    assert result.category == 'validation'
    assert result.message == ("Event not found: 999; nearest valid event before: 101, after: none; "
                              "last event in capture: 101")
    assert result.details == {'session_id': 'sess_demo', 'event_id': 999, 'failure_stage': 'validate_event',
                              'previous_event_id': 101, 'next_event_id': None, 'last_event_id': 101,
                              'effects_attempted': False, 'context_preserved': True}
    assert live_state._runtime.replays['sess_demo'] is replay
    assert replay.active_event_id == 101
    assert controller.set_frame_calls == []


def test_missing_action_does_not_claim_preservation_after_session_recovery(monkeypatch):
    controller = _FakeController(roots=[_FakeAction(101)])
    _install_common_env(monkeypatch, controller)
    monkeypatch.setattr(live_state._runtime, 'replays', {})
    result = asyncio.run(event_ops.dispatch('get_action_details', {'session_id': 'sess_demo', 'event_id': 999}))
    assert not result.ok
    assert result.category == 'runtime'
    assert not result.details.get('context_preserved')


@pytest.mark.parametrize("operation", ["set_active", "pipeline", "texture_readback"])
def test_invalid_event_proves_no_effect_before_operation(monkeypatch, operation):
    controller = _FakeController(roots=[_FakeAction(101)], resources=[SimpleNamespace(resourceId="texture")])
    _install_common_env(monkeypatch, controller)
    _seed_capture()
    _seed_session(101)
    monkeypatch.setattr(live_state, "_render_service", SimpleNamespace())
    if operation == "set_active":
        result = asyncio.run(event_ops.dispatch("set_active", {"session_id": "sess_demo", "event_id": 999}))
    elif operation == "pipeline":
        result = asyncio.run(pipeline_ops.dispatch("get_state", {"session_id": "sess_demo", "event_id": 999}))
    else:
        result = asyncio.run(texture_ops.dispatch("get_data", {
            "session_id": "sess_demo", "event_id": 999, "texture_id": "texture",
        }))
    assert isinstance(result, envelope.Failure)
    assert result.code == "event_not_found"
    assert result.category == "validation"
    assert result.details["failure_stage"] == "validate_event"
    assert result.details["effects_attempted"] is False
    assert result.details["context_preserved"] is True
    assert controller.set_frame_calls == []
    assert live_state._runtime.replays["sess_demo"].active_event_id == 101


def test_invalid_event_after_attempted_effect_has_no_preservation_proof(monkeypatch):
    controller = _FakeController(roots=[_FakeAction(101)])
    _install_common_env(monkeypatch, controller)
    _seed_capture()
    _seed_session(101)
    original = replay_access._load_action_index

    async def after_attempt(session_id, **kwargs):
        replay_access._event_effect_attempted()
        return await original(session_id, **kwargs)

    monkeypatch.setattr(replay_access, "_load_action_index", after_attempt)
    result = asyncio.run(pipeline_ops.dispatch("get_state", {"session_id": "sess_demo", "event_id": 999}))
    assert isinstance(result, envelope.Failure)
    assert result.code == "event_not_found"
    assert result.category == "runtime"
    assert "effects_attempted" not in result.details
    assert "context_preserved" not in result.details
    assert "failure_stage" not in result.details
    assert controller.set_frame_calls == []


@pytest.mark.parametrize("action", ["ls", "cat", "resolve", "tree"])
def test_vfs_missing_draw_event_is_proved_before_native_effects(monkeypatch, action):
    controller = _FakeController(roots=[_FakeAction(101)])
    _install_common_env(monkeypatch, controller)
    _seed_capture()
    _seed_session(101)

    result = asyncio.run(vfs_ops.dispatch(action, {"session_id": "sess_demo", "path": "/draws/999"}))

    assert isinstance(result, envelope.Failure)
    assert result.code == "event_not_found"
    assert result.category == "validation"
    assert result.details["failure_stage"] == "validate_event"
    assert result.details["effects_attempted"] is False
    assert result.details["context_preserved"] is True
    assert controller.set_frame_calls == []


def test_vfs_nested_effect_cannot_be_signed_as_outer_no_effect(monkeypatch):
    controller = _FakeController(roots=[_FakeAction(101)])
    _install_common_env(monkeypatch, controller)
    _seed_capture()
    _seed_session(101)
    monkeypatch.setattr(live_state._runtime, "hydrated_contexts", {live_state._runtime_context_id()})
    monkeypatch.setattr(live_state, "_runtime_bootstrapped", True)
    checked_scopes = []
    original_failure = replay_access._event_rejection_failure

    def record_scope(exc, scope, session_id):
        checked_scopes.append(scope["effects_attempted"])
        return original_failure(exc, scope, session_id)

    class FailingPipeline:
        async def snapshot_pipeline(self, **kwargs):
            raise CoreError(code="event_not_found", category="not_found", message="missing action",
                            details={"session_id": "sess_demo", "event_id": 999})

    monkeypatch.setattr(replay_access, "_event_rejection_failure", record_scope)
    monkeypatch.setattr(live_state, "_pipeline_service", FailingPipeline())
    result = asyncio.run(dispatch.dispatch_operation("rd.vfs.cat", {
        "session_id": "sess_demo", "path": "/draws/101/pipeline",
    }, transport="test"))

    assert result["ok"] is False
    assert result["error"]["code"] == "event_not_found"
    assert result["error"]["category"] == "runtime"
    assert not {"failure_stage", "effects_attempted", "context_preserved"} & result["error"]["details"].keys()
    assert controller.set_frame_calls == [101]
    assert checked_scopes == [True, True]


@pytest.mark.parametrize("mutation", ["replay", "event", "replacement", "session", "capture", "preview"])
def test_event_rejection_does_not_claim_changed_entry_snapshot(monkeypatch, mutation):
    controller = _FakeController(roots=[_FakeAction(101)])
    _install_common_env(monkeypatch, controller)
    _seed_capture()
    _seed_session(101)
    monkeypatch.setattr(live_state._runtime, "shader_replacements", {"sess_demo": []})
    monkeypatch.setattr(live_state._runtime, "previews", {
        live_state._runtime_context_id(): SimpleNamespace(bound_event_id=101, display={}),
    })
    original = replay_access._load_action_index

    async def changed(session_id, **kwargs):
        if mutation == "replay":
            live_state._runtime.replays[session_id] = live_state.ReplayHandle(
                session_id=session_id, capture_file_id="capf_demo", active_event_id=101)
        elif mutation == "event":
            live_state._runtime.replays[session_id].active_event_id = 202
        elif mutation == "replacement":
            live_state._runtime.shader_replacements[session_id].append({"replacement_id": "changed"})
        elif mutation == "session":
            context_records._context_state()["sessions"][session_id]["last_error"] = "changed"
        elif mutation == "capture":
            live_state._runtime.captures["capf_demo"].file_path = "changed.rdc"
        else:
            live_state._runtime.previews[live_state._runtime_context_id()].bound_event_id = 202
        return await original(session_id, **kwargs)

    monkeypatch.setattr(replay_access, "_load_action_index", changed)
    result = asyncio.run(pipeline_ops.dispatch("get_state", {"session_id": "sess_demo", "event_id": 999}))
    assert isinstance(result, envelope.Failure)
    assert result.code == "event_not_found"
    assert result.category == "runtime"
    assert not {"failure_stage", "effects_attempted", "context_preserved"} & result.details.keys()
    assert controller.set_frame_calls == []


def test_texture_diff_validates_both_events_before_first_read(monkeypatch):
    controller = _FakeController(roots=[_FakeAction(101)])
    _install_common_env(monkeypatch, controller)
    _seed_capture()
    _seed_session(101)
    monkeypatch.setattr(live_state, "_render_service", SimpleNamespace())
    result = asyncio.run(texture_ops.dispatch("diff", {"session_id": "sess_demo",
        "tex_a": {"texture_id": "a", "event_id": 101}, "tex_b": {"texture_id": "b", "event_id": 999}}))
    assert isinstance(result, envelope.Failure)
    assert result.code == "event_not_found"
    assert result.category == "validation"
    assert result.details["effects_attempted"] is False
    assert result.details["context_preserved"] is True
    assert controller.set_frame_calls == []


def test_pipeline_rejection_precedes_preview_and_success_syncs_after_event(monkeypatch):
    controller = _FakeController(roots=[_FakeAction(101)])
    _install_common_env(monkeypatch, controller)
    _seed_capture()
    _seed_session(101)
    monkeypatch.setattr(live_state._runtime, "hydrated_contexts", {live_state._runtime_context_id()})
    monkeypatch.setattr(live_state, "_runtime_bootstrapped", True)
    monkeypatch.setattr(live_state, "_pipeline_service", _FakePipelineService())
    monkeypatch.setattr(truth_matrix, "_pipeline_truth_metadata", lambda *_: {})
    synced = []

    async def sync(_context_id):
        synced.append(list(controller.set_frame_calls))

    monkeypatch.setattr(preview_sync, "_auto_sync_preview_if_enabled", sync)
    rejected = asyncio.run(dispatch.dispatch_operation("rd.pipeline.get_state",
        {"session_id": "sess_demo", "event_id": 999, "sections": ["topology"]}, transport="test"))
    assert rejected["error"]["category"] == "validation"
    assert rejected["error"]["details"]["effects_attempted"] is False
    assert rejected["error"]["details"]["context_preserved"] is True
    assert synced == []
    assert controller.set_frame_calls == []

    succeeded = asyncio.run(dispatch.dispatch_operation("rd.pipeline.get_state",
        {"session_id": "sess_demo", "event_id": 101, "sections": ["topology"]}, transport="test"))
    assert succeeded["ok"] is True
    assert controller.set_frame_calls == [101]
    assert synced == [[101]]


def test_invalid_screenshot_format_is_rejected_before_target_resolution(monkeypatch):
    _seed_capture()
    _seed_session(101, session_id="session")
    async def forbidden(*args, **kwargs):
        pytest.fail('format rejection must precede replay access')
    monkeypatch.setattr(visual_target, '_resolve_visual_target_for_event', forbidden)
    result = asyncio.run(export_ops.dispatch('screenshot', {'session_id': 'session', 'file_format': 'dds'}))
    assert not result.ok
    assert result.code == 'screenshot_format_unsupported'
    assert result.category == 'validation'
    assert result.details['effects_attempted'] is False
    assert result.details['context_preserved'] is True


def test_invalid_display_export_format_is_rejected_before_any_write_or_replay_access(monkeypatch, tmp_path):
    async def forbidden(*args, **kwargs):
        pytest.fail('format rejection must precede replay access')
    monkeypatch.setattr(replay_access, '_get_texture_descriptor', forbidden)
    target = tmp_path / 'output.png'
    result = asyncio.run(texture_export._export_texture_file({'session_id': 'session', 'texture_id': 'texture',
        'output_path': str(target), 'file_format': 'png,dds', 'flip_y': True}))
    assert not result.ok
    assert result.code == 'texture_export_format_unsupported'
    assert result.category == 'validation'
    assert result.details['effects_attempted'] is False
    assert result.details['context_preserved'] is True
    assert not target.exists()


def test_pixel_value_rejects_missing_event_before_replay_effects(monkeypatch: pytest.MonkeyPatch) -> None:
    controller = _FakeController(roots=[
        _FakeAction(1246, flags=_FakeActionFlags.Drawcall),
        _FakeAction(1248, flags=_FakeActionFlags.Drawcall),
    ])
    _install_common_env(monkeypatch, controller)
    _seed_capture()
    _seed_session(1248)
    live_state._render_service = SimpleNamespace()

    rejected = asyncio.run(texture_ops.dispatch("get_pixel_value", {
        "session_id": "sess_demo", "event_id": 1247,
        "texture_id": "ResourceId::208592", "x": 675, "y": 65,
    }))

    assert rejected.ok is False
    assert rejected.code == "event_not_found"
    assert rejected.category == "validation"
    assert rejected.details == {
        "session_id": "sess_demo", "event_id": 1247,
        "previous_event_id": 1246, "next_event_id": 1248, "last_event_id": 1248,
        "failure_stage": "validate_event", "effects_attempted": False,
        "context_preserved": True,
    }
    assert controller.set_frame_calls == []
    assert live_state._runtime.replays["sess_demo"].active_event_id == 1248
    assert context_records._context_snapshot()["runtime"]["active_event_id"] == 1248


def test_search_actions_filters_flags_before_result_limit(monkeypatch: pytest.MonkeyPatch) -> None:
    controller = _FakeController(
        roots=[
            _FakeAction(101, name="marker", flags=_FakeActionFlags.SetMarker),
            _FakeAction(202, name="draw", flags=_FakeActionFlags.Drawcall),
            _FakeAction(303, name="copy", flags=_FakeActionFlags.Copy),
        ]
    )
    _install_common_env(monkeypatch, controller)
    _seed_capture()
    _seed_session(101)

    included = asyncio.run(event_ops.dispatch(
        "search_actions",
        {"session_id": "sess_demo", "query": {"flags_include": ["Drawcall"]}, "max_results": 1},
    ))
    assert included.ok is True
    assert [item["event_id"] for item in included.data['matches']] == [202]

    excluded = asyncio.run(event_ops.dispatch(
        "search_actions",
        {"session_id": "sess_demo", "query": {"flags_exclude": ["Drawcall"]}, "max_results": 2},
    ))
    assert excluded.ok is True
    assert [item["event_id"] for item in excluded.data['matches']] == [101, 303]

    invalid = asyncio.run(event_ops.dispatch(
        "search_actions",
        {"session_id": "sess_demo", "query": {"flags_include": ["NotAFlag"]}, "max_results": 1},
    ))
    assert invalid.ok is False
    assert invalid.code == "validation_error"


@pytest.mark.parametrize("query", [
    {"flags_include": ["is_draw"]}, {"flags_exclude": ["NotAFlag"]},
    {"flags_include": "Drawcall"}, {"flags_exclude": [None]},
    {"flags_include": [""]}, {"event_id_min": "invalid"},
    {"event_id_max": []}, {"name_regex": "["},
])
def test_search_actions_rejects_invalid_query_before_controller(monkeypatch: pytest.MonkeyPatch, query: dict) -> None:
    controller = _FakeController(roots=[])
    _install_common_env(monkeypatch, controller)
    _seed_capture()
    _seed_session(202)
    monkeypatch.setattr(live_state._runtime, "hydrated_contexts", {live_state._runtime_context_id()})
    monkeypatch.setattr(live_state, "_runtime_bootstrapped", True)

    async def unexpected_controller(session_id: str) -> None:
        raise AssertionError("validation must precede controller acquisition")

    monkeypatch.setattr(replay_access, "_get_controller", unexpected_controller)
    rejected = asyncio.run(dispatch.dispatch_operation("rd.event.search_actions", {
        "session_id": "sess_demo", "query": query,
    }, transport="test"))
    assert rejected["ok"] is False
    assert rejected["error"]["code"] == "validation_error"
    assert rejected["error"]["category"] == "validation"
    assert rejected["error"]["details"] == {
        "session_id": "sess_demo", "failure_stage": "validate_query",
        "effects_attempted": False, "context_preserved": True,
    }
    assert controller.set_frame_calls == []
    assert live_state._runtime.replays["sess_demo"].active_event_id == 202
    assert context_records._context_snapshot()["runtime"]["active_event_id"] == 202


def test_search_actions_native_failure_does_not_claim_pre_effect_validation(monkeypatch: pytest.MonkeyPatch) -> None:
    controller = _FakeController(roots=[])
    _install_common_env(monkeypatch, controller)
    _seed_capture()
    _seed_session(202)

    def failed_roots() -> list:
        raise RuntimeError("native action read failed")

    monkeypatch.setattr(controller, "GetRootActions", failed_roots)
    rejected = asyncio.run(dispatch.dispatch_operation("rd.event.search_actions", {
        "session_id": "sess_demo", "query": {"flags_include": ["Drawcall"]},
    }, transport="test"))
    assert rejected["ok"] is False
    assert not rejected["error"].get("details", {}).get("context_preserved")
    assert "native action read failed" in rejected["error"]["message"]


def test_get_action_tree_paginates_and_bounds_nodes(monkeypatch: pytest.MonkeyPatch) -> None:
    controller = _FakeController(
        roots=[
            _FakeAction(101, name="root_a", children=[_FakeAction(111, name="child_a")]),
            _FakeAction(201, name="root_b", children=[_FakeAction(211, name="child_b")]),
            _FakeAction(301, name="root_c", children=[_FakeAction(311, name="child_c")]),
        ]
    )
    _install_common_env(monkeypatch, controller)
    _seed_capture()
    _seed_session(101)

    payload = asyncio.run(
            event_ops.dispatch(
                "get_action_tree",
                {"session_id": "sess_demo", "offset": 1, "limit": 1, "max_nodes": 2},
            )
        )

    assert payload.ok is True
    assert payload.data['pagination'] == {
        "offset": 1,
        "limit": 1,
        "max_nodes": 2,
        "returned_root_count": 1,
        "total_root_count": 3,
        "truncated": True,
        "emitted_nodes": 2,
        "visited_nodes": 2,
    }
    assert payload.data['root']["children"][0]["event_id"] == 201
    assert payload.data['root']["children"][0]["children"][0]["event_id"] == 211


def test_get_action_tree_does_not_materialize_children_past_node_budget(monkeypatch: pytest.MonkeyPatch) -> None:
    controller = _FakeController(
        roots=[
            _FakeAction(
                101,
                name="root_a",
                children=[
                    _FakeAction(111, name="child_a", children=[_FakeAction(112, name="grandchild_a")]),
                    _FakeAction(121, name="child_b"),
                ],
            ),
        ]
    )
    _install_common_env(monkeypatch, controller)
    _seed_capture()
    _seed_session(101)

    payload = asyncio.run(
            event_ops.dispatch(
                "get_action_tree",
                {"session_id": "sess_demo", "max_nodes": 2},
            )
        )

    assert payload.ok is True
    assert payload.data['pagination']["max_nodes"] == 2
    assert payload.data['pagination']["truncated"] is True
    root = payload.data['root']["children"][0]
    assert root["event_id"] == 101
    assert [child["event_id"] for child in root["children"]] == [111]
    assert root["children"][0]["children"] == []


def test_get_action_tree_supports_targeted_subtree(monkeypatch: pytest.MonkeyPatch) -> None:
    controller = _FakeController(
        roots=[
            _FakeAction(101, name="root_a", children=[_FakeAction(111, name="child_a")]),
        ]
    )
    _install_common_env(monkeypatch, controller)
    _seed_capture()
    _seed_session(101)

    payload = asyncio.run(event_ops.dispatch("get_action_tree", {"session_id": "sess_demo", "event_id": 111}))

    assert payload.ok is True
    assert payload.data['root']["children"][0]["event_id"] == 111
    assert payload.data['pagination']["total_root_count"] == 1


@pytest.mark.parametrize("shape,max_nodes,depth,reason,emitted,source_truncated", [
    ("nested", 3, 1, "upstream_pagination_truncated", 3, True),
    ("flat", 3, 1, "max_nodes_exceeded", 3, False),
    ("flat", 8, 1, "", 4, False),
    ("nested", 3, 0, "upstream_pagination_truncated", 1, True),
    ("flat", 8, 0, "", 1, False),
    ("flat", 2, 1, "max_nodes_exceeded", 2, True),
    ("flat", 0, 0, "upstream_pagination_truncated", 1, True),
])
def test_catalog_routed_vfs_draws_preserves_action_tree_pagination(
    monkeypatch, shape, max_nodes, depth, reason, emitted, source_truncated,
):

    roots = [_FakeAction(event_id, children=[_FakeAction(event_id + 1)] if shape == "nested" else [])
             for event_id in (101, 201, 301)]
    controller = _FakeController(roots=roots)
    _install_common_env(monkeypatch, controller)
    _seed_capture()
    _seed_session(101)
    calls = []

    async def routed_dispatch(operation, args, **kwargs):
        calls.append((operation, dict(args)))
        return await dispatch._execute(operation, args, live_state.ExecutionContext())

    # Only replace the process/context wrapper: both outer VFS and its nested
    # canonical action-tree query execute through the real catalog router.
    monkeypatch.setattr(dispatch, "dispatch_operation", routed_dispatch)
    source = asyncio.run(_execute_routed("rd.event.get_action_tree", {
        "session_id": "sess_demo", "max_depth": 2, "max_nodes": max(1, max_nodes),
    }))
    result = asyncio.run(_execute_routed("rd.vfs.tree", {
        "session_id": "sess_demo", "path": "/draws", "depth": depth, "max_nodes": max_nodes,
    }))
    assert source["ok"] is True
    assert result["ok"] is True
    data = result["data"]
    tree = data["tree"]
    assert tree["pagination"] == source["data"]["pagination"]
    assert tree["pagination"]["truncated"] is source_truncated
    assert tree["data"] == source["data"]["root"]
    assert len(tree["entries"]) == source["data"]["pagination"]["returned_root_count"]
    assert data["max_nodes"] == max(1, max_nodes)
    assert data["emitted_nodes"] == emitted
    assert data["truncated"] is bool(reason)
    assert data["truncation_reason"] == reason
    if depth == 0:
        assert "children" not in tree
    else:
        assert len(tree["children"]) == emitted - 1
        assert all(child["data"]["detail_deferred"] for child in tree["children"])
    assert calls == [("rd.event.get_action_tree", {
        "session_id": "sess_demo", "max_depth": 2, "max_nodes": max(1, max_nodes),
    })]
    assert controller.set_frame_calls == []
    assert live_state._runtime.replays["sess_demo"].active_event_id == 101


@pytest.mark.parametrize("action", ["ls", "cat", "resolve"])
@pytest.mark.parametrize("source_kind", ["depth", "root_page", "complete"])
def test_catalog_routed_vfs_node_readers_keep_upstream_pagination(monkeypatch, action, source_kind):

    if source_kind == "depth":
        roots = [_FakeAction(101, children=[_FakeAction(111, children=[_FakeAction(112)])])]
    else:
        roots = [_FakeAction(event_id) for event_id in range(1, 258 if source_kind == "root_page" else 4)]
    _install_common_env(monkeypatch, _FakeController(roots=roots))
    _seed_capture()
    _seed_session(101)
    calls = []

    async def routed_dispatch(operation, args, **kwargs):
        calls.append((operation, dict(args)))
        return await dispatch._execute(operation, args, live_state.ExecutionContext())

    monkeypatch.setattr(dispatch, "dispatch_operation", routed_dispatch)
    source_args = {"session_id": "sess_demo", "max_depth": 2, "max_nodes": 2000}
    source = asyncio.run(_execute_routed("rd.event.get_action_tree", source_args))
    args = {"session_id": "sess_demo", "path": "/draws"}
    if action == "ls":
        args["projection"] = {"kind": "tabular"}
    result = asyncio.run(_execute_routed(f"rd.vfs.{action}", args))
    assert source["ok"] is True and result["ok"] is True
    node = result["data"]["node"]
    assert node["pagination"] == source["data"]["pagination"]
    assert node["pagination"]["truncated"] is (source_kind != "complete")
    assert node["data"] == source["data"]["root"]
    assert len(node["entries"]) == node["pagination"]["returned_root_count"]
    assert calls == [("rd.event.get_action_tree", source_args)]
    if action == "ls":
        assert result["data"]["entries"] == node["entries"]
        assert result["projections"]["tabular"]["row_count"] == len(node["entries"])


def test_get_action_tree_tabular_projection_flattens_actions(monkeypatch: pytest.MonkeyPatch) -> None:
    controller = _FakeController(
        roots=[
            _FakeAction(
                101,
                name="root_a",
                flags=_FakeActionFlags.Drawcall,
                children=[_FakeAction(111, name="child_a", flags=_FakeActionFlags.Dispatch)],
                outputs=["ResourceId::256"],
            ),
        ]
    )
    _install_common_env(monkeypatch, controller)
    _seed_capture()
    _seed_session(101)

    payload = asyncio.run(
            event_ops.dispatch(
                "get_action_tree",
                {"session_id": "sess_demo", "projection": {"kind": "tabular", "include_tsv_text": True}},
            )
        )

    assert payload.ok is True
    tabular = payload.projections["tabular"]
    assert tabular["columns"][:4] == ["format_version", "event_id", "name", "depth"]
    assert tabular["row_count"] == 2
    assert "root_a" in tabular["tsv_text"]
    assert "child_a" in tabular["tsv_text"]


def test_ensure_event_repairs_polluted_active_event(monkeypatch: pytest.MonkeyPatch) -> None:
    controller = _FakeController(
        roots=[
            _FakeAction(101, flags=_FakeActionFlags.Drawcall),
            _FakeAction(202, flags=_FakeActionFlags.Drawcall),
        ]
    )
    _install_common_env(monkeypatch, controller)
    _seed_capture()
    _seed_session(53)

    resolved = asyncio.run(replay_access._ensure_event("sess_demo", None))
    assert resolved == 101
    assert controller.set_frame_calls == [101]
    assert live_state._runtime.replays["sess_demo"].active_event_id == 101
    assert context_records._context_snapshot()["runtime"]["active_event_id"] == 101


def test_pipeline_dispatch_uses_one_resolved_event_context(monkeypatch: pytest.MonkeyPatch) -> None:
    controller = _FakeController(
        roots=[
            _FakeAction(101, flags=_FakeActionFlags.Drawcall, outputs=["rt0"]),
            _FakeAction(202, flags=_FakeActionFlags.Drawcall, outputs=["rt1"]),
        ]
    )
    pipeline_service = _FakePipelineService()
    _install_common_env(monkeypatch, controller)
    live_state._pipeline_service = pipeline_service
    live_state._session_manager = SimpleNamespace()
    _seed_capture()
    _seed_session(53)

    state = asyncio.run(pipeline_ops.dispatch("get_state", {"session_id": "sess_demo", "detail": "summary"}))
    assert state.ok is True
    assert state.data['pipeline_state']["render_targets"][0]["resource_id"] == "rt@101"
    assert state.data['pipeline_state']["summary_status"] == "verified"
    assert state.data['pipeline_state']["binding_truth_level"] == "binding_verified"
    assert pipeline_service.snapshot_calls == [(101, ("shaders", "output_targets", "topology", "viewports_scissors"))]

    _poison_active_event(53)
    shader = asyncio.run(pipeline_ops.dispatch("get_shader", {"session_id": "sess_demo", "stage": "ps"}))
    assert shader.ok is True
    assert shader.data['shader']["shader_id"] == "shader@101"
    assert len(pipeline_service.snapshot_calls) == 1

    _poison_active_event(53)
    bindings = asyncio.run(pipeline_ops.dispatch("get_resource_bindings", {"session_id": "sess_demo", "stage": "ps"}))
    assert bindings.ok is True
    assert bindings.data['bindings'][0]["resource_id"] == "srv@101"
    assert len(pipeline_service.snapshot_calls) == 1
    assert pipeline_service.binding_calls == [101]
    assert pipeline_service.binding_stages == [ShaderStage.PS]


class _ScanSnapshot:
    def __init__(self, event_id: int, shaders: list[dict[str, str]]) -> None:
        self._event_id = int(event_id)
        self._shaders = shaders

    def model_dump(self, mode: str = "json") -> dict[str, object]:
        return {
            "event_id": self._event_id,
            "api": "Vulkan",
            "shaders": self._shaders,
            "render_targets": [{"resource_id": f"rt@{self._event_id}"}],
            "topology": "trianglelist",
        }


class _ScanPipelineService:
    """Shader arrays hold only bound stages, so the same stage sits at different indexes across events."""

    def __init__(self, layouts: dict[int, list[dict[str, str]]]) -> None:
        self._layouts = layouts
        self.snapshot_calls: list[tuple[int, tuple[str, ...]]] = []

    async def snapshot_pipeline(self, session_id: str, event_id: int, session_manager: object, *, sections: list[str] | None = None) -> _ScanSnapshot:
        self.snapshot_calls.append((int(event_id), tuple(sections or [])))
        return _ScanSnapshot(event_id, self._layouts.get(int(event_id), []))


def _install_scan_env(monkeypatch: pytest.MonkeyPatch) -> tuple[_FakeController, _ScanPipelineService]:
    controller = _FakeController(
        roots=[
            _FakeAction(101, flags=_FakeActionFlags.Drawcall),
            _FakeAction(150, flags=_FakeActionFlags.Clear),
            _FakeAction(202, flags=_FakeActionFlags.Drawcall),
            _FakeAction(303, flags=_FakeActionFlags.Drawcall),
            _FakeAction(404, flags=_FakeActionFlags.Drawcall),
        ]
    )
    vertex = {"stage": "vs", "resource_id": "vs_common"}
    pipeline_service = _ScanPipelineService({
        101: [vertex, {"stage": "ps", "resource_id": "ps_other"}],
        202: [vertex, {"stage": "gs", "resource_id": "gs_extra"}, {"stage": "ps", "resource_id": "ps_target"}],
        303: [vertex, {"stage": "ps", "resource_id": "ps_target"}],
        404: [vertex, {"stage": "ps", "resource_id": "ps_last"}],
    })
    _install_common_env(monkeypatch, controller)
    live_state._pipeline_service = pipeline_service
    live_state._session_manager = SimpleNamespace()
    _seed_capture()
    _seed_session(101)
    return controller, pipeline_service


_SCAN_ARGS = {
    "session_id": "sess_demo",
    "event_range": {"start_event_id": 100, "end_event_id": 500},
    "select": ["shaders[stage=ps].resource_id", "render_targets[0].resource_id"],
    "where": [{"path": "shaders[stage=ps].resource_id", "equals": "ps_target"}],
}


def test_scan_pipeline_state_matches_a_stage_wherever_it_sits_and_counts_missing_paths(monkeypatch: pytest.MonkeyPatch) -> None:
    _, pipeline_service = _install_scan_env(monkeypatch)

    draws = asyncio.run(macro_ops.dispatch("scan_pipeline_state", {**_SCAN_ARGS, "flags_include": ["Drawcall"]}))
    assert draws.ok is True
    assert draws.data["matches"] == [
        {"event_id": 202, "values": {"shaders[stage=ps].resource_id": "ps_target", "render_targets[0].resource_id": "rt@202"}, "missing": []},
        {"event_id": 303, "values": {"shaders[stage=ps].resource_id": "ps_target", "render_targets[0].resource_id": "rt@303"}, "missing": []},
    ]
    assert draws.data["examined_events"] == 4
    assert draws.data["unresolved_paths"] == {}
    assert (draws.data["complete"], draws.data["truncated"], draws.data["budget_exhausted"], draws.data["next_start_event_id"]) == (True, False, False, None)
    assert {sections for _, sections in pipeline_service.snapshot_calls} == {("output_targets", "shaders")}
    assert live_state._runtime.replays["sess_demo"].active_event_id == 404

    every_event = asyncio.run(macro_ops.dispatch("scan_pipeline_state", {**_SCAN_ARGS, "where": []}))
    assert [match["event_id"] for match in every_event.data["matches"]] == [101, 150, 202, 303, 404]
    assert every_event.data["matches"][1]["missing"] == ["shaders[stage=ps].resource_id"]
    assert every_event.data["unresolved_paths"] == {"shaders[stage=ps].resource_id": 1}


def test_scan_pipeline_state_reports_limit_and_budget_stops_with_a_continuation_point(monkeypatch: pytest.MonkeyPatch) -> None:
    _install_scan_env(monkeypatch)
    draws = {**_SCAN_ARGS, "flags_include": ["Drawcall"]}

    limited = asyncio.run(macro_ops.dispatch("scan_pipeline_state", {**draws, "limit": 1}))
    assert [match["event_id"] for match in limited.data["matches"]] == [202]
    assert (limited.data["complete"], limited.data["truncated"], limited.data["next_start_event_id"]) == (False, True, 303)

    resumed = asyncio.run(macro_ops.dispatch("scan_pipeline_state", {
        **draws, "event_range": {"start_event_id": 303, "end_event_id": 500}}))
    assert [match["event_id"] for match in resumed.data["matches"]] == [303]
    assert resumed.data["complete"] is True

    budgeted = asyncio.run(macro_ops.dispatch("scan_pipeline_state", {**draws, "max_events": 2}))
    assert [match["event_id"] for match in budgeted.data["matches"]] == [202]
    assert budgeted.data["examined_events"] == 2
    assert (budgeted.data["budget_exhausted"], budgeted.data["truncated"], budgeted.data["next_start_event_id"]) == (True, False, 303)


@pytest.mark.parametrize(
    "overrides",
    [
        {"select": ["not_a_pipeline_field.value"]},
        {"select": ["shaders[stage=ps"]},
        {"where": [{"path": "shaders[0]", "value": "x"}]},
        {"flags_include": ["NotAnActionFlag"]},
    ],
)
def test_scan_pipeline_state_rejects_bad_input_before_touching_the_replay(monkeypatch: pytest.MonkeyPatch, overrides: dict[str, object]) -> None:
    controller, pipeline_service = _install_scan_env(monkeypatch)

    rejected = asyncio.run(macro_ops.dispatch("scan_pipeline_state", {**_SCAN_ARGS, **overrides}))
    assert rejected.ok is False
    assert rejected.code == "validation_error"
    assert rejected.details["effects_attempted"] is False
    assert pipeline_service.snapshot_calls == []
    assert controller.set_frame_calls == []


@pytest.mark.parametrize(
    ("sections", "expected_status"),
    [(["bindings"], "verified"), (["shaders"], "degraded"), (["bindings", "shaders"], "degraded")],
)
def test_pipeline_truth_only_qualifies_requested_sections(
    monkeypatch: pytest.MonkeyPatch, sections: list[str], expected_status: str,
) -> None:
    controller = _FakeController(roots=[_FakeAction(101, flags=_FakeActionFlags.Drawcall)])
    pipeline_service = _FakePipelineService()
    _install_common_env(monkeypatch, controller)
    monkeypatch.setattr(live_state, "_pipeline_service", pipeline_service)
    monkeypatch.setattr(live_state, "_session_manager", SimpleNamespace())
    _seed_capture()
    _seed_session(101)
    monkeypatch.setattr(truth_matrix, "_session_backend_record", lambda *args, **kwargs: ("remote", {}))
    original_dump = _FakeSnapshot.model_dump

    def section_snapshot(self, mode="json"):  # type: ignore[no-untyped-def]
        snapshot = original_dump(self, mode)
        # Uncollected fields still have model defaults; a requested shader read
        # that actually returned empty must retain its degraded qualification.
        snapshot.update(shaders=[], render_targets=[])
        return snapshot

    monkeypatch.setattr(_FakeSnapshot, "model_dump", section_snapshot)
    result = asyncio.run(pipeline_ops.dispatch("get_state", {
        "session_id": "sess_demo", "event_id": 101, "sections": sections,
    }))
    state = result.data['pipeline_state']
    assert result.ok is True
    assert state["summary_status"] == expected_status
    assert state["binding_truth_level"] == f"binding_{expected_status}"
    assert ("binding_unavailable" in state["summary_degraded_reasons"]) == ("shaders" in sections)
    assert "event_bound_pipeline_state_partial" not in state["summary_degraded_reasons"]
    assert "render_targets" not in state
    assert ("shaders" in state) == ("shaders" in sections)
    assert pipeline_service.snapshot_calls == [(101, tuple(sections))]

def test_pipeline_summary_and_outputs_include_selected_visual_target(monkeypatch: pytest.MonkeyPatch) -> None:
    controller = _FakeController(
        roots=[
            _FakeAction(101, flags=_FakeActionFlags.Drawcall, outputs=[]),
        ]
    )
    pipeline_service = _FakePipelineService()
    _install_common_env(monkeypatch, controller)
    live_state._pipeline_service = pipeline_service
    live_state._session_manager = SimpleNamespace()
    _seed_capture()
    _seed_session(101)

    target_requests: list[tuple[int, dict[str, object]]] = []

    async def _fake_resolve_visual_target_for_event(session_id: str, event_id: int, *, target=None):  # type: ignore[no-untyped-def]
        target_requests.append((int(event_id), dict(target or {})))
        return (
            "ResourceId::777",
            SimpleNamespace(name="SceneColor"),
            {
                "texture_id": "ResourceId::777",
                "output_slot": None,
                "target_source": "event_binding_uav_3",
                "texture_format": "R8G8B8A8_UNORM",
            },
            {
                "summary_status": "degraded",
                "summary_degraded_reasons": ["visual_target_binding_fallback"],
                "binding_truth_level": "binding_degraded",
                "evidence_truth_level": "visual_evidence_only",
            },
        )

    monkeypatch.setattr(visual_target, "_resolve_visual_target_for_event", _fake_resolve_visual_target_for_event)

    state = asyncio.run(pipeline_ops.dispatch("get_state", {"session_id": "sess_demo", "sections": ["output_targets"]}))

    assert state.ok is True
    assert state.data['pipeline_state']["selected_visual_target"]["target_source"] == "event_binding_uav_3"
    assert state.data['pipeline_state']["export_target_available"] is True
    assert pipeline_service.snapshot_calls == [(101, ("output_targets",))]
    assert target_requests == [(101, {"semantic": "event_output"})]


def test_pipeline_render_targets_use_current_descriptor_resource(monkeypatch: pytest.MonkeyPatch) -> None:
    class _ResourceId:
        def __init__(self, value: str = "") -> None:
            self.value = value

        def __hash__(self) -> int:
            return hash(self.value)

        def __eq__(self, other: object) -> bool:
            return isinstance(other, _ResourceId) and self.value == other.value

        def __str__(self) -> str:
            return self.value

    color_id = _ResourceId("color")
    depth_id = _ResourceId("depth")
    pipe = SimpleNamespace(
        GetOutputTargets=lambda: [SimpleNamespace(resource=color_id)],
        GetDepthTarget=lambda: SimpleNamespace(resource=depth_id),
    )
    controller = SimpleNamespace(
        GetTextures=lambda: [
            SimpleNamespace(resourceId=color_id, format=SimpleNamespace(Name=lambda: "R8G8B8A8_UNORM"), width=32, height=16),
            SimpleNamespace(resourceId=depth_id, format=SimpleNamespace(Name=lambda: "D32_FLOAT"), width=32, height=16),
        ]
    )
    monkeypatch.setattr(pipeline_module, "_get_rd", lambda: SimpleNamespace(ResourceId=_ResourceId))

    colors, depth = asyncio.run(
        pipeline_module._extract_render_targets(pipe, pipeline_module.GraphicsAPI.VULKAN, controller)
    )

    assert [item.resource_id for item in colors] == ["color"]
    assert colors[0].format == "R8G8B8A8_UNORM"
    assert depth is not None and depth.resource_id == "depth" and depth.format == "D32_FLOAT"


def test_present_detection_accepts_only_present_flag(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(renderdoc_api, "_get_rd", lambda: SimpleNamespace(ActionFlags=_FakeActionFlags))

    assert visual_target._is_present_action(SimpleNamespace(flags=_FakeActionFlags.Present)) is True
    assert visual_target._is_present_action(SimpleNamespace(flags=_FakeActionFlags.Clear)) is False
    assert visual_target._is_present_action(SimpleNamespace(flags=_FakeActionFlags.PassBoundary)) is False
    assert visual_target._is_present_action(SimpleNamespace(flags=_FakeActionFlags.Clear | _FakeActionFlags.PassBoundary)) is False


def test_pipeline_get_constant_buffers_uses_collected_entries(monkeypatch: pytest.MonkeyPatch) -> None:
    controller = _FakeController(
        roots=[
            _FakeAction(101, flags=_FakeActionFlags.Drawcall),
        ]
    )
    pipeline_service = _FakePipelineService()
    _install_common_env(monkeypatch, controller)
    live_state._pipeline_service = pipeline_service
    live_state._session_manager = SimpleNamespace()
    _seed_capture()
    _seed_session(101)

    async def _fake_collect_constant_buffers(*args, **kwargs):  # type: ignore[no-untyped-def]
        return [
            {
                "stage": "PS",
                "slot": 2,
                "resource_id": "ResourceId::cb0",
                "offset": 16,
                "size": 64,
                "block_name": "Globals",
                "vars": [{"name": "Tint", "type": "float4"}],
                "contents": [{"name": "Tint", "value": {"f32v": [1.0, float("nan"), 0.0, 1.0]}}],
            }
        ]

    monkeypatch.setattr(shader_values, "_collect_constant_buffers", _fake_collect_constant_buffers)

    payload = asyncio.run(pipeline_ops.dispatch("get_constant_buffers", {"session_id": "sess_demo", "stage": "ps", "include_contents": True}))

    assert payload.ok is True
    assert payload.data['constant_buffers'][0]["slot"] == 2
    assert payload.data['constant_buffers'][0]["contents"][0]["name"] == "Tint"
    assert payload.data['constant_buffers'][0]["contents"][0]["value"]["f32v"] == [1.0, "NaN", 0.0, 1.0]


def test_pipeline_get_shader_returns_runtime_error_when_stage_is_unbound(monkeypatch: pytest.MonkeyPatch) -> None:
    class _NullShaderPipe(_FakePipe):
        def GetShader(self, stage: object) -> str:
            return "ResourceId::0"

    class _NullShaderController(_FakeController):
        def GetPipelineState(self) -> _NullShaderPipe:
            return _NullShaderPipe(self.current_event)

    controller = _NullShaderController(
        roots=[
            _FakeAction(101, flags=_FakeActionFlags.Drawcall, outputs=["rt0"]),
        ]
    )
    pipeline_service = _FakePipelineService()
    _install_common_env(monkeypatch, controller)
    monkeypatch.setattr(renderdoc_api, "_is_null_resource_id", lambda rid: str(rid) in {"", "ResourceId::0", "0"})
    live_state._pipeline_service = pipeline_service
    live_state._session_manager = SimpleNamespace()
    _seed_capture()
    _seed_session(101)

    payload = asyncio.run(pipeline_ops.dispatch("get_shader", {"session_id": "sess_demo", "stage": "ps"}))

    assert payload.ok is False
    assert payload.code == "shader_not_bound"
    assert payload.details["resolved_event_id"] == 101
    assert payload.details["stage"] == "PS"


def test_resource_usage_exposes_write_classification_and_raw_event_ids(monkeypatch: pytest.MonkeyPatch) -> None:
    controller = _FakeController(
        roots=[
            _FakeAction(101, flags=_FakeActionFlags.Drawcall),
            _FakeAction(202, flags=_FakeActionFlags.Drawcall),
        ],
        usage_entries=[
            _FakeUsageEntry(101, "PS_Resource"),
            _FakeUsageEntry(53, "CopyDst"),
            _FakeUsageEntry(1042, "unknown"),
        ],
        resources=[
            SimpleNamespace(
                resourceId="ResourceId::7",
                name="main_color",
                width=1,
                height=1,
                depth=1,
                mips=1,
                format=SimpleNamespace(Name=lambda: "R8G8B8A8_UNORM"),
            )
        ],
    )
    _install_common_env(monkeypatch, controller)
    rd = renderdoc_api._get_rd()
    rd.ResourceUsage = SimpleNamespace(PS_Resource="PS_Resource", CopyDst="CopyDst")
    _seed_capture()
    _seed_session(101)

    usage = asyncio.run(
            resource_ops.dispatch(
                "get_usage",
                {"session_id": "sess_demo", "resource_id": "ResourceId::7", "max_events": 10},
            )
        )
    assert usage.ok is True
    rows = usage.data['usage']
    assert [(r["event_id"], r["raw_event_id"], r["event_resolvable"]) for r in rows] == [(101, 101, True), (None, 53, False), (None, 1042, False)]
    assert [(r["usage_name"], r["is_read"], r["is_write"]) for r in rows] == [("PS_Resource", True, False), ("CopyDst", False, True), (None, None, None)]
    assert rows[0]["attachments"]["color"] == []
    assert rows[1]["attachments"]["color"] is None
    assert all(r["binding_only_observable"] is False for r in rows)
    assert (usage.data["total"], usage.data["truncated"], usage.data["usage_tracking"]) == (3, False, {"status": "available"})

    cut = asyncio.run(resource_ops.dispatch("get_usage", {"session_id": "sess_demo", "resource_id": "ResourceId::7", "max_events": 2}))
    assert (len(cut.data["usage"]), cut.data["total"], cut.data["truncated"]) == (2, 3, True)


def test_resource_usage_marks_untracked_resource_kinds_not_applicable(monkeypatch: pytest.MonkeyPatch) -> None:
    controller = _FakeController(
        roots=[_FakeAction(101, flags=_FakeActionFlags.Drawcall)],
        usage_entries=[_FakeUsageEntry(101, "PS_Resource")],
    )
    controller.GetResources = lambda: [SimpleNamespace(resourceId="ResourceId::99", name="lit_ps")]  # type: ignore[method-assign]
    _install_common_env(monkeypatch, controller)
    _seed_capture()
    _seed_session(101)

    usage = asyncio.run(resource_ops.dispatch("get_usage", {"session_id": "sess_demo", "resource_id": "ResourceId::99"}))
    assert usage.ok is True
    assert (usage.data["usage"], usage.data["total"], usage.data["truncated"]) == ([], 0, False)
    assert usage.data["usage_tracking"]["status"] == "not_applicable"
    assert "rd.macro.scan_pipeline_state" in usage.data["usage_tracking"]["reason"]



def test_resource_list_all_tabular_projection(monkeypatch: pytest.MonkeyPatch) -> None:
    controller = _FakeController(
        roots=[_FakeAction(101, flags=_FakeActionFlags.Drawcall)],
        resources=[
            SimpleNamespace(
                resourceId="ResourceId::7",
                name="main_color",
                width=640,
                height=480,
                depth=1,
                mips=1,
                format=SimpleNamespace(Name=lambda: "R8G8B8A8_UNORM"),
            )
        ],
    )
    _install_common_env(monkeypatch, controller)
    _seed_capture()
    _seed_session(101)

    payload = asyncio.run(
            resource_ops.dispatch(
                "list_all",
                {"session_id": "sess_demo", "projection": {"kind": "tabular", "include_tsv_text": True}},
            )
        )

    assert payload.ok is True
    tabular = payload.projections["tabular"]
    assert tabular["columns"][:9] == ["format_version", "resource_id", "kind", "name", "width", "height", "depth", "format", "byte_size"]
    assert tabular["row_count"] == 1
    assert "ResourceId::7" in tabular["tsv_text"]
    assert "main_color" in tabular["tsv_text"]

    textures_only = asyncio.run(resource_ops.dispatch("list_all", {"session_id": "sess_demo", "kind": "texture"}))
    assert textures_only.ok is True
    assert {item["texture_id"] for item in textures_only.data['resources']} == {"ResourceId::7"}

    invalid = asyncio.run(resource_ops.dispatch("list_all", {"session_id": "sess_demo", "kind": "shader"}))
    assert invalid.ok is False
    assert invalid.code == "validation_error"


def test_capture_close_file_rejects_unknown_handle() -> None:
    payload = asyncio.run(capture_ops.dispatch("close_file", {"capture_file_id": "capf_missing"}))
    assert payload.ok is False
    assert payload.message == "Unknown capture_file_id: capf_missing"


def test_restored_capture_thumbnail_rejects_obsolete_size_parameter() -> None:
    payload = asyncio.run(
        dispatch.dispatch_operation(
            "rd.capture.get_thumbnail",
            {"capture_file_id": "capf_demo", "max_size_px": 640},
            transport="test",
        )
    )

    assert payload["ok"] is False
    assert payload["error"]["code"] == "validation_error"



def test_capture_close_file_rejects_when_replay_depends_on_capture() -> None:
    _seed_capture()
    _seed_session(101)

    payload = asyncio.run(capture_ops.dispatch("close_file", {"capture_file_id": "capf_demo"}))
    assert payload.ok is False
    assert payload.code == "capture_file_in_use"
    assert payload.category == "runtime"
    assert payload.details == {
        "capture_file_id": "capf_demo",
        "dependent_session_ids": ["sess_demo"],
        "dependent_session_count": 1,
    }
    assert "capf_demo" in live_state._runtime.captures
    assert live_state._runtime.replays["sess_demo"].capture_file_id == "capf_demo"
    assert context_records._context_snapshot()["runtime"]["capture_file_id"] == "capf_demo"



def test_capture_close_file_reports_all_dependent_sessions() -> None:
    _seed_capture()
    live_state._runtime.replays = {
        "sess_b": live_state.ReplayHandle(session_id="sess_b", capture_file_id="capf_demo", frame_index=0, active_event_id=0),
        "sess_a": live_state.ReplayHandle(session_id="sess_a", capture_file_id="capf_demo", frame_index=0, active_event_id=0),
    }
    context_records._set_context_runtime_session(
        "sess_a",
        capture_file_id="capf_demo",
        backend_type="local",
        frame_index=0,
        active_event_id=0,
    )

    payload = asyncio.run(capture_ops.dispatch("close_file", {"capture_file_id": "capf_demo"}))
    assert payload.ok is False
    assert payload.details["dependent_session_ids"] == ["sess_a", "sess_b"]
    assert payload.details["dependent_session_count"] == 2
    assert "capf_demo" in live_state._runtime.captures



def test_capture_close_file_succeeds_after_close_replay() -> None:
    manager = _FakeSessionManager()
    live_state._session_manager = manager
    _seed_capture()
    _seed_session(101)

    close_replay = asyncio.run(capture_ops.dispatch("close_replay", {"session_id": "sess_demo"}))
    assert close_replay.ok is True
    assert manager.closed_sessions == ["sess_demo"]
    assert live_state._runtime.replays == {}
    assert "capf_demo" in live_state._runtime.captures

    close_file = asyncio.run(capture_ops.dispatch("close_file", {"capture_file_id": "capf_demo"}))
    assert close_file.ok is True
    assert live_state._runtime.captures == {}
    context = context_records._context_snapshot()
    assert context["runtime"]["session_id"] == ""
    assert context["runtime"]["capture_file_id"] == ""


@pytest.mark.parametrize("disassembly_target", [None, "SPIR-V ASM"])
def test_export_shader_bundle_forwards_requested_event(monkeypatch: pytest.MonkeyPatch, tmp_path, disassembly_target) -> None:
    disassembly_text = "; UTF-8 café 𝄞\nOpEntryPoint main_202\n"
    seen_calls: list[dict[str, Any]] = []
    shader_calls: list[dict[str, Any]] = []

    async def _fake_ensure_event(session_id: str, event_id: int | None) -> int:
        assert session_id == "sess_demo"
        return int(event_id or 0)

    async def _fake_dispatch_pipeline(action: str, args: dict[str, object]) -> envelope.Outcome:
        seen_calls.append({"action": action, **dict(args)})
        stage = str(args["stage"])
        event_id = int(args["event_id"])
        return envelope.success(shader={
                    "stage": stage.upper(),
                    "shader_id": f"{stage}@{event_id}",
                    "entry_point": f"main_{event_id}",
                }, resolved_event_id=event_id)

    async def _fake_dispatch_shader(action: str, args: dict[str, object]) -> envelope.Outcome:
        shader_calls.append({"action": action, **dict(args)})
        assert int(args["event_id"]) == 202
        if action == "extract_binary":
            saved_path = str(args["output_path"]) + ".spv"
            Path(saved_path).write_bytes(b"shader-binary")
            return envelope.success(saved_path=saved_path)
        if action == "get_reflection":
            return envelope.success(reflection={"entry_points": ["main_202"]})
        if action == "get_disassembly":
            assert args["target"] == (disassembly_target or "auto")
            return envelope.success(disassembly=disassembly_text, target="SPIR-V ASM", source_encoding="spirvasm", is_raw_spirv_asm=True, source_hash=hashlib.sha256(disassembly_text.encode("utf-8")).hexdigest(), edit_plan={"can_build": True, "can_edit_text": True})
        raise AssertionError(action)

    monkeypatch.setattr(replay_access, "_ensure_event", _fake_ensure_event)
    monkeypatch.setattr(pipeline_ops, "dispatch", _fake_dispatch_pipeline)
    monkeypatch.setattr(shader_ops, "dispatch", _fake_dispatch_shader)

    output_dir = tmp_path / "shader_bundle"
    payload = asyncio.run(
            export_ops.dispatch(
                "shader_bundle",
                {"session_id": "sess_demo", "event_id": 202, "output_dir": str(output_dir),
                 **({"disassembly_target": disassembly_target} if disassembly_target else {})},
            )
        )

    assert payload.ok is True
    assert payload.data['resolved_event_id'] == 202
    assert seen_calls
    assert all(call["action"] == "get_shader" for call in seen_calls)
    assert all(int(call["event_id"]) == 202 for call in seen_calls)
    assert payload.data['complete'] is True
    assert shader_calls
    bundle = json.loads((output_dir / "shader_bundle.json").read_text(encoding="utf-8"))
    assert bundle["requested_event_id"] == 202
    assert bundle["resolved_event_id"] == 202
    assert bundle["shaders"][0]["resolved_event_id"] == 202
    assert bundle["complete"] is True
    first_exports = bundle["shaders"][0]["exports"]
    assert set(first_exports) == {"binary", "reflection", "disassembly"}
    assert all(value["available"] for value in first_exports.values())
    assert Path(first_exports["binary"]["path"]).read_bytes() == b"shader-binary"
    assert Path(first_exports["disassembly"]["path"]).read_text(encoding="utf-8") == disassembly_text
    assert first_exports["disassembly"]["sha256"] == hashlib.sha256(disassembly_text.encode("utf-8")).hexdigest()


    assert first_exports["disassembly"]["target"] == "SPIR-V ASM"
    assert first_exports["disassembly"]["is_raw_spirv_asm"] is True
    assert first_exports["disassembly"]["source_hash"] == first_exports["disassembly"]["sha256"]
    assert first_exports["disassembly"]["edit_plan"]["can_build"] is True


    assert Path(first_exports["disassembly"]["path"]).read_bytes() == disassembly_text.encode("utf-8")


@pytest.mark.parametrize("disassembly_target", [None, "SPIR-V ASM"])
def test_shader_bundle_reports_unavailable_requested_exports(monkeypatch: pytest.MonkeyPatch, tmp_path: Path, disassembly_target) -> None:
    async def _fake_ensure_event(session_id: str, event_id: int | None) -> int:
        return int(event_id or 0)

    async def _fake_dispatch_pipeline(action: str, args: dict[str, object]) -> envelope.Outcome:
        if args["stage"] != "ps":
            return envelope.success(shader={})
        return envelope.success(shader={"stage": "PS", "shader_id": "shader-202"}, resolved_event_id=202)

    async def _fake_dispatch_shader(action: str, args: dict[str, object]) -> envelope.Outcome:
        assert action == "get_disassembly"
        assert args["target"] == (disassembly_target or "auto")
        return envelope.failure("No supported target", code="shader_disassembly_unavailable")

    monkeypatch.setattr(replay_access, "_ensure_event", _fake_ensure_event)
    monkeypatch.setattr(pipeline_ops, "dispatch", _fake_dispatch_pipeline)
    monkeypatch.setattr(shader_ops, "dispatch", _fake_dispatch_shader)

    output_dir = tmp_path / "partial_shader_bundle"
    payload = asyncio.run(export_ops.dispatch("shader_bundle", {
        "session_id": "sess_demo", "event_id": 202, "output_dir": str(output_dir),
        "include_binaries": False, "include_reflection": False, "include_disassembly": True,
        **({"disassembly_target": disassembly_target} if disassembly_target else {}),
    }))

    assert payload.ok is True
    assert payload.data['complete'] is False
    assert payload.data['failures'][0]["code"] == "shader_disassembly_unavailable"
    bundle = json.loads((output_dir / "shader_bundle.json").read_text(encoding="utf-8"))
    assert bundle["shaders"][0]["exports"]["disassembly"]["available"] is False
    assert list(output_dir.iterdir()) == [output_dir / "shader_bundle.json"]


def test_shader_bundle_does_not_substitute_a_different_explicit_target(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    async def ensure(session_id, event_id):
        return event_id

    async def pipeline(action, args):
        return envelope.success(shader={"stage": "PS", "shader_id": "shader"} if args["stage"] == "ps" else {}, resolved_event_id=202)

    async def shader(action, args):
        assert action == "get_disassembly"
        assert args["target"] == "SPIR-V ASM"
        return envelope.success(target="SPIR-V (RenderDoc)", disassembly="presentation only")

    monkeypatch.setattr(replay_access, "_ensure_event", ensure)
    monkeypatch.setattr(pipeline_ops, "dispatch", pipeline)
    monkeypatch.setattr(shader_ops, "dispatch", shader)
    output = tmp_path / "explicit"
    result = asyncio.run(export_ops.dispatch("shader_bundle", {
        "session_id": "sess", "event_id": 202, "output_dir": str(output),
        "include_binaries": False, "include_reflection": False, "disassembly_target": "SPIR-V ASM",
    }))
    assert result.ok is True
    assert result.data['complete'] is False
    assert result.data['failures'][0]["code"] == "shader_disassembly_target_mismatch"
    assert result.data['failures'][0]["requested_target"] == "SPIR-V ASM"
    assert result.data['failures'][0]["actual_target"] == "SPIR-V (RenderDoc)"
    bundle = json.loads((output / "shader_bundle.json").read_text(encoding="utf-8"))
    assert bundle["shaders"][0]["exports"]["disassembly"]["available"] is False
    assert not (output / "ps-disassembly.txt").exists()


def test_export_screenshot_forwards_requested_event(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    seen_calls: list[dict[str, object]] = []

    async def _action_index(session_id: str, **kwargs):
        assert session_id == "sess_demo"
        return [], [], {202: _FakeAction(202)}

    async def _fake_ensure_event(session_id: str, event_id: int | None) -> int:
        assert session_id == "sess_demo"
        return int(event_id or 0)

    async def _fake_output_target_resource_ids(session_id: str, event_id: int) -> list[tuple[str, int]]:
        assert session_id == "sess_demo"
        assert event_id == 202
        return [("ResourceId::77", 0)]

    async def _fake_get_texture_descriptor(session_id: str, texture_id: object, *, event_id: int | None = None):
        assert session_id == "sess_demo"
        assert int(event_id or 0) == 202
        return str(texture_id), SimpleNamespace(name="main_color", width=1520, height=700)

    async def _fake_dispatch_texture(action: str, args: dict[str, object]) -> envelope.Outcome:
        seen_calls.append({"action": action, **dict(args)})
        return envelope.success(artifact_path=str(tmp_path / "shot.png"), saved_path=str(tmp_path / "shot.png"), image_path=str(tmp_path / "shot.png"), meta={"event_id": int(args["event_id"]), "width": 1920, "height": 1080})

    async def _fake_event_truth_metadata(session_id: str, event_id: int) -> dict[str, object]:
        return {
            "binding_truth_level": "binding_verified",
            "visual_truth_level": "visual_valid",
            "evidence_truth_level": "visual_evidence_only",
            "summary_degraded_reasons": [],
        }

    monkeypatch.setattr(replay_access, "_ensure_event", _fake_ensure_event)
    monkeypatch.setattr(replay_access, "_load_action_index", _action_index)
    monkeypatch.setattr(replay_access, "_output_target_resource_ids", _fake_output_target_resource_ids)
    monkeypatch.setattr(replay_access, "_get_texture_descriptor", _fake_get_texture_descriptor)
    monkeypatch.setattr(truth_matrix, "_event_truth_metadata", _fake_event_truth_metadata)
    monkeypatch.setattr(replay_access, "_binding_name_index_for_event", lambda session_id, event_id: asyncio.sleep(0, result={}))
    monkeypatch.setattr(texture_ops, "dispatch", _fake_dispatch_texture)
    monkeypatch.setattr(texture_naming, "_recommend_formats_for_texture", lambda texture_desc, name_info, for_screenshot=False: ["png"])
    monkeypatch.setattr(
        live_state,
        "_render_service",
        SimpleNamespace(
            get_texture_stats=lambda **kwargs: asyncio.sleep(
                0,
                result={
                    "channels": {
                        "r": {"min": 0.0, "max": 1.0},
                        "g": {"min": 0.0, "max": 1.0},
                        "b": {"min": 0.0, "max": 1.0},
                        "a": {"min": 1.0, "max": 1.0},
                    },
                    "has_any_nan": False,
                    "has_any_inf": False,
                },
            )
        ),
    )

    payload = asyncio.run(
            export_ops.dispatch(
                "screenshot",
                {"session_id": "sess_demo", "event_id": 202, "output_path": str(tmp_path / "shot.png")},
            )
        )

    assert payload.ok is True
    assert payload.meta["event_id"] == 202
    assert (payload.data['width'], payload.data['height']) == (1920, 1080)
    assert (payload.data['texture_width'], payload.data['texture_height']) == (1520, 700)
    assert seen_calls
    assert all(call["action"] == "render_overlay" for call in seen_calls)
    assert all(int(call["event_id"]) == 202 for call in seen_calls)

    async def _missing_dimensions(action: str, args: dict[str, object]) -> envelope.Outcome:
        rendered = await _fake_dispatch_texture(action, args)
        return envelope.Success(data=rendered.data, meta={key: value for key, value in rendered.meta.items() if key != "width"})

    monkeypatch.setattr(texture_ops, "dispatch", _missing_dimensions)
    missing = asyncio.run(export_ops.dispatch("screenshot", {
        "session_id": "sess_demo", "event_id": 202, "output_path": str(tmp_path / "shot.png"),
    }))
    assert missing.ok is False
    assert missing.code == "screenshot_dimensions_unavailable"


def test_export_shader_bundle_returns_runtime_error_when_event_has_no_bound_shaders(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    async def _fake_ensure_event(session_id: str, event_id: int | None) -> int:
        return int(event_id or 0)

    async def _fake_dispatch_pipeline(action: str, args: dict[str, object]) -> envelope.Outcome:
        return envelope.failure("", code="shader_not_bound", category="runtime", details={
                    "session_id": str(args["session_id"]),
                    "resolved_event_id": int(args["event_id"]),
                    "stage": str(args["stage"]).upper(),
                })

    monkeypatch.setattr(replay_access, "_ensure_event", _fake_ensure_event)
    monkeypatch.setattr(pipeline_ops, "dispatch", _fake_dispatch_pipeline)

    output_dir = tmp_path / "shader_bundle_empty"
    payload = asyncio.run(
            export_ops.dispatch(
                "shader_bundle",
                {"session_id": "sess_demo", "event_id": 202, "output_dir": str(output_dir)},
            )
        )

    assert payload.ok is False
    assert payload.code == "shader_bundle_empty"
    assert payload.details["resolved_event_id"] == 202


@pytest.mark.parametrize("action", ["get_stage_state", "get_shader", "get_resource_bindings", "get_constant_buffers"])
@pytest.mark.parametrize("stage,code,category", [
    ("RT", "shader_stage_unsupported", "validation"),
    ("not-a-stage", "invalid_shader_stage", "validation"),
    ("", "invalid_shader_stage", "validation"),
])
def test_pipeline_stage_rejection_precedes_native_and_event_access(monkeypatch, action, stage, code, category):
    _seed_capture()
    _seed_session(101, session_id="not-opened")
    def forbidden(*args, **kwargs):
        pytest.fail("stage rejection must precede native/controller/event access")

    monkeypatch.setattr(renderdoc_api, "_get_rd", forbidden)
    monkeypatch.setattr(replay_access, "_get_controller", forbidden)
    monkeypatch.setattr(replay_access, "_ensure_event", forbidden)
    payload = asyncio.run(pipeline_ops.dispatch(
        action, {"session_id": "not-opened", "event_id": 1691, "stage": stage}))
    assert payload.ok is False
    assert payload.code == code
    assert payload.category == category
    assert payload.details["effects_attempted"] is False
    assert payload.details["context_preserved"] is True
    assert payload.details["failure_stage"] == "validate_stage"


@pytest.mark.parametrize("action", ["get_stage_state", "get_shader", "get_resource_bindings", "get_constant_buffers"])
@pytest.mark.parametrize("stage,code,category", [
    ("RT", "shader_stage_unsupported", "validation"),
    (" rT ", "shader_stage_unsupported", "validation"),
    ("not-a-stage", "invalid_shader_stage", "validation"),
    ("", "invalid_shader_stage", "validation"),
])
def test_catalog_routed_stage_rejection_preserves_canonical_proof(monkeypatch, action, stage, code, category):
    _seed_capture()
    _seed_session(101, session_id="not-opened")

    def forbidden(*args, **kwargs):
        pytest.fail("catalog-routed stage rejection must precede native/controller/event access")

    for module, name in ((renderdoc_api, "_get_rd"), (replay_access, "_get_controller"), (replay_access, "_ensure_event")):
        monkeypatch.setattr(module, name, forbidden)
    operation = f"rd.pipeline.{action}"
    result = asyncio.run(_execute_routed(
        operation, {"session_id": "not-opened", "event_id": 1691, "stage": stage}))
    assert result["ok"] is False
    assert result["result_kind"] == operation
    assert result["error"]["code"] == code
    assert result["error"]["category"] == category
    assert result["error"]["details"]["effects_attempted"] is False
    assert result["error"]["details"]["context_preserved"] is True
    assert result["error"]["details"]["failure_stage"] == "validate_stage"


@pytest.mark.parametrize("stage", ["VS", "hs", "DS", "gs", "PS", "cs", "MS", "as"])
def test_catalog_routed_shader_query_keeps_case_insensitive_stage(monkeypatch, stage):

    controller = _FakeController(roots=[_FakeAction(101, flags=_FakeActionFlags.Drawcall)])
    _install_common_env(monkeypatch, controller)
    live_state._pipeline_service = _FakePipelineService()
    _seed_capture()
    _seed_session(101)
    result = asyncio.run(_execute_routed(
        "rd.pipeline.get_shader", {"session_id": "sess_demo", "stage": stage, "event_id": 101}))
    assert result["ok"] is True
    assert result["data"]["shader"]["stage"] == stage.upper()
    assert result["data"]["shader"]["shader_id"] == "shader@101"


@pytest.mark.parametrize("stage", ["VS", "hs", "DS", "gs", "PS", "cs", "MS", "as"])
def test_native_shader_stage_keeps_exact_supported_mapping(monkeypatch, stage):
    monkeypatch.setattr(renderdoc_api, "_get_rd", lambda: SimpleNamespace(ShaderStage=_FakeShaderStage))
    assert renderdoc_api._rd_stage(stage) == stage.lower()


def test_missing_mesh_stage_never_falls_back_to_compute(monkeypatch):
    from rdc_tool.core.errors import CoreError
    monkeypatch.setattr(renderdoc_api, "_get_rd", lambda: SimpleNamespace(
        ShaderStage=SimpleNamespace(Pixel="ps", Compute="cs")))
    with pytest.raises(CoreError) as error:
        renderdoc_api._rd_stage("MS")
    assert error.value.code == "shader_stage_unsupported"
    assert error.value.category == "capability"


def test_pipeline_get_stage_state_reports_degraded_binding_truth(monkeypatch: pytest.MonkeyPatch) -> None:
    controller = _FakeController(roots=[])
    _install_common_env(monkeypatch, controller)
    _seed_session(7)

    async def _fake_ensure_event(session_id: str, event_id: int | None) -> int:
        return int(event_id or 7)

    async def _fake_snapshot(session_id: str, *, event_id: int | None = None):  # type: ignore[no-untyped-def]
        return _FakeSnapshot(int(event_id or 7))

    async def _fake_truth_meta(session_id: str, event_id: int) -> dict[str, object]:
        return {
            "binding_truth_level": "binding_degraded",
            "summary_degraded_reasons": ["d3d12_reflection_partial"],
        }

    async def _fake_collect_constant_buffers(*args, **kwargs):  # type: ignore[no-untyped-def]
        return [
            {
                "stage": "PS",
                "slot": 0,
                "resource_id": "ResourceId::cb0",
                "offset": 0,
                "byte_size": 64,
                "unavailable_reason": "reflection_partial",
            }
        ]

    monkeypatch.setattr(replay_access, "_ensure_event", _fake_ensure_event)
    monkeypatch.setattr(
        live_state,
        "_pipeline_service",
        SimpleNamespace(snapshot_pipeline=lambda session_id, event_id, session_manager: asyncio.sleep(0, result=_FakeSnapshot(int(event_id or 7)))),
    )
    monkeypatch.setattr(truth_matrix, "_pipeline_truth_metadata", lambda session_id, snapshot: {"binding_truth_level": "binding_degraded", "summary_degraded_reasons": ["d3d12_reflection_partial"]})
    monkeypatch.setattr(visual_target, "_resolve_visual_target_for_event", lambda *args, **kwargs: asyncio.sleep(0, result={}))
    monkeypatch.setattr(shader_values, "_collect_constant_buffers", _fake_collect_constant_buffers)

    payload = asyncio.run(
            pipeline_ops.dispatch(
                "get_stage_state",
                {"session_id": "sess_demo", "event_id": 7, "stage": "ps"},
            )
        )

    assert payload.ok is True
    state = payload.data['stage_state']
    assert state["binding_truth_level"] == "binding_degraded"
    assert state["summary_degraded"] is True
    assert state["summary_degraded_reasons"] == ["d3d12_reflection_partial"]
    assert state["stage_binding_quality"] == "degraded"
    assert "rd.pipeline.get_constant_buffers" in state["recommended_next_tools"]
    assert state["constant_blocks"][0]["unavailable_reason"] == "reflection_partial"
    assert state["unavailable_reason"] == "binding_degraded"

def test_export_texture_explicit_hdr_fails_when_encoder_falls_back_to_png(monkeypatch: pytest.MonkeyPatch, tmp_path) -> None:
    async def _action_index(session_id: str, **kwargs):
        assert session_id == "sess_demo"
        return [], [], {9: _FakeAction(9)}

    async def _fake_ensure_event(session_id: str, event_id: int | None) -> int:
        return int(event_id or 9)

    async def _fake_get_texture_descriptor(session_id: str, texture_id: object, *, event_id: int | None = None):
        return str(texture_id), SimpleNamespace(name="hdr_target", width=16, height=16)

    class _FakeRenderService:
        async def save_texture_file(self, **kwargs):  # type: ignore[no-untyped-def]
            assert kwargs["output_format"] == "hdr"
            return SimpleNamespace(sha256="png-sha"), {"format": "png"}, str(tmp_path / "fake.png")

    monkeypatch.setattr(replay_access, "_ensure_event", _fake_ensure_event)
    monkeypatch.setattr(replay_access, "_load_action_index", _action_index)
    monkeypatch.setattr(replay_access, "_get_texture_descriptor", _fake_get_texture_descriptor)
    monkeypatch.setattr(replay_access, "_binding_name_index_for_event", lambda session_id, event_id: asyncio.sleep(0, result={}))
    monkeypatch.setattr(texture_naming, "_recommend_formats_for_texture", lambda texture_desc, name_info, for_screenshot=False: ["png"])
    monkeypatch.setattr(artifact_payloads, "_artifact_path", lambda artifact_ref: str(tmp_path / "fake.png"))
    monkeypatch.setattr(live_state, "_render_service", _FakeRenderService())

    payload = asyncio.run(
            texture_export._export_texture_file(
                {
                    "session_id": "sess_demo",
                    "texture_id": "ResourceId::tex",
                    "event_id": 9,
                    "output_path": str(tmp_path / "out.hdr"),
                    "file_format": "hdr",
                }
            )
        )

    assert payload.ok is False
    assert payload.code == "format_encoder_unavailable"
    assert payload.details["requested_formats"] == ["hdr"]
    assert payload.details["actual_format"] == "png"
    assert payload.details["downgrade_allowed"] is False


def test_api_call_event_resolves_to_its_enclosing_action_and_reports_the_mapping(monkeypatch: pytest.MonkeyPatch) -> None:
    draw = _FakeAction(1265, flags=_FakeActionFlags.Drawcall)
    draw.events = [SimpleNamespace(eventId=1263), SimpleNamespace(eventId=1264), SimpleNamespace(eventId=1265)]
    controller = _FakeController(roots=[_FakeAction(1200, flags=_FakeActionFlags.Drawcall), draw])
    _install_common_env(monkeypatch, controller)
    _seed_capture()
    _seed_session(1200)

    result = asyncio.run(event_ops.dispatch("get_action_details", {"session_id": "sess_demo", "event_id": 1264}))

    assert result.ok is True
    assert result.data["action"]["event_id"] == 1265
    assert result.data["resolved_from_event_id"] == 1264
    assert result.data["event_resolutions"] == [
        {"requested_event_id": 1264, "resolved_event_id": 1265, "reason": "api_call_event_inside_action"}]
    missing = asyncio.run(event_ops.dispatch("get_action_details", {"session_id": "sess_demo", "event_id": 1266}))
    assert missing.message == ("Event not found: 1266; nearest valid event before: 1265, after: none; "
                               "last event in capture: 1265")


def test_pipeline_get_shader_uses_the_only_bound_stage_and_argument_errors_list_choices(monkeypatch: pytest.MonkeyPatch) -> None:
    class _VertexOnlyPipe(_FakePipe):
        def GetShader(self, stage: object) -> str:
            return "ResourceId::5" if stage == "vs" else "ResourceId::0"

    class _VertexOnlyController(_FakeController):
        def GetPipelineState(self) -> _VertexOnlyPipe:
            return _VertexOnlyPipe(self.current_event)

    controller = _VertexOnlyController(roots=[_FakeAction(101, flags=_FakeActionFlags.Drawcall)])
    _install_common_env(monkeypatch, controller)
    monkeypatch.setattr(renderdoc_api, "_is_null_resource_id", lambda rid: str(rid) in {"", "ResourceId::0", "0"})
    live_state._pipeline_service = _FakePipelineService()
    live_state._session_manager = SimpleNamespace()
    _seed_capture()
    _seed_session(101)

    shader = asyncio.run(pipeline_ops.dispatch("get_shader", {"session_id": "sess_demo"}))
    assert shader.ok is True
    assert shader.data["shader"]["stage"] == "VS" and shader.data["shader"]["shader_id"] == "ResourceId::5"
    unbound = asyncio.run(pipeline_ops.dispatch("get_shader", {"session_id": "sess_demo", "stage": "ps"}))
    assert unbound.code == "shader_not_bound"
    assert unbound.message == "No shader bound at stage PS for event 101; bound stages: VS=ResourceId::5"
    sections = asyncio.run(pipeline_ops.dispatch("get_state", {"session_id": "sess_demo", "sections": ["nope"]}))
    assert sections.code == "validation_error"
    assert "unknown section(s) nope; valid sections: " in sections.message
    assert "topology" in sections.details["valid_sections"]
    binding = asyncio.run(pipeline_ops.dispatch("get_resource_bindings", {"session_id": "sess_demo", "stage": "vs", "type": "bogus"}))
    assert binding.code == "validation_error"
    assert binding.message == "Invalid binding type: 'bogus'; valid types: SRV, UAV, CBV, Sampler"
