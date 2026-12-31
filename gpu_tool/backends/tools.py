"""The tools worker: operations that load no vendor library into the process."""

from __future__ import annotations

from types import MappingProxyType

from gpu_tool.backends.operations import metric
from gpu_tool.core.operations import artifact, session, system
from gpu_tool.core.worker_runtime import WorkerRuntime

RUNTIME = WorkerRuntime(MappingProxyType({"artifact": artifact, "metric": metric, "session": session, "system": system}))
