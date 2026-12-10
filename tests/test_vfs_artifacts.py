from __future__ import annotations

import asyncio
import json
import subprocess
import sys
from pathlib import Path

import pytest

from rdc_tool import operation_arguments
from rdc_tool.config import RdcToolConfig
from rdc_tool.runtime import (
    artifact_index,
    dispatch,
    envelope,
    live_state,
    observation,
)
from rdc_tool.runtime_state import default_context_state
from rdc_tool.utils.artifact_store import ArtifactStore


@pytest.fixture
def artifact_runtime(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("RDC_TOOL_INTERMEDIATE_ROOT", str(tmp_path))
    runtime = live_state.RuntimeState()
    state = default_context_state("default")
    state["sessions"] = {sid: {"session_id": sid} for sid in ("sess_a", "sess_b")}
    state["current_session_id"] = "sess_a"
    runtime.context_states["default"] = state
    runtime.hydrated_contexts.add("default")
    store = ArtifactStore(tmp_path / "store")
    store.root.mkdir()
    monkeypatch.setattr(live_state, "_runtime", runtime)
    monkeypatch.setattr(live_state, "_runtime_bootstrapped", True)
    monkeypatch.setattr(live_state, "_artifact_store", store)
    monkeypatch.setattr(live_state, "_config", RdcToolConfig())
    return runtime, store


def call(operation: str, args: dict) -> dict:
    return asyncio.run(dispatch.dispatch_operation(operation, args, transport="test", context_id="default"))


def seed(store: ArtifactStore, path: Path, session_id: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(path.name.encode())
    artifact_index.record_outputs({"image_path": str(path)}, store_root=store.root,
                                  context_id="default", session_id=session_id)


def paths(result: dict) -> set[str]:
    assert result["ok"], result
    return {item["path"] for item in result["data"]["node"]["data"]["artifacts"]}


def test_artifacts_listing_with_session_filters_real_internal_call(artifact_runtime, tmp_path: Path) -> None:
    _, store = artifact_runtime
    a, b = tmp_path / "outside" / "a.png", tmp_path / "outside" / "b.png"
    seed(store, a, "sess_a")
    seed(store, b, "sess_b")
    assert paths(call("rd.vfs.ls", {"path": "/artifacts", "session_id": "sess_a"})) == {str(a)}
    assert paths(call("rd.vfs.ls", {"path": "/artifacts", "session_id": "sess_b"})) == {str(b)}


def test_artifacts_listing_without_session_matches_global_util(artifact_runtime, tmp_path: Path) -> None:
    runtime, store = artifact_runtime
    a, b = tmp_path / "outside" / "a.png", store.root / "ab" / "cd" / "blob"
    seed(store, a, "sess_a")
    seed(store, b, "sess_b")
    runtime.context_states["default"]["current_session_id"] = ""
    runtime.context_states["default"]["sessions"] = {}
    listing = call("rd.vfs.ls", {"path": "/artifacts"})
    direct = call("rd.util.list_artifacts", {})
    assert paths(listing) == {str(a), str(b)}
    assert direct["ok"] and direct["data"]["artifacts"] == listing["data"]["node"]["data"]["artifacts"]
    filtered = call("rd.util.list_artifacts", {"prefix": "ab/"})
    assert filtered["ok"] and [item["path"] for item in filtered["data"]["artifacts"]] == [str(b)]
    outside = call("rd.util.list_artifacts", {"prefix": a.as_posix()})
    assert outside["ok"] and [item["path"] for item in outside["data"]["artifacts"]] == [str(a)]


def test_artifacts_tree_cat_and_resolve_use_real_listing(artifact_runtime, tmp_path: Path) -> None:
    _, store = artifact_runtime
    a = tmp_path / "a.png"
    seed(store, a, "sess_a")
    tree = call("rd.vfs.tree", {"path": "/artifacts", "depth": 2, "session_id": "sess_a"})
    assert tree["ok"] and tree["data"]["tree"]["children"][0]["data"]["path"] == str(a)
    for operation in ("rd.vfs.cat", "rd.vfs.resolve"):
        result = call(operation, {"path": "/artifacts/0", "session_id": "sess_a"})
        assert result["ok"] and result["data"]["node"]["data"]["path"] == str(a)


def test_unknown_session_is_not_internal_validation_error(artifact_runtime) -> None:
    result = call("rd.vfs.ls", {"path": "/artifacts", "session_id": "not-exist"})
    assert not result["ok"]
    assert result["error"]["code"] == "session_not_found"
    assert "not-exist" in result["error"]["message"]


def test_internal_omission_preserves_false_values_and_external_null_is_rejected(artifact_runtime) -> None:
    assert operation_arguments.omit_none({"missing": None, "zero": 0, "false": False, "empty": "", "nested": {"x": None}}) == {
        "zero": 0, "false": False, "empty": "", "nested": {"x": None},
    }
    for operation, args in (("rd.vfs.ls", {"path": "/artifacts", "session_id": None}),
                            ("rd.util.list_artifacts", {"session_id": None})):
        result = call(operation, args)
        assert not result["ok"] and result["error"]["code"] == "validation_error"


def test_observation_output_is_registered_by_dispatch(artifact_runtime, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    image = tmp_path / "frame.png"
    image.write_bytes(b"image")

    async def observed(action: str, args: dict) -> envelope.Outcome:
        assert action == "observe"
        return envelope.success(session_id="sess_a", image_path=str(image))

    monkeypatch.setattr(observation, "handle", observed)
    result = call("rd.session.observe", {"out_path": str(image)})
    assert result["ok"], result
    assert paths(call("rd.vfs.ls", {"path": "/artifacts", "session_id": "sess_a"})) == {str(image)}


def test_index_does_not_guess_historical_ownership(artifact_runtime, tmp_path: Path) -> None:
    runtime, _ = artifact_runtime
    image = tmp_path / "historical.png"
    image.write_bytes(b"old")
    runtime.context_snapshots["default"] = {"last_artifacts": [{"path": str(image), "type": "image"}]}
    assert paths(call("rd.vfs.ls", {"path": "/artifacts"})) == {str(image)}
    assert paths(call("rd.vfs.ls", {"path": "/artifacts", "session_id": "sess_a"})) == set()


def test_replaced_file_is_not_attributed_to_previous_session(artifact_runtime, tmp_path: Path) -> None:
    _, store = artifact_runtime
    image = tmp_path / "frame.png"
    seed(store, image, "sess_a")
    image.write_bytes(b"new contents of a different length")
    assert paths(call("rd.vfs.ls", {"path": "/artifacts", "session_id": "sess_a"})) == set()
    artifact_index.record_outputs({"image_path": str(image)}, store_root=store.root,
                                  context_id="default", session_id="sess_b")
    assert paths(call("rd.vfs.ls", {"path": "/artifacts", "session_id": "sess_a"})) == set()
    assert paths(call("rd.vfs.ls", {"path": "/artifacts", "session_id": "sess_b"})) == {str(image)}


def test_shared_file_can_belong_to_both_sessions(artifact_runtime, tmp_path: Path) -> None:
    _, store = artifact_runtime
    image = tmp_path / "shared.png"
    seed(store, image, "sess_a")
    artifact_index.record_outputs({"artifact_path": str(image)}, store_root=store.root,
                                  context_id="default", session_id="sess_b")
    for session_id in ("sess_a", "sess_b"):
        assert paths(call("rd.vfs.ls", {"path": "/artifacts", "session_id": session_id})) == {str(image)}


def test_invalid_ownership_index_is_reported(artifact_runtime, tmp_path: Path) -> None:
    _, store = artifact_runtime
    seed(store, tmp_path / "a.png", "sess_a")
    artifact_index._index_path().write_text("{broken", encoding="utf-8")
    result = call("rd.vfs.ls", {"path": "/artifacts"})
    assert not result["ok"] and result["error"]["code"] == "artifact_index_unreadable"


def test_shader_bundle_files_are_registered_from_manifest(artifact_runtime, tmp_path: Path) -> None:
    _, store = artifact_runtime
    shader = tmp_path / "shader.txt"
    shader.write_text("shader", encoding="utf-8")
    manifest = tmp_path / "bundle.json"
    manifest.write_text(json.dumps({"shaders": [{"exports": {"source": {
        "available": True, "path": str(shader), "sha256": "recorded", "size_bytes": 6,
    }}}]}), encoding="utf-8")
    artifact_index.record_outputs({"bundle_path": str(manifest)}, store_root=store.root,
                                  context_id="default", session_id="sess_a")
    assert paths(call("rd.vfs.ls", {"path": "/artifacts", "session_id": "sess_a"})) == {str(shader), str(manifest)}


def test_concurrent_processes_preserve_both_ownership_records(artifact_runtime, tmp_path: Path) -> None:
    _, store = artifact_runtime
    images = [tmp_path / "a.png", tmp_path / "b.png"]
    for image in images:
        image.write_bytes(image.name.encode())
    code = ("from pathlib import Path; import sys; from rdc_tool.runtime import artifact_index; "
            "artifact_index.record_outputs({'image_path': sys.argv[1]}, store_root=Path(sys.argv[2]), "
            "context_id='default', session_id=sys.argv[3])")
    processes = [subprocess.Popen([sys.executable, "-B", "-c", code, str(image), str(store.root), sid],
                                  stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
                 for image, sid in zip(images, ("sess_a", "sess_b"), strict=True)]
    try:
        for process in processes:
            _, stderr = process.communicate(timeout=30)
            assert process.returncode == 0, stderr
    finally:
        for process in processes:
            if process.poll() is None:
                process.kill()
                process.wait()
    for image, sid in zip(images, ("sess_a", "sess_b"), strict=True):
        assert paths(call("rd.vfs.ls", {"path": "/artifacts", "session_id": sid})) == {str(image)}
