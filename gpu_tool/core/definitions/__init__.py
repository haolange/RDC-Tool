"""Canonical public operation definitions, one module per namespace. Catalogs and manuals are generated from them."""

from __future__ import annotations

from gpu_tool.core.definitions import (
    android,
    apple,
    arm,
    artifact,
    buffer,
    capture,
    device,
    event,
    export,
    graph,
    mesh,
    metric,
    native,
    nvidia,
    pipeline,
    renderdoc,
    resource,
    session,
    shader,
    shader_debug,
    system,
    texture,
    trace,
    vfs,
)
from gpu_tool.timeout_policy import execution_budget

# Every operation is named `<namespace>.<action>`; a namespace is one GPU domain, or one vendor's own semantics.
NAMESPACE_TITLES = {
    "capture": "捕获与回放 (Capture & Replay)",
    "session": "会话与上下文 (Session & Context)",
    "event": "事件与命令 (Events & Commands)",
    "graph": "依赖与对比 (Dependencies & Comparison)",
    "pipeline": "管线状态 (Pipeline State)",
    "shader": "Shader 探查与替换 (Shader Inspection & Replacement)",
    "shader_debug": "Shader 单步调试 (Shader Debugging)",
    "resource": "资源 (Resources)",
    "texture": "纹理数据 (Texture Data)",
    "buffer": "Buffer 数据 (Buffer Data)",
    "mesh": "几何数据 (Mesh Data)",
    "metric": "性能度量 (Metrics)",
    "trace": "硬件 Trace (GPU Traces)",
    "device": "设备与能力 (Devices & Capabilities)",
    "export": "导出 (Export)",
    "artifact": "产物 (Artifacts)",
    "vfs": "VFS 导航 (VFS Navigation)",
    "system": "运行时与 Discovery (Runtime & Discovery)",
    "renderdoc": "RenderDoc 远端与抓帧 (RenderDoc Remote & Capture)",
    "nvidia": "NVIDIA Nsight Graphics",
    "android": "Android Perfetto",
    "arm": "Arm Streamline",
    "apple": "Apple Metal 命令行工具 (Metal Command Line Tools)",
    "native": "厂商命令行程序 (Vendor Programs)",
}

OPERATIONS = [operation for module in (
    capture, session, event, graph, pipeline, shader, shader_debug, resource, texture, buffer, mesh, metric, trace, device, export,
    artifact, vfs, system, renderdoc, nvidia, android, arm, apple, native,
) for operation in module.OPERATIONS]

# Namespace and group follow from the name. Every operation is bounded by the same no-progress rule;
# callers choose the budget per request within this published range. `backends` names what can serve the
# operation: RenderDoc unless it says otherwise, and none for operations on GPU Tool's own records.
for _operation in OPERATIONS:
    _operation["namespace"] = _operation["name"].split(".", 1)[0]
    _operation["group"] = NAMESPACE_TITLES[_operation["namespace"]]
    _operation["execution_budget"] = execution_budget()
    _operation.setdefault("backends", ["renderdoc"])
del _operation
