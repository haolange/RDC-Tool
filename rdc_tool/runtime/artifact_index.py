"""Private ownership records for files produced by successful operations."""

from __future__ import annotations

import json
import stat
from collections.abc import Iterable
from pathlib import Path
from typing import Any

from rdc_tool.core.errors import CoreError
from rdc_tool.io_utils import atomic_write_json, state_file_lock
from rdc_tool.runtime_paths import cli_runtime_dir

_PATH_FIELDS = frozenset({"artifact_path", "saved_path", "image_path", "diff_path", "values_path", "report_path", "bundle_path", "raw_path"})
_PATH_LIST_FIELDS = frozenset({"saved_paths", "image_paths", "dumped_paths", "saved_files"})


def _output_paths(value: Any) -> set[str]:
    """Collect only explicit output references, including nested export results."""
    paths: set[str] = set()
    if isinstance(value, dict):
        for key, item in value.items():
            is_output = key in _PATH_FIELDS or (key == "path" and value.get("available") is True and bool(value.get("sha256")))
            if is_output and isinstance(item, str) and item and "://" not in item:
                paths.add(item)
            elif key in _PATH_LIST_FIELDS and isinstance(item, list):
                paths.update(path for path in item if isinstance(path, str) and path and "://" not in path)
            elif isinstance(item, (dict, list)):
                paths.update(_output_paths(item))
    elif isinstance(value, list):
        for item in value:
            paths.update(_output_paths(item))
    return paths


def _index_path() -> Path:
    return cli_runtime_dir() / "artifact_ownership.json"


def _read_records(path: Path) -> list[dict[str, Any]]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return []
    except (OSError, ValueError) as exc:
        raise CoreError(code="artifact_index_unreadable", category="runtime",
                        message=f"Cannot read artifact ownership index: {exc}", details={"path": str(path)}) from exc
    if not isinstance(payload, dict) or not isinstance(payload.get("records"), list) or any(
        not isinstance(item, dict) or not isinstance(item.get("path"), str)
        or not isinstance(item.get("store_root"), str) or not isinstance(item.get("context_id"), str)
        or not isinstance(item.get("session_id"), str) or type(item.get("size")) is not int
        or type(item.get("mtime_ns")) is not int for item in payload.get("records", [])
    ):
        raise CoreError(code="artifact_index_invalid", category="runtime",
                        message="Artifact ownership index has invalid records", details={"path": str(path)})
    return payload["records"]


def _file_stat(path: Path):
    try:
        info = path.stat()
    except FileNotFoundError:
        return None
    return info if stat.S_ISREG(info.st_mode) else None


def record_outputs(data: dict[str, Any], *, store_root: Path, context_id: str, session_id: str) -> None:
    paths = _output_paths(data)
    bundle_path = data.get("bundle_path")
    if isinstance(bundle_path, str) and bundle_path:
        # A shader bundle returns its manifest; the manifest identifies the files it produced.
        with Path(bundle_path).open(encoding="utf-8") as stream:
            paths.update(_output_paths(json.load(stream)))
    if not paths:
        return
    root = str(store_root.resolve())
    additions = []
    for value in sorted(paths):
        path = Path(value).resolve()
        info = _file_stat(path)
        if info is not None:
            additions.append({"path": str(path), "store_root": root, "context_id": context_id,
                              "session_id": session_id, "size": int(info.st_size), "mtime_ns": int(info.st_mtime_ns)})
    if not additions:
        return
    index = _index_path()
    with state_file_lock(index.with_suffix(".lock"), "artifact ownership"):
        records = _read_records(index)
        original = list(records)
        for entry in additions:
            # A path replaced with different contents no longer proves its old ownership.
            records = [item for item in records if not (
                item["path"] == entry["path"] and item["store_root"] == root
                and (item["size"], item["mtime_ns"]) != (entry["size"], entry["mtime_ns"])
            )]
            if entry not in records:
                records.append(entry)
        if records != original:
            atomic_write_json(index, {"records": records})


def _item(path: Path, root: Path, info: Any) -> dict[str, Any]:
    try:
        relative = path.relative_to(root).as_posix()
    except ValueError:
        relative = path.as_posix()
    return {"path": str(path), "relative_path": relative, "byte_size": int(info.st_size),
            "created_ts": int(info.st_ctime * 1000), "modified_ts": int(info.st_mtime * 1000)}


def list_artifacts(store: Any, *, prefix: str, context_id: str, session_id: str,
                   historical_paths: Iterable[str] = ()) -> list[dict[str, Any]]:
    root = store.root.resolve()
    records = _read_records(_index_path())
    items: dict[str, dict[str, Any]] = {}
    if not session_id:
        for item in store.list_artifacts(prefix=prefix):
            items[str(Path(item["path"]).resolve())] = item
    for record in records:
        if record["store_root"] != str(root):
            continue
        if session_id and (record["context_id"] != context_id or record["session_id"] != session_id):
            continue
        path = Path(record["path"])
        info = _file_stat(path)
        if info is None or (int(info.st_size), int(info.st_mtime_ns)) != (record["size"], record["mtime_ns"]):
            continue
        item = _item(path, root, info)
        if not prefix or item["relative_path"].startswith(prefix):
            items[str(path)] = item
    if not session_id:
        for value in historical_paths:
            path = Path(value).resolve()
            info = _file_stat(path)
            if info is not None:
                item = _item(path, root, info)
                if not prefix or item["relative_path"].startswith(prefix):
                    items[str(path)] = item
    return sorted(items.values(), key=lambda item: item["modified_ts"], reverse=True)
