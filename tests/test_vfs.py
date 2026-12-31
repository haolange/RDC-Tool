from __future__ import annotations

import asyncio

import pytest

from gpu_tool.backends.renderdoc import replay_access, worker
from gpu_tool.backends.renderdoc.operations import vfs as vfs_ops


@pytest.fixture
def draw_42_exists(monkeypatch):
    async def action_index(session_id):
        assert session_id == "sess_demo"
        return [], [], {42: object()}

    monkeypatch.setattr(replay_access, "_load_action_index", action_index)


@pytest.mark.unit
def test_vfs_ls_root_lists_top_level_domains() -> None:
    payload = asyncio.run(vfs_ops.dispatch("ls", {"path": "/"}))

    assert payload.ok is True
    entries = payload.data['entries']
    names = {entry["name"] for entry in entries}
    assert {"context", "artifacts", "draws", "passes", "resources", "textures", "buffers", "pipeline", "shaders", "debug"} <= names


@pytest.mark.unit
def test_vfs_cat_context_uses_context_snapshot(monkeypatch) -> None:
    async def _fake_dispatch(tool_name: str, args: dict[str, object], **_: object) -> dict[str, object]:
        assert tool_name == "session.get_context"
        return {
            "ok": True,
            "data": {
                "context_id": "ctx-demo",
                "runtime": {"session_id": "sess_demo", "active_event_id": 9},
                "focus": {"pixel": {"x": 3, "y": 4}},
            },
            "error": {},
            "meta": {},
        }

    monkeypatch.setattr(worker, "dispatch_operation", _fake_dispatch)

    payload = asyncio.run(vfs_ops.dispatch("cat", {"path": "/context"}))

    assert payload.ok is True
    assert payload.data['node']["data"]["context_id"] == "ctx-demo"
    assert payload.data['node']["data"]["runtime"]["session_id"] == "sess_demo"


@pytest.mark.unit
def test_vfs_draw_shader_path_routes_through_pipeline_tools(monkeypatch, draw_42_exists) -> None:
    calls: list[tuple[str, dict[str, object]]] = []

    async def _fake_dispatch(tool_name: str, args: dict[str, object], **_: object) -> dict[str, object]:
        calls.append((tool_name, dict(args)))
        if tool_name == "pipeline.get_state":
            return {
                "ok": True,
                "data": {
                    "pipeline_state": {
                        "shaders": [
                            {"stage": "VS", "entry": "vsMain"},
                            {"stage": "PS", "entry": "psMain"},
                        ]
                    }
                },
                "error": {},
                "meta": {},
            }
        if tool_name == "pipeline.get_shader":
            return {
                "ok": True,
                "data": {"shader": {"stage": "PS", "entry": "psMain", "shader_id": "shader-ps"}},
                "error": {},
                "meta": {},
            }
        raise AssertionError(f"unexpected tool: {tool_name}")

    monkeypatch.setattr(worker, "dispatch_operation", _fake_dispatch)

    payload = asyncio.run(
            vfs_ops.dispatch(
                "cat",
                {"path": "/draws/42/shaders/ps", "session_id": "sess_demo"},
            )
        )

    assert payload.ok is True
    assert payload.data['node']["data"]["shader_id"] == "shader-ps"
    assert calls[0] == ("pipeline.get_state", {"session_id": "sess_demo", "event_id": 42})
    assert calls[1] == ("pipeline.get_shader", {"session_id": "sess_demo", "event_id": 42, "stage": "ps"})


@pytest.mark.unit
def test_vfs_shader_not_bound_becomes_unavailable_node(monkeypatch, draw_42_exists) -> None:
    async def _fake_dispatch(tool_name: str, args: dict[str, object], **_: object) -> dict[str, object]:
        if tool_name == "pipeline.get_state":
            return {
                "ok": True,
                "data": {"pipeline_state": {"shaders": [{"stage": "PS", "entry": "psMain"}]}},
                "error": {},
                "meta": {},
            }
        if tool_name == "pipeline.get_shader":
            return {
                "ok": False,
                "data": {},
                "error": {
                    "code": "shader_not_bound",
                    "category": "validation",
                    "message": "No shader bound at stage PS for event 42",
                    "details": {"event_id": 42, "stage": "ps"},
                },
                "meta": {},
            }
        raise AssertionError(f"unexpected tool: {tool_name}")

    monkeypatch.setattr(worker, "dispatch_operation", _fake_dispatch)

    payload = asyncio.run(
            vfs_ops.dispatch(
                "tree",
                {"path": "/draws/42/shaders", "session_id": "sess_demo", "depth": 1},
            )
        )

    assert payload.ok is True
    child = payload.data['tree']["children"][0]
    assert child["path"] == "/draws/42/shaders/ps"
    assert child["data"]["available"] is False
    assert child["data"]["error"]["code"] == "shader_not_bound"


@pytest.mark.unit
def test_vfs_resolve_uses_node_key() -> None:
    payload = asyncio.run(vfs_ops.dispatch("resolve", {"path": "/"}))

    assert payload.ok is True
    assert payload.data['node']["path"] == "/"


@pytest.mark.unit
def test_vfs_tree_respects_max_nodes_budget() -> None:
    payload = asyncio.run(vfs_ops.dispatch("tree", {"path": "/", "depth": 1, "max_nodes": 2}))

    assert payload.ok is True
    assert payload.data['max_nodes'] == 2
    assert payload.data['emitted_nodes'] == 2
    assert payload.data['truncated'] is True
    assert payload.data['truncation_reason'] == "max_nodes_exceeded"
    assert len(payload.data['tree'].get("children", [])) == 1

@pytest.mark.unit
def test_vfs_tree_draws_defers_action_details(monkeypatch) -> None:
    async def _fake_dispatch(tool_name: str, args: dict[str, object], **_: object) -> dict[str, object]:
        if tool_name == "event.get_action_tree":
            return {
                "ok": True,
                "data": {
                    "root": {
                        "event_id": 0,
                        "name": "root",
                        "children": [
                            {"event_id": 101, "name": "root_a", "children": [{"event_id": 111, "name": "child"}]},
                        ],
                    },
                    "pagination": {"max_nodes": 8, "truncated": False},
                },
                "error": {},
                "meta": {},
            }
        if tool_name == "event.get_action_details":
            raise AssertionError("vfs tree should not materialize full action details for /draws/<event>")
        raise AssertionError(f"unexpected tool: {tool_name}")

    monkeypatch.setattr(worker, "dispatch_operation", _fake_dispatch)

    payload = asyncio.run(
            vfs_ops.dispatch(
                "tree",
                {"path": "/draws", "session_id": "sess_demo", "depth": 2, "max_nodes": 8},
            )
        )

    assert payload.ok is True
    child = payload.data['tree']["children"][0]
    assert child["path"] == "/draws/101"
    assert child["data"] == {
        "event_id": 101,
        "detail_deferred": True,
        "recommended_next_tool": "event.get_action_details",
        "unavailable_reason": "vfs_tree_summary_mode",
    }
    assert child.get("children", []) == []


@pytest.mark.unit
@pytest.mark.parametrize("path", ["/pipeline", "/shaders"])
def test_vfs_tree_descends_into_bound_shaders(monkeypatch, path) -> None:
    async def _fake_dispatch(tool_name: str, args: dict[str, object], **_: object) -> dict[str, object]:
        if tool_name == "pipeline.get_state":
            data = {"pipeline_state": {"shaders": [{"stage": "ps", "entry_point": "main_ps"}]}}
        else:
            assert (tool_name, args["stage"]) == ("pipeline.get_shader", "ps")
            data = {"shader": {"stage": "PS"}}
        return {"ok": True, "data": data, "error": {}, "meta": {}}

    monkeypatch.setattr(worker, "dispatch_operation", _fake_dispatch)
    payload = asyncio.run(vfs_ops.dispatch("tree", {"path": path, "session_id": "sess_demo", "depth": 2}))

    shaders = payload.data["tree"]
    if path == "/pipeline":
        shaders = next(child for child in shaders["children"] if child["path"] == "/pipeline/shaders")
    assert shaders["entries"][0]["title"] == "main_ps"
    assert [child["path"] for child in shaders["children"]] == ["/pipeline/shaders/ps"]
