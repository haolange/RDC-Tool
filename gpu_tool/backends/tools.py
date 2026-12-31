"""The tools worker: operations that load no vendor library into the process."""

from __future__ import annotations

from types import MappingProxyType

from gpu_tool.backends.operations import android, apple, arm, device, metric, native, nvidia, trace
from gpu_tool.core.operations import artifact, session, system
from gpu_tool.core.worker_runtime import WorkerRuntime

RUNTIME = WorkerRuntime(MappingProxyType({
    module.__name__.rsplit(".", 1)[1]: module
    for module in (android, apple, arm, artifact, device, metric, native, nvidia, session, system, trace)
}))
