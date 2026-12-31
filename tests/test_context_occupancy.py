from __future__ import annotations

import pytest

from gpu_tool.core.context_store import ensure_capacity
from gpu_tool.errors import CoreError
from gpu_tool.runtime_state import default_context_state, list_context_ids, save_context_state


def test_empty_state_files_do_not_consume_capacity() -> None:
    for index in range(8):
        ctx = f"empty-{index}"
        save_context_state(default_context_state(ctx), ctx)
    assert len(list_context_ids()) >= 8
    ensure_capacity("fresh-empty-ok")


def test_existing_namespace_reuses_without_capacity_check() -> None:
    save_context_state(default_context_state("kept"), "kept")
    ensure_capacity("kept")


def test_eight_live_occupants_block_new_namespace(monkeypatch: pytest.MonkeyPatch) -> None:
    live = {f"live-{index}" for index in range(8)}
    monkeypatch.setattr("gpu_tool.daemon_state.list_occupying_context_ids", lambda: sorted(live))
    with pytest.raises(CoreError) as raised:
        ensure_capacity("fresh-live-blocked")
    assert raised.value.code == "context_limit_exceeded"
    assert raised.value.details["max_contexts"] == 8
    assert raised.value.details["occupying_contexts"] == sorted(live)
    assert "fresh-live-blocked" not in raised.value.details["occupying_contexts"]


def test_persisted_context_state_carries_no_format_marker() -> None:
    import json
    from gpu_tool.runtime_state import context_state_path, load_context_state
    stale = {**default_context_state("marker-free"), "schema_version": 1}
    context_state_path("marker-free").write_text(json.dumps(stale), encoding="utf-8")
    loaded = load_context_state("marker-free")
    assert "schema_version" not in loaded
    save_context_state(loaded, "marker-free")
    assert "schema_version" not in json.loads(context_state_path("marker-free").read_text(encoding="utf-8"))
