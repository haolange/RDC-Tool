"""What every worker process keeps while it runs: configuration, artifact store, logs and context records."""

from __future__ import annotations

import contextvars
import logging
import os
import uuid
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from gpu_tool.config import GpuToolConfig
from gpu_tool.context_snapshot import normalize_context_id
from gpu_tool.core.artifact_store import ArtifactStore
from gpu_tool.progress import ProgressReporter

logger = logging.getLogger("gpu_tool.worker")
CURRENT_CONTEXT_ID: contextvars.ContextVar[str | None] = contextvars.ContextVar("gpu_tool_current_context_id", default=None)

config: Optional[GpuToolConfig] = None
# The persisted overrides `config` currently reflects, on top of the environment.
config_overrides: Dict[str, Any] = {}
artifact_store: Optional[ArtifactStore] = None
logs: List[Dict[str, Any]] = []
context_states: Dict[str, Dict[str, Any]] = {}
context_snapshots: Dict[str, Dict[str, Any]] = {}


def current_context_id() -> str:
    return normalize_context_id(CURRENT_CONTEXT_ID.get() or os.environ.get("GPU_TOOL_CONTEXT_ID") or "default")


@dataclass
class ExecutionContext:
    """One operation call: how it arrived, its trace id and progress reporter."""

    transport: str = "core"
    remote: bool = False
    trace_id: str = field(default_factory=lambda: f"trc_{uuid.uuid4().hex[:12]}")
    metadata: Dict[str, Any] = field(default_factory=dict)
    progress_reporter: Optional[ProgressReporter] = None
