"""A directory an external program writes into, and which of its files that run produced."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Mapping, Tuple

from gpu_tool.core import worker_state
from gpu_tool.errors import ValidationError

_LISTED_FILES = 500


def absolute_directory(value: str, name: str) -> Path:
    path = Path(value)
    if not path.is_absolute() or not path.is_dir():
        raise ValidationError(f"{name} must be an existing directory given by its absolute path", {name: value})
    return path


@dataclass(frozen=True)
class OutputDirectory:
    path: Path
    _before: Mapping[Path, Tuple[int, int]]

    @classmethod
    def open(cls, requested: str | None, purpose: str) -> OutputDirectory:
        """The caller's directory, created if needed, or a new one of our own among the artifacts."""
        if requested is None:
            assert worker_state.artifact_store is not None
            path = worker_state.artifact_store.root.resolve() / f"{purpose}-{uuid.uuid4().hex[:8]}"
        else:
            path = Path(requested)
            if not path.is_absolute():
                raise ValidationError("output_dir must be an absolute path", {"output_dir": requested})
        path.mkdir(parents=True, exist_ok=True)
        return cls(path, _files(path))

    def changed(self) -> List[Path]:
        """The files that are new or changed since the directory was opened."""
        return [path for path, state in _files(self.path).items() if self._before.get(path) != state]

    def written(self) -> Dict[str, Any]:
        changed = self.changed()
        return {"output_dir": str(self.path), "saved_paths": [str(path) for path in changed[:_LISTED_FILES]], "saved_file_count": len(changed)}


def _files(root: Path) -> Dict[Path, Tuple[int, int]]:
    found = {}
    for path in sorted(root.rglob("*")):
        if path.is_file():
            info = path.stat()
            found[path] = (info.st_size, info.st_mtime_ns)
    return found
