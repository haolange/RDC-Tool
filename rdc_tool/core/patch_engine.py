"""
rdc-tool 的 shader patch engine。

在 RenderDoc replay 环境中对 shader 执行源级别修改，管理替换资源，
并跟踪活动 patch 以便干净回滚。每个已应用的 patch 都会被记录，
以便随时恢复原始 shader。

该引擎操作的是从 replay controller 获取的反汇编/反编译 shader 文本。
支持两类 patch 操作：

* **force_full_precision** —— 提升低精度类型并添加 ``precise`` 关键字（HLSL），
  升级精度限定符（GLSL），或移除 ``RelaxedPrecision`` 装饰（SPIR-V assembly）。
* **insert_guard** —— 用 ``isnan`` / ``isinf`` guards 包裹表达式，
  使 NaN 或 Inf 替换为安全的 fallback。

修改后会通过 replay controller（``BuildTargetShader``）重新编译，
并通过 ``ReplaceResource`` 进行热替换。
"""

from __future__ import annotations

import hashlib
import logging
import re
import subprocess
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple

from rdc_tool import native_calls
from rdc_tool.platform import process
from rdc_tool.platform import dxc
from rdc_tool.host_tools import HostToolUnavailableError, resolve_host_tool
from rdc_tool.runtime_paths import cli_runtime_dir
from rdc_tool.models import (
    PatchOp,
    PatchResult,
    PatchSpec,
    ShaderStage,
)

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Lazy renderdoc import（延迟导入）
# ---------------------------------------------------------------------------

_rd_module: Any = None


def _get_rd() -> Any:
    """返回 ``renderdoc`` module，并在需要时延迟导入。

    该 module 仅在 RenderDoc host process 中可用，或当库路径已加入
    ``sys.path``。在模块加载阶段提前导入会影响仅做包探查的工具。
    """
    global _rd_module
    if _rd_module is None:
        import renderdoc as rd  # type: ignore[import-untyped]
        _rd_module = rd
    return _rd_module


# ---------------------------------------------------------------------------
# Internal helpers（内部辅助）
# ---------------------------------------------------------------------------

def _new_id(prefix: str) -> str:
    """生成带 *prefix* 的短唯一标识符。"""
    return f"{prefix}_{uuid.uuid4().hex[:12]}"


# 将字符串枚举 ShaderStage 映射到 renderdoc.ShaderStage C++ enum 的整数值。
_STAGE_TO_RD_INDEX: Dict[ShaderStage, int] = {
    ShaderStage.VS: 0,   # Vertex
    ShaderStage.HS: 1,   # Hull / Tessellation Control
    ShaderStage.DS: 2,   # Domain / Tessellation Evaluation
    ShaderStage.GS: 3,   # Geometry
    ShaderStage.PS: 4,   # Pixel / Fragment
    ShaderStage.CS: 5,   # Compute
}


def _to_rd_stage(stage: ShaderStage) -> Any:
    """将 ``rdc_tool.models.ShaderStage`` 转换为 ``renderdoc.ShaderStage``。

    若 RenderDoc enum 不覆盖该 stage（例如 mesh / amplification shaders），
    将抛出 ``ValueError``。
    """
    rd = _get_rd()
    idx = _STAGE_TO_RD_INDEX.get(stage)
    if idx is None:
        raise ValueError(
            f"Shader stage '{stage.value}' is not supported for patching. "
            f"Supported stages: {sorted(s.value for s in _STAGE_TO_RD_INDEX)}"
        )
    return rd.ShaderStage(idx)


def _shader_id_str(shader_id: Any) -> str:
    """将 ``renderdoc.ResourceId`` 或兼容对象稳定转换为字符串。"""
    return str(shader_id or "")


def _is_null_shader_id(shader_id: Any) -> bool:
    if shader_id is None:
        return True
    text = _shader_id_str(shader_id).strip()
    if text in {"", "0", "ResourceId::0"}:
        return True
    try:
        return shader_id == _get_rd().ResourceId()
    except Exception:
        return False


def _compiler_output_is_fatal(output: Any) -> bool:
    text = str(output or "").strip().lower()
    if not text:
        return False
    fatal_markers = (
        "error:",
        "errors:",
        "fatal:",
        "fatal error",
        "compile error",
        "syntax error",
        "failed",
        "compilation failed",
        "compile failed",
    )
    return any(marker in text for marker in fatal_markers)


def _shader_build_input_provenance(
    data: bytes, *, encoding: str, original_shader_id: Any, target_shader_id: Any,
) -> Dict[str, Any]:
    """Identify the exact BuildTargetShader input, never inferred device code."""
    normalized = str(encoding).strip().lower().replace("_", "")
    is_spirv = normalized in {"spirv", "openglspirv"}
    is_dxil = normalized == "dxil" and data[:4] == b"DXBC"
    header: Dict[str, Any] = {
        "status": "unavailable", "reason": "Build input is source text, not a SPIR-V module."
    }
    if is_spirv:
        header = {"status": "unavailable", "reason": "Invalid or incomplete SPIR-V header."}
        order = {b"\x03\x02\x23\x07": "little", b"\x07\x23\x02\x03": "big"}.get(data[:4])
        if order and len(data) >= 20 and len(data) % 4 == 0:
            words = [int.from_bytes(data[i:i + 4], order) for i in range(0, 20, 4)]
            if words[3] > 0 and words[4] == 0:
                header = {
                    "status": "available", "byte_order": order, "version": words[1],
                    "generator": words[2], "id_bound": words[3], "schema": words[4],
                }
    return {
        "status": "available", "scope": "BuildTargetShader-input", "encoding": str(encoding),
        "original_shader_id": _shader_id_str(original_shader_id),
        "target_shader_id": _shader_id_str(target_shader_id),
        "sha256": hashlib.sha256(data).hexdigest(), "byte_size": len(data),
        "byte_kind": "spirv-module" if is_spirv else "dxil-container" if is_dxil else "source-text", "spirv_header": header,
        "device_binary_observed": False,
    }


def _pipeline_output_resource_ids(pipe: Any) -> Optional[List[str]]:
    get_outputs = getattr(pipe, "GetOutputTargets", None)
    if not callable(get_outputs):
        return None
    outputs = get_outputs() or []
    resource_ids: List[str] = []
    for desc in outputs:
        rid = getattr(desc, "resourceId", None)
        if rid is None:
            resource = getattr(desc, "resource", None)
            rid = getattr(resource, "resourceId", resource) if resource is not None else None
        if _is_null_shader_id(rid):
            continue
        resource_ids.append(_shader_id_str(rid))
    return resource_ids


# ---------------------------------------------------------------------------
# PatchRecord
# ---------------------------------------------------------------------------

@dataclass
class PatchRecord:
    """单个已应用 shader patch 的内部记录。

    保存回滚 patch 与释放 replay controller 分配的替换资源所需信息。
    """

    patch_id: str
    session_id: str
    original_shader_id: Any       # renderdoc.ResourceId
    replacement_shader_id: Any    # renderdoc.ResourceId
    original_shader_hash: str     # SHA-256 of the original source text
    spec: PatchSpec
    created_at: float = field(default_factory=time.time)


# ---------------------------------------------------------------------------
# PatchEngine
# ---------------------------------------------------------------------------

# SPIR-V encodings come in Vulkan and OpenGL flavours; a request names the family.
_ENCODING_FAMILIES: dict[str, frozenset[str]] = {
    "spirvasm": frozenset({"spirvasm", "openglspirvasm"}),
    "spirv": frozenset({"spirv", "openglspirv"}),
}
_SPIRV_ENCODING_NAMES = _ENCODING_FAMILIES["spirvasm"] | _ENCODING_FAMILIES["spirv"]


class PatchEngine:
    """在 RenderDoc replay session 中应用、跟踪并回滚 shader patches。

    Usage::

        engine = PatchEngine()
        result = await engine.apply_patch(
            session_id, event_id, ShaderStage.PS, session_mgr, spec,
        )
        ...
        await engine.revert_patch(session_id, result.patch_id, session_mgr)
    """

    def __init__(self) -> None:
        # patch_id -> PatchRecord
        self._patches: Dict[str, PatchRecord] = {}

    # ------------------------------------------------------------------
    # Public async API（公开异步接口）
    # ------------------------------------------------------------------

    async def apply_patch(
        self,
        session_id: str,
        event_id: int,
        stage: ShaderStage,
        session_manager: Any,
        patch_spec: PatchSpec,
    ) -> PatchResult:
        """将 *patch_spec* 应用到 *event_id* 上 *stage* 绑定的 shader。

        Steps
        -----
        1. 将 replay 导航到 *event_id*。
        2. 读取 pipeline state 并获取绑定的 shader + reflection。
        3. 以最佳可编辑编码反汇编 shader。
        4. 逐个应用 *patch_spec* 中的 ``PatchOp`` 到源码文本。
        5. 通过 ``BuildTargetShader`` 编译修改后的源码。
        6. 使用 ``ReplaceResource`` 热替换 shader。
        7. 记录 patch 以便后续回滚。

        返回 :class:`PatchResult` 表示成功或失败。
        """
        return await native_calls.offload(
            self._apply_patch_sync, session_id, event_id, stage, session_manager, patch_spec,
        )

    def _apply_patch_sync(
        self, session_id: str, event_id: int, stage: ShaderStage,
        session_manager: Any, patch_spec: PatchSpec,
    ) -> PatchResult:
        try:
            controller = session_manager.get_controller(session_id)

            # 1 -- 导航到目标 event
            controller.SetFrameEvent(event_id, True)

            # 2 -- pipeline state 与 shader 标识
            pipe = controller.GetPipelineState()
            rd_stage = _to_rd_stage(stage)
            shader_id = pipe.GetShader(rd_stage)
            refl = pipe.GetShaderReflection(rd_stage)
            output_ids_before = (
                _pipeline_output_resource_ids(pipe)
                if patch_spec.preserve_outputs and stage == ShaderStage.PS
                else None
            )

            if _is_null_shader_id(shader_id):
                return PatchResult(
                    patch_id=patch_spec.patch_id,
                    success=False,
                    error_message=(
                        f"No shader bound at stage {stage.value} "
                        f"for event {event_id}"
                    ),
                    error_code="shader_binding_lookup_failed",
                    error_category="runtime",
                    error_details={
                        "event_id": int(event_id),
                        "stage": stage.value.upper(),
                        "session_id": str(session_id),
                        "failure_stage": "resolve_binding",
                        "replacement_attempted": False,
                        "failure_reason": "stage_unbound",
                        "expected_shader_id": str(patch_spec.target_shader_id or ""),
                        "bound_shader_id": _shader_id_str(shader_id),
                    },
                )

            if patch_spec.target_shader_id and _shader_id_str(shader_id) != str(patch_spec.target_shader_id):
                return PatchResult(
                    patch_id=patch_spec.patch_id,
                    success=False,
                    error_message=(
                        "Current event binding does not match the expected shader identity "
                        f"for stage {stage.value}"
                    ),
                    error_code="shader_binding_lookup_failed",
                    error_category="runtime",
                    error_details={
                        "event_id": int(event_id),
                        "stage": stage.value.upper(),
                        "session_id": str(session_id),
                        "failure_stage": "resolve_binding",
                        "replacement_attempted": False,
                        "failure_reason": "shader_id_mismatch",
                        "expected_shader_id": str(patch_spec.target_shader_id or ""),
                        "bound_shader_id": _shader_id_str(shader_id),
                    },
                )

            if refl is None:
                return PatchResult(
                    patch_id=patch_spec.patch_id,
                    success=False,
                    error_message=(
                        f"No shader bound at stage {stage.value} "
                        f"for event {event_id}"
                    ),
                    error_code="shader_not_bound",
                    error_category="runtime",
                    error_details={
                        "event_id": int(event_id),
                        "stage": stage.value.upper(),
                        "session_id": str(session_id),
                        "failure_stage": "resolve_binding",
                        "replacement_attempted": False,
                        "failure_reason": "reflection_unavailable",
                        "expected_shader_id": str(patch_spec.target_shader_id or ""),
                        "bound_shader_id": _shader_id_str(shader_id),
                    },
                )

            direct_source = str(patch_spec.source_text or "")
            direct_encoding_name = str(patch_spec.source_encoding or "").strip().lower()
            direct_target = str(patch_spec.target or "").strip().lower()
            direct_full_replace = bool(direct_source) and (
                direct_encoding_name in {"hlsl", "glsl"}
                or (
                    bool(re.match(r"^[a-z]{2}_[0-9]", direct_target))
                    and not self._is_raw_dxil_asm_request(str(patch_spec.source_target or ""), direct_encoding_name)
                )
            )
            if direct_full_replace:
                return self._apply_full_source_replace(
                    controller=controller,
                    session_id=session_id,
                    event_id=event_id,
                    stage=stage,
                    rd_stage=rd_stage,
                    shader_id=shader_id,
                    refl=refl,
                    patch_spec=patch_spec,
                    source=direct_source,
                    source_encoding=direct_encoding_name or "hlsl",
                    output_ids_before=output_ids_before,
                )

            # 3 -- 以最佳可编辑编码进行反汇编
            try:
                source, encoding, disasm_target, _ = self._resolve_source(
                    controller,
                    pipe,
                    refl,
                    stage,
                    session_id,
                    requested_target=str(patch_spec.source_target or ""),
                    requested_encoding=str(patch_spec.source_encoding or ""),
                )
            except HostToolUnavailableError as exc:
                return PatchResult(
                    patch_id=patch_spec.patch_id, success=False, error_message=str(exc),
                    error_code="host_tool_unavailable", error_category="capability",
                    error_details={"event_id": int(event_id), "session_id": str(session_id),
                                   "failure_stage": "disassembly", "replacement_attempted": False,
                                   "effects_attempted": False, "context_preserved": True},
                )
            except RuntimeError as exc:
                return PatchResult(
                    patch_id=patch_spec.patch_id,
                    success=False,
                    error_message=str(exc),
                    error_code="shader_disassembly_unavailable",
                    error_category="runtime",
                    error_details={
                        "event_id": int(event_id),
                        "stage": stage.value.upper(),
                        "session_id": str(session_id),
                        "requested_target": str(patch_spec.source_target or ""),
                        "requested_source_encoding": str(patch_spec.source_encoding or ""),
                        "failure_stage": "disassembly",
                        "replacement_attempted": False,
                        "failure_reason": "source_unavailable",
                        "expected_shader_id": str(patch_spec.target_shader_id or ""),
                        "bound_shader_id": _shader_id_str(shader_id),
                    },
                )
            rd = _get_rd()

            if not source:
                return PatchResult(
                    patch_id=patch_spec.patch_id,
                    success=False,
                    error_message=(
                        f"Disassembly returned empty source for "
                        f"target '{disasm_target}'"
                    ),
                    error_code="shader_disassembly_unavailable",
                    error_category="runtime",
                    error_details={
                        "event_id": int(event_id),
                        "stage": stage.value.upper(),
                        "session_id": str(session_id),
                        "disassembly_target": str(disasm_target),
                        "failure_stage": "disassembly",
                        "replacement_attempted": False,
                        "failure_reason": "empty_source",
                        "expected_shader_id": str(patch_spec.target_shader_id or ""),
                        "bound_shader_id": _shader_id_str(shader_id),
                    },
                )

            original_hash = hashlib.sha256(
                source.encode("utf-8"),
            ).hexdigest()
            encoding_name = self._encoding_name(encoding)
            edit_plan = self._edit_plan_for_source(
                encoding_name=encoding_name,
                disassembly_target=str(disasm_target),
                source=source,
            )
            if not bool(edit_plan.get("can_replace")):
                requested_ops = [str(getattr(op, "op", "") or "") for op in patch_spec.ops]
                op_requested = next((op for op in requested_ops if op), "")
                reason = str(edit_plan.get("blocked_reason") or "shader source encoding is not safely replaceable")
                return PatchResult(
                    patch_id=patch_spec.patch_id,
                    original_shader_hash=original_hash,
                    success=False,
                    error_message=reason,
                    error_code="shader_source_target_read_only",
                    error_category="validation",
                    error_details={
                        "event_id": int(event_id),
                        "stage": stage.value.upper(),
                        "session_id": str(session_id),
                        "shader_id": _shader_id_str(shader_id),
                        "encoding": encoding_name,
                        "disassembly_target": str(disasm_target),
                        "edit_plan": edit_plan,
                        "op": op_requested,
                        "agent_text_edit_inputs": ["source_text", "diff_text"],
                        "failure_stage": "validate_edit_plan",
                        "failure_reason": "source_encoding_not_safely_replaceable",
                        "replacement_attempted": False,
                        "context_preserved": True,
                    },
                    source_before_text=source,
                    source_after_text=source,
                    disassembly_target=str(disasm_target),
                    encoding=encoding_name,
                    entry_point=str(getattr(refl, "entryPoint", "") or "main"),
                )
            messages: List[str] = []
            if (self._is_raw_dxil_asm_request(str(disasm_target), str(patch_spec.source_encoding or ""))
                    and not patch_spec.expected_source_hash):
                return PatchResult(
                    patch_id=patch_spec.patch_id, original_shader_hash=original_hash, success=False,
                    error_message=("DXIL ASM replacement requires expected_source_hash from the current disassembly; "
                                   f"current source hash: {original_hash}"),
                    error_code="shader_source_mismatch", error_category="validation",
                    error_details={"failure_stage": "validate_source", "failure_reason": "expected_source_hash_missing",
                                   "actual_source_hash": original_hash,
                                   "replacement_attempted": False, "effects_attempted": False, "context_preserved": True},
                )
            if patch_spec.expected_source_hash and patch_spec.expected_source_hash != original_hash:
                return PatchResult(
                    patch_id=patch_spec.patch_id,
                    original_shader_hash=original_hash,
                    success=False,
                    error_message=("Current shader source hash does not match expected_source_hash; "
                                   f"expected {patch_spec.expected_source_hash}, current {original_hash}"),
                    error_code="shader_source_mismatch",
                    error_category="validation",
                    error_details={
                        "event_id": int(event_id),
                        "stage": stage.value.upper(),
                        "session_id": str(session_id),
                        "shader_id": _shader_id_str(shader_id),
                        "expected_source_hash": str(patch_spec.expected_source_hash),
                        "actual_source_hash": original_hash,
                        "disassembly_target": str(disasm_target),
                        "failure_stage": "validate_source",
                        "failure_reason": "source_hash_mismatch",
                        "replacement_attempted": False,
                        "context_preserved": True,
                    },
                    source_before_text=source,
                    source_after_text=source,
                    disassembly_target=str(disasm_target),
                    encoding=encoding_name,
                    entry_point=str(getattr(refl, "entryPoint", "") or "main"),
                )

            # 4 -- 顺序应用每个 PatchOp
            modified = source
            if patch_spec.source_text:
                modified = patch_spec.source_text
                messages.append("Applied source_text replacement.")
            elif patch_spec.diff_text:
                try:
                    modified, diff_notes = self._apply_unified_diff(source, patch_spec.diff_text)
                except ValueError as exc:
                    return PatchResult(
                        patch_id=patch_spec.patch_id,
                        original_shader_hash=original_hash,
                        success=False,
                        error_message=f"Failed to apply diff_text: {exc}",
                        error_code="shader_patch_diff_failed",
                        error_category="validation",
                        error_details={
                            "event_id": int(event_id),
                            "stage": stage.value.upper(),
                            "session_id": str(session_id),
                            "shader_id": _shader_id_str(shader_id),
                            "disassembly_target": str(disasm_target),
                            "failure_stage": "apply_patch",
                            "failure_reason": "diff_apply_failed",
                            "replacement_attempted": False,
                            "context_preserved": True,
                        },
                        source_before_text=source,
                        source_after_text=source,
                        disassembly_target=str(disasm_target),
                        encoding=encoding_name,
                        entry_point=str(getattr(refl, "entryPoint", "") or "main"),
                    )
                messages.append("Applied diff_text replacement.")
                messages.extend(diff_notes)
            else:
                for op in patch_spec.ops:
                    supported_ops = {"force_full_precision", "insert_guard"}
                    if op.op not in supported_ops:
                        return PatchResult(
                            patch_id=patch_spec.patch_id,
                            original_shader_hash=original_hash,
                            success=False,
                            error_message=(
                                "Unsupported shader patch op. Use force_full_precision, "
                                "insert_guard, source_text, or diff_text."
                            ),
                            error_code="validation_error",
                            error_category="validation",
                            error_details={
                                "unsupported_op": str(op.op),
                                "supported_ops": sorted(supported_ops),
                                "agent_text_edit_inputs": ["source_text", "diff_text"],
                                "failure_stage": "validate_patch_ops",
                                "failure_reason": "unsupported_patch_op",
                            },
                            source_before_text=source,
                            source_after_text=source,
                            disassembly_target=str(disasm_target),
                            encoding=encoding_name,
                                entry_point=str(getattr(refl, "entryPoint", "") or "main"),
                            )
                    missing_guard_expr = op.op == "insert_guard" and not str(op.guard_expr or "").strip()
                    if op.op not in set(edit_plan.get("allowed_ops") or []) and not missing_guard_expr:
                        return PatchResult(
                            patch_id=patch_spec.patch_id,
                            original_shader_hash=original_hash,
                            success=False,
                            error_message=(
                                f"{op.op} is not supported for shader source encoding "
                                f"'{encoding_name}'."
                            ),
                            error_code="shader_patch_op_unsupported_for_encoding",
                            error_category="validation",
                            error_details={
                                "op": str(op.op),
                                "encoding": encoding_name,
                                "disassembly_target": str(disasm_target),
                                "edit_plan": edit_plan,
                                "supported_ops": list(edit_plan.get("allowed_ops") or []),
                                "agent_text_edit_inputs": ["source_text", "diff_text"],
                                "failure_stage": "validate_patch_ops",
                                "failure_reason": "unsupported_patch_op_for_encoding",
                                "replacement_attempted": False,
                                "context_preserved": True,
                            },
                            source_before_text=source,
                            source_after_text=source,
                            disassembly_target=str(disasm_target),
                            encoding=encoding_name,
                            entry_point=str(getattr(refl, "entryPoint", "") or "main"),
                        )
                    if op.op == "insert_guard":
                        if not str(op.guard_expr or "").strip():
                            return PatchResult(
                                patch_id=patch_spec.patch_id,
                                original_shader_hash=original_hash,
                                success=False,
                                error_message="insert_guard requires guard_expr.",
                                error_code="validation_error",
                                error_category="validation",
                                error_details={
                                    "op": "insert_guard",
                                    "missing": ["guard_expr"],
                                    "failure_stage": "validate_patch_ops",
                                    "failure_reason": "missing_guard_expr",
                                },
                                source_before_text=source,
                                source_after_text=source,
                                disassembly_target=str(disasm_target),
                                encoding=encoding_name,
                                entry_point=str(getattr(refl, "entryPoint", "") or "main"),
                            )
                        if "spirv" in encoding_name or "spv" in encoding_name:
                            return PatchResult(
                                patch_id=patch_spec.patch_id,
                                original_shader_hash=original_hash,
                                success=False,
                                error_message=(
                                    "insert_guard is a source-level HLSL/GLSL NaN/Inf guard. "
                                    "For SPIR-V ASM, provide source_text or diff_text."
                                ),
                                error_code="shader_patch_op_unsupported_for_encoding",
                                error_category="validation",
                                error_details={
                                    "op": "insert_guard",
                                    "encoding": encoding_name,
                                    "supported_encodings": ["hlsl", "glsl"],
                                    "agent_text_edit_inputs": ["source_text", "diff_text"],
                                    "failure_stage": "validate_patch_ops",
                                    "failure_reason": "unsupported_encoding_for_insert_guard",
                                },
                                source_before_text=source,
                                source_after_text=source,
                                disassembly_target=str(disasm_target),
                                encoding=encoding_name,
                                entry_point=str(getattr(refl, "entryPoint", "") or "main"),
                            )
                    if op.op == "force_full_precision" and ("spirv" in encoding_name or "spv" in encoding_name):
                        precision_matches = self._collect_spirv_precision_targets(
                            modified,
                            op.variables,
                        )
                        if precision_matches:
                            matched_lines = ", ".join(
                                str(line_no) for line_no, _ in precision_matches[:12]
                            )
                            if len(precision_matches) > 12:
                                matched_lines = f"{matched_lines}, ..."
                            messages.append(
                                f"force_full_precision matched {len(precision_matches)} RelaxedPrecision line(s)"
                                f" at {matched_lines}",
                            )
                        elif op.variables:
                            messages.append(
                                "force_full_precision matched no RelaxedPrecision lines for variables: "
                                + ", ".join(str(item) for item in op.variables),
                            )
                    modified = self._apply_op(modified, encoding_name, op)

            if modified == source and not (self._is_raw_dxil_asm_request(str(disasm_target), "")
                                           and (patch_spec.source_text or patch_spec.diff_text)):
                logger.warning(
                    "Patch %s: operations produced no changes to the shader "
                    "source (stage=%s, event=%d)",
                    patch_spec.patch_id, stage.value, event_id,
                )
                messages.append(
                    "Patch operations produced no source changes before recompilation.",
                )
                return PatchResult(
                    patch_id=patch_spec.patch_id,
                    applied_to_shader_hash=original_hash,
                    original_shader_hash=original_hash,
                    success=True,
                    messages=messages,
                    source_before_text=source,
                    source_after_text=modified,
                    disassembly_target=str(disasm_target),
                    encoding=encoding_name,
                    entry_point=str(getattr(refl, "entryPoint", "") or "main"),
                )

            # 5 -- 编译修改后的源码
            entry_point = refl.entryPoint if refl.entryPoint else "main"
            compile_flags = self._build_compile_flags(refl)
            compile_flag_payload = self._compile_flag_payload(compile_flags)
            try:
                source_bytes = self._source_bytes_for_build(
                    modified,
                    encoding_name,
                    str(disasm_target),
                )
            except (HostToolUnavailableError, dxc.DxcError) as exc:
                missing = isinstance(exc, HostToolUnavailableError)
                stage_name = getattr(exc, "stage", "toolchain")
                return PatchResult(
                    patch_id=patch_spec.patch_id, original_shader_hash=original_hash, success=False,
                    error_message=str(exc),
                    error_code="host_tool_unavailable" if missing else f"shader_{stage_name}_failed",
                    error_category="capability" if missing else "validation",
                    error_details={"event_id": int(event_id), "stage": stage.value.upper(), "session_id": str(session_id),
                                   "failure_stage": stage_name, "diagnostics": getattr(exc, "diagnostics", str(exc)),
                                   "line": getattr(exc, "line", None), "replacement_attempted": False,
                                   "effects_attempted": False, "context_preserved": True},
                    source_before_text=source, source_after_text=modified,
                    disassembly_target=str(disasm_target), encoding=encoding_name, entry_point=str(entry_point),
                )
            except RuntimeError as exc:
                return PatchResult(
                    patch_id=patch_spec.patch_id,
                    original_shader_hash=original_hash,
                    success=False,
                    error_message=str(exc),
                    error_code="shader_build_failed",
                    error_category="runtime",
                    error_details={
                        "event_id": int(event_id),
                        "stage": stage.value.upper(),
                        "session_id": str(session_id),
                        "shader_id": _shader_id_str(shader_id),
                        "entry_point": str(entry_point),
                        "encoding": encoding_name,
                        "disassembly_target": str(disasm_target),
                        "compile_flags": compile_flag_payload,
                        "failure_stage": "build",
                        "failure_reason": "spirv_assembly_failed",
                        "replacement_attempted": False,
                        "context_preserved": True,
                    },
                    messages=messages,
                    source_before_text=source,
                    source_after_text=modified,
                    disassembly_target=str(disasm_target),
                    encoding=encoding_name,
                    entry_point=str(entry_point),
                    compile_flags=compile_flag_payload,
                )
            try:
                new_id, errors = controller.BuildTargetShader(
                    entry_point,
                    encoding,
                    source_bytes,
                    compile_flags,
                    rd_stage,
                )
            except Exception as exc:
                return PatchResult(
                    patch_id=patch_spec.patch_id,
                    original_shader_hash=original_hash,
                    success=False,
                    error_message=f"BuildTargetShader failed: {exc}",
                    error_code="shader_build_runtime_error",
                    error_category="runtime",
                    error_details={
                        "event_id": int(event_id),
                        "stage": stage.value.upper(),
                        "session_id": str(session_id),
                        "shader_id": _shader_id_str(shader_id),
                        "entry_point": str(entry_point),
                        "encoding": encoding_name,
                        "disassembly_target": str(disasm_target),
                        "compile_flags": compile_flag_payload,
                        "exception_type": type(exc).__name__,
                        "failure_stage": "build",
                        "failure_reason": "build_runtime_error",
                        "replacement_attempted": False,
                        "context_preserved": True,
                    },
                    messages=messages,
                )

            if errors:
                # 区分硬失败（null resource）与仅有警告
                # （资源已分配但 compiler 输出诊断信息）。
                if _is_null_shader_id(new_id) or _compiler_output_is_fatal(errors):
                    if not _is_null_shader_id(new_id):
                        try:
                            controller.FreeTargetResource(new_id)
                        except Exception:
                            logger.debug(
                                "Failed to free replacement resource after shader build diagnostics failure",
                                exc_info=True,
                            )
                    return PatchResult(
                        patch_id=patch_spec.patch_id,
                        original_shader_hash=original_hash,
                        success=False,
                        error_message=f"Shader build failed: {errors}",
                        error_code="shader_build_failed",
                        error_category="runtime",
                        error_details={
                            "event_id": int(event_id),
                            "stage": stage.value.upper(),
                            "session_id": str(session_id),
                            "shader_id": _shader_id_str(shader_id),
                            "entry_point": str(entry_point),
                            "encoding": encoding_name,
                            "disassembly_target": str(disasm_target),
                            "compile_flags": compile_flag_payload,
                            "compiler_output": str(errors),
                            "failure_stage": "build",
                            "failure_reason": "compiler_failed",
                            "replacement_attempted": False,
                            "cleanup_attempted": not _is_null_shader_id(new_id),
                            "context_preserved": True,
                        },
                        messages=messages,
                        source_before_text=source,
                        source_after_text=modified,
                        disassembly_target=str(disasm_target),
                        encoding=encoding_name,
                        entry_point=str(entry_point),
                        compile_flags=compile_flag_payload,
                    )
                # 非致命警告 —— 记录日志并继续。
                logger.warning(
                    "Shader build for patch %s produced warnings: %s",
                    patch_spec.patch_id, errors,
                )
                messages.append(str(errors))

            if patch_spec.build_only:
                build_input = _shader_build_input_provenance(
                    source_bytes, encoding=encoding_name, original_shader_id=shader_id, target_shader_id=new_id,
                )
                controller.FreeTargetResource(new_id)
                return PatchResult(
                    patch_id=patch_spec.patch_id,
                    applied_to_shader_hash=hashlib.sha256(modified.encode("utf-8")).hexdigest(),
                    original_shader_hash=original_hash,
                    success=True,
                    messages=messages,
                    source_before_text=source,
                    source_after_text=modified,
                    disassembly_target=str(disasm_target),
                    encoding=encoding_name,
                    entry_point=str(entry_point),
                    compile_flags=compile_flag_payload,
                    build_input=build_input,
                    build_input_bytes=source_bytes,
                )

            # 6 -- 热替换资源
            try:
                controller.ReplaceResource(shader_id, new_id)
            except Exception as exc:
                try:
                    controller.FreeTargetResource(new_id)
                except Exception:
                    logger.debug(
                        "Failed to free replacement resource after ReplaceResource failure",
                        exc_info=True,
                    )
                return PatchResult(
                    patch_id=patch_spec.patch_id,
                    original_shader_hash=original_hash,
                    success=False,
                    error_message=f"ReplaceResource failed: {exc}",
                    error_code="shader_replace_apply_failed",
                    error_category="runtime",
                    error_details={
                        "event_id": int(event_id),
                        "stage": stage.value.upper(),
                        "session_id": str(session_id),
                        "shader_id": _shader_id_str(shader_id),
                        "replacement_shader_id": _shader_id_str(new_id),
                        "entry_point": str(entry_point),
                        "encoding": encoding_name,
                        "compile_flags": compile_flag_payload,
                        "exception_type": type(exc).__name__,
                        "failure_stage": "apply_replacement",
                        "failure_reason": "replace_resource_failed",
                        "replacement_attempted": True,
                        "cleanup_attempted": True,
                        "context_preserved": True,
                    },
                    messages=messages,
                    source_before_text=source,
                    source_after_text=modified,
                    disassembly_target=str(disasm_target),
                    encoding=encoding_name,
                    entry_point=str(entry_point),
                    compile_flags=compile_flag_payload,
                )

            try:
                controller.SetFrameEvent(event_id, True)
            except Exception as exc:
                try:
                    controller.RemoveReplacement(shader_id)
                except Exception:
                    logger.debug(
                        "Failed to remove replacement after rebind failure",
                        exc_info=True,
                    )
                try:
                    controller.FreeTargetResource(new_id)
                except Exception:
                    logger.debug(
                        "Failed to free replacement resource after rebind failure",
                        exc_info=True,
                    )
                return PatchResult(
                    patch_id=patch_spec.patch_id,
                    original_shader_hash=original_hash,
                    success=False,
                    error_message=f"Replacement applied but rebind failed: {exc}",
                    error_code="shader_replace_rebind_failed",
                    error_category="runtime",
                    error_details={
                        "event_id": int(event_id),
                        "stage": stage.value.upper(),
                        "session_id": str(session_id),
                        "shader_id": _shader_id_str(shader_id),
                        "replacement_shader_id": _shader_id_str(new_id),
                        "entry_point": str(entry_point),
                        "encoding": encoding_name,
                        "compile_flags": compile_flag_payload,
                        "exception_type": type(exc).__name__,
                        "failure_stage": "rebind_event",
                        "failure_reason": "set_frame_event_failed",
                        "replacement_attempted": True,
                        "cleanup_attempted": True,
                        "context_preserved": True,
                    },
                    messages=messages,
                    source_before_text=source,
                    source_after_text=modified,
                    disassembly_target=str(disasm_target),
                    encoding=encoding_name,
                    entry_point=str(entry_point),
                    compile_flags=compile_flag_payload,
                )

            output_ids_after = (
                _pipeline_output_resource_ids(controller.GetPipelineState())
                if patch_spec.preserve_outputs and stage == ShaderStage.PS
                else None
            )
            if output_ids_before:
                try:
                    controller.SetFrameEvent(event_id, True)
                    output_ids_after_second = _pipeline_output_resource_ids(controller.GetPipelineState())
                    if output_ids_after_second is not None:
                        output_ids_after = output_ids_after_second
                except Exception:
                    logger.debug(
                        "Second output preservation probe failed after shader replacement",
                        exc_info=True,
                    )
            if output_ids_before and output_ids_after == []:
                try:
                    controller.RemoveReplacement(shader_id)
                except Exception:
                    logger.debug(
                        "Failed to remove replacement after output preservation failure",
                        exc_info=True,
                    )
                try:
                    controller.FreeTargetResource(new_id)
                except Exception:
                    logger.debug(
                        "Failed to free replacement resource after output preservation failure",
                        exc_info=True,
                    )
                try:
                    controller.SetFrameEvent(event_id, True)
                except Exception:
                    logger.debug(
                        "Failed to rebind original event after output preservation failure",
                        exc_info=True,
                    )
                return PatchResult(
                    patch_id=patch_spec.patch_id,
                    original_shader_hash=original_hash,
                    success=False,
                    error_message="Replacement removed all framebuffer output targets for the target event",
                    error_code="shader_replace_preserve_outputs_failed",
                    error_category="runtime",
                    error_details={
                        "event_id": int(event_id),
                        "stage": stage.value.upper(),
                        "session_id": str(session_id),
                        "shader_id": _shader_id_str(shader_id),
                        "replacement_shader_id": _shader_id_str(new_id),
                        "entry_point": str(entry_point),
                        "encoding": encoding_name,
                        "compile_flags": compile_flag_payload,
                        "failure_stage": "preserve_outputs",
                        "failure_reason": "event_output_targets_missing_after_replacement",
                        "output_targets_before": list(output_ids_before or []),
                        "output_targets_after": list(output_ids_after or []),
                        "replacement_attempted": True,
                        "cleanup_attempted": True,
                        "context_preserved": True,
                    },
                    messages=messages,
                    source_before_text=source,
                    source_after_text=modified,
                    disassembly_target=str(disasm_target),
                    encoding=encoding_name,
                    entry_point=str(entry_point),
                    compile_flags=compile_flag_payload,
                )

            applied_hash = hashlib.sha256(
                modified.encode("utf-8"),
            ).hexdigest()

            # 7 -- 记录以便未来回滚
            record = PatchRecord(
                patch_id=patch_spec.patch_id,
                session_id=session_id,
                original_shader_id=shader_id,
                replacement_shader_id=new_id,
                original_shader_hash=original_hash,
                spec=patch_spec,
            )
            self._patches[patch_spec.patch_id] = record

            logger.info(
                "Applied patch %s to shader %s (stage=%s, event=%d, "
                "encoding=%s)",
                patch_spec.patch_id, shader_id, stage.value, event_id,
                encoding_name,
            )

            return PatchResult(
                patch_id=patch_spec.patch_id,
                applied_to_shader_hash=applied_hash,
                original_shader_hash=original_hash,
                success=True,
                messages=messages,
                source_before_text=source,
                source_after_text=modified,
                disassembly_target=str(disasm_target),
                encoding=encoding_name,
                entry_point=str(entry_point),
                compile_flags=compile_flag_payload,
                build_input=_shader_build_input_provenance(
                    source_bytes, encoding=encoding_name, original_shader_id=shader_id, target_shader_id=new_id,
                ),
                build_input_bytes=source_bytes,
            )

        except Exception as exc:
            logger.exception(
                "apply_patch failed for patch %s", patch_spec.patch_id,
            )
            return PatchResult(
                patch_id=patch_spec.patch_id,
                success=False,
                error_message=str(exc),
                error_code="shader_replace_runtime_error",
                error_category="runtime",
                error_details={
                    "event_id": int(event_id),
                    "stage": stage.value.upper(),
                    "patch_id": patch_spec.patch_id,
                    "exception_type": type(exc).__name__,
                    "failure_stage": "runtime",
                    "failure_reason": type(exc).__name__,
                },
                source_before_text=source if 'source' in locals() else "",
                source_after_text=modified if 'modified' in locals() else "",
                disassembly_target=str(disasm_target) if 'disasm_target' in locals() else "",
                encoding=encoding_name if 'encoding_name' in locals() else "",
                entry_point=str(entry_point) if 'entry_point' in locals() else "",
                compile_flags=compile_flag_payload if 'compile_flag_payload' in locals() else [],
            )

    def _apply_full_source_replace(
        self,
        *,
        controller: Any,
        session_id: str,
        event_id: int,
        stage: ShaderStage,
        rd_stage: Any,
        shader_id: Any,
        refl: Any,
        patch_spec: PatchSpec,
        source: str,
        source_encoding: str,
        output_ids_before: Optional[List[str]],
    ) -> PatchResult:
        encoding_name = str(source_encoding or "hlsl").strip().lower() or "hlsl"
        supported_encodings = list(controller.GetTargetShaderEncodings() or []) if hasattr(controller, "GetTargetShaderEncodings") else []
        encoding = self._find_requested_encoding(supported_encodings, encoding_name)
        edit_plan = self._edit_plan_for_source(
            encoding_name=encoding_name,
            disassembly_target=str(patch_spec.target or encoding_name.upper()),
            source=source,
        )
        edit_plan.update(
            {
                "input_kind": "user_full_source",
                "captured_source_editable": False,
                "runtime_full_replace_supported": encoding is not None,
                "can_replace": encoding is not None,
                "can_build": encoding is not None,
                "allowed_edit_inputs": ["source_text", "source_path"],
                "recommended_next_tool": "rd.shader.edit_and_replace" if encoding is not None else "rd.shader.compile",
            }
        )
        # Match rd.shader.get_source: RenderDoc guarantees that files[0] is the
        # captured entry source. Filenames are never read from the host, and an
        # empty entry file must not be replaced by an arbitrary nonempty include.
        original_source = ""
        source_unavailable_reason = "Captured entry source is unavailable."
        try:
            debug_info = getattr(refl, "debugInfo", None)
            files = getattr(debug_info, "files", None)
            if files:
                contents = getattr(files[0], "contents", None)
                if isinstance(contents, str) and contents.strip():
                    original_source = contents
        except Exception as exc:
            source_unavailable_reason = f"Captured entry source could not be read ({type(exc).__name__})."
        original_hash = hashlib.sha256(original_source.encode("utf-8")).hexdigest() if original_source else ""
        if patch_spec.expected_source_hash and patch_spec.expected_source_hash != original_hash:
            return PatchResult(
                patch_id=patch_spec.patch_id,
                original_shader_hash=original_hash,
                success=False,
                error_message=(("Current shader source hash does not match expected_source_hash; "
                                f"expected {patch_spec.expected_source_hash}, current {original_hash}") if original_source
                               else "Cannot verify expected_source_hash: " + source_unavailable_reason),
                error_code="shader_source_mismatch",
                error_category="validation",
                error_details={
                    "event_id": int(event_id), "stage": stage.value.upper(), "session_id": str(session_id),
                    "shader_id": _shader_id_str(shader_id), "expected_source_hash": str(patch_spec.expected_source_hash),
                    "actual_source_hash": original_hash, "failure_stage": "validate_source",
                    "failure_reason": "source_hash_mismatch" if original_source else "source_hash_unavailable",
                    "replacement_attempted": False, "context_preserved": True,
                },
                source_before_text=original_source, source_after_text=source,
                edit_plan=edit_plan, encoding=encoding_name,
            )
        entry_point = str(patch_spec.entry or getattr(refl, "entryPoint", "") or "main")
        if encoding is None:
            return PatchResult(
                patch_id=patch_spec.patch_id,
                original_shader_hash=original_hash,
                success=False,
                error_message=f"Replay backend does not support {encoding_name.upper()} full-source replacement.",
                error_code="shader_compile_encoding_unsupported",
                error_category="validation",
                error_details={
                    "event_id": int(event_id),
                    "stage": stage.value.upper(),
                    "session_id": str(session_id),
                    "shader_id": _shader_id_str(shader_id),
                    "requested_source_encoding": encoding_name,
                    "supported_source_encodings": [self._encoding_name(item) for item in supported_encodings],
                    "target": str(patch_spec.target or ""),
                    "edit_plan": edit_plan,
                    "failure_stage": "validate_compile_input",
                    "failure_reason": "source_encoding_unsupported_for_full_replace",
                    "replacement_attempted": False,
                    "context_preserved": True,
                },
                source_after_text=source,
                disassembly_target=str(patch_spec.target or encoding_name.upper()),
                encoding=encoding_name,
                entry_point=entry_point,
            )

        compile_flags = self._build_compile_flags(refl)
        compile_flag_payload = self._compile_flag_payload(compile_flags)
        messages = ["Applied full source replacement input."]
        if not original_source:
            messages.append(source_unavailable_reason + " original_shader_hash is unknown (empty string).")
        source_bytes = source.encode("utf-8")
        try:
            new_id, errors = controller.BuildTargetShader(
                entry_point,
                encoding,
                source_bytes,
                compile_flags,
                rd_stage,
            )
        except Exception as exc:
            return PatchResult(
                patch_id=patch_spec.patch_id,
                original_shader_hash=original_hash,
                success=False,
                error_message=f"BuildTargetShader failed: {exc}",
                error_code="shader_build_runtime_error",
                error_category="runtime",
                error_details={
                    "event_id": int(event_id),
                    "stage": stage.value.upper(),
                    "session_id": str(session_id),
                    "shader_id": _shader_id_str(shader_id),
                    "entry_point": entry_point,
                    "encoding": encoding_name,
                    "target": str(patch_spec.target or ""),
                    "compile_flags": compile_flag_payload,
                    "failure_stage": "build",
                    "failure_reason": "build_runtime_error",
                    "replacement_attempted": False,
                    "context_preserved": True,
                },
                messages=messages,
                source_after_text=source,
                disassembly_target=str(patch_spec.target or encoding_name.upper()),
                encoding=encoding_name,
                entry_point=entry_point,
                compile_flags=compile_flag_payload,
            )

        if errors and (_is_null_shader_id(new_id) or _compiler_output_is_fatal(errors)):
            cleanup_attempted = False
            if not _is_null_shader_id(new_id):
                cleanup_attempted = True
                try:
                    controller.FreeTargetResource(new_id)
                except Exception:
                    logger.debug("Failed to free replacement resource after shader build failure", exc_info=True)
            return PatchResult(
                patch_id=patch_spec.patch_id,
                original_shader_hash=original_hash,
                success=False,
                error_message=f"Shader build failed: {errors}",
                error_code="shader_build_failed",
                error_category="runtime",
                error_details={
                    "event_id": int(event_id),
                    "stage": stage.value.upper(),
                    "session_id": str(session_id),
                    "shader_id": _shader_id_str(shader_id),
                    "entry_point": entry_point,
                    "encoding": encoding_name,
                    "target": str(patch_spec.target or ""),
                    "compile_flags": compile_flag_payload,
                    "compiler_output": str(errors),
                    "failure_stage": "build",
                    "failure_reason": "compiler_failed",
                    "replacement_attempted": False,
                    "cleanup_attempted": cleanup_attempted,
                    "context_preserved": True,
                },
                messages=messages,
                source_after_text=source,
                disassembly_target=str(patch_spec.target or encoding_name.upper()),
                encoding=encoding_name,
                entry_point=entry_point,
                compile_flags=compile_flag_payload,
            )
        if errors:
            messages.append(str(errors))

        try:
            controller.ReplaceResource(shader_id, new_id)
        except Exception as exc:
            try:
                controller.FreeTargetResource(new_id)
            except Exception:
                logger.debug("Failed to free replacement resource after ReplaceResource failure", exc_info=True)
            return PatchResult(
                patch_id=patch_spec.patch_id,
                original_shader_hash=original_hash,
                success=False,
                error_message=f"ReplaceResource failed: {exc}",
                error_code="shader_replace_apply_failed",
                error_category="runtime",
                error_details={
                    "event_id": int(event_id),
                    "stage": stage.value.upper(),
                    "session_id": str(session_id),
                    "shader_id": _shader_id_str(shader_id),
                    "replacement_shader_id": _shader_id_str(new_id),
                    "entry_point": entry_point,
                    "encoding": encoding_name,
                    "target": str(patch_spec.target or ""),
                    "compile_flags": compile_flag_payload,
                    "failure_stage": "apply_replacement",
                    "failure_reason": "replace_resource_failed",
                    "replacement_attempted": True,
                    "cleanup_attempted": True,
                    "context_preserved": True,
                },
                messages=messages,
                source_after_text=source,
                disassembly_target=str(patch_spec.target or encoding_name.upper()),
                encoding=encoding_name,
                entry_point=entry_point,
                compile_flags=compile_flag_payload,
            )

        try:
            controller.SetFrameEvent(event_id, True)
        except Exception as exc:
            try:
                controller.RemoveReplacement(shader_id)
                controller.FreeTargetResource(new_id)
            except Exception:
                logger.debug("Failed to clean replacement after rebind failure", exc_info=True)
            return PatchResult(
                patch_id=patch_spec.patch_id,
                original_shader_hash=original_hash,
                success=False,
                error_message=f"Replacement applied but rebind failed: {exc}",
                error_code="shader_replace_rebind_failed",
                error_category="runtime",
                error_details={
                    "event_id": int(event_id),
                    "stage": stage.value.upper(),
                    "session_id": str(session_id),
                    "shader_id": _shader_id_str(shader_id),
                    "replacement_shader_id": _shader_id_str(new_id),
                    "failure_stage": "rebind_event",
                    "failure_reason": "set_frame_event_failed",
                    "replacement_attempted": True,
                    "cleanup_attempted": True,
                    "context_preserved": True,
                },
                messages=messages,
                source_after_text=source,
                disassembly_target=str(patch_spec.target or encoding_name.upper()),
                encoding=encoding_name,
                entry_point=entry_point,
                compile_flags=compile_flag_payload,
            )

        output_ids_after = _pipeline_output_resource_ids(controller.GetPipelineState()) if patch_spec.preserve_outputs and stage == ShaderStage.PS else None
        if output_ids_before and output_ids_after == []:
            try:
                controller.RemoveReplacement(shader_id)
                controller.FreeTargetResource(new_id)
            except Exception:
                logger.debug("Failed to clean replacement after output preservation failure", exc_info=True)
            return PatchResult(
                patch_id=patch_spec.patch_id,
                original_shader_hash=original_hash,
                success=False,
                error_message="Replacement removed all framebuffer output targets for the target event",
                error_code="shader_replace_preserve_outputs_failed",
                error_category="runtime",
                error_details={
                    "event_id": int(event_id),
                    "stage": stage.value.upper(),
                    "session_id": str(session_id),
                    "shader_id": _shader_id_str(shader_id),
                    "replacement_shader_id": _shader_id_str(new_id),
                    "output_targets_before": list(output_ids_before or []),
                    "output_targets_after": list(output_ids_after or []),
                    "failure_stage": "preserve_outputs",
                    "failure_reason": "event_output_targets_missing_after_replacement",
                    "replacement_attempted": True,
                    "cleanup_attempted": True,
                    "context_preserved": True,
                },
                messages=messages,
                source_after_text=source,
                disassembly_target=str(patch_spec.target or encoding_name.upper()),
                encoding=encoding_name,
                entry_point=entry_point,
                compile_flags=compile_flag_payload,
            )

        applied_hash = hashlib.sha256(source.encode("utf-8")).hexdigest()
        self._patches[patch_spec.patch_id] = PatchRecord(
            patch_id=patch_spec.patch_id,
            session_id=session_id,
            original_shader_id=shader_id,
            replacement_shader_id=new_id,
            original_shader_hash=original_hash,
            spec=patch_spec,
        )
        return PatchResult(
            patch_id=patch_spec.patch_id,
            applied_to_shader_hash=applied_hash,
            original_shader_hash=original_hash,
            success=True,
            messages=messages,
            source_before_text=original_source,
            source_after_text=source,
            edit_plan=edit_plan,
            disassembly_target=str(patch_spec.target or encoding_name.upper()),
            encoding=encoding_name,
            entry_point=entry_point,
            compile_flags=compile_flag_payload,
            build_input=_shader_build_input_provenance(
                source_bytes, encoding=encoding_name, original_shader_id=shader_id, target_shader_id=new_id,
            ),
            build_input_bytes=source_bytes,
        )

    async def revert_patch(
        self,
        session_id: str,
        patch_id: str,
        session_manager: Any,
    ) -> bool:
        """回滚先前应用的 patch。

        移除资源替换、释放已编译的替换资源，并删除内部记录。

        成功返回 ``True``；若 patch 不存在或回滚失败则返回 ``False``。
        """
        return await native_calls.offload(self._revert_patch_sync, session_id, patch_id, session_manager)

    def _revert_patch_sync(self, session_id: str, patch_id: str, session_manager: Any) -> bool:
        record = self._patches.get(patch_id)
        if record is None:
            logger.warning("revert_patch: patch %s not found", patch_id)
            return False

        if record.session_id != session_id:
            logger.warning(
                "revert_patch: patch %s belongs to session %s, not %s",
                patch_id, record.session_id, session_id,
            )
            return False

        try:
            controller = session_manager.get_controller(session_id)
            controller.RemoveReplacement(record.original_shader_id)
            target_event_id = int(getattr(record.spec, "target_event_id", 0) or 0)
            if target_event_id > 0:
                controller.SetFrameEvent(target_event_id, True)
            controller.FreeTargetResource(record.replacement_shader_id)
            del self._patches[patch_id]
            logger.info("Reverted patch %s", patch_id)
            return True
        except Exception:
            logger.exception("Failed to revert patch %s", patch_id)
            return False

    async def revert_all(
        self,
        session_id: str,
        session_manager: Any,
    ) -> int:
        """回滚 *session_id* 的所有活动 patch。

        返回成功回滚的 patch 数量。回滚失败的 patch 会记录日志，
        但不会阻止其它 patch 的回滚尝试。
        """
        target_ids = [
            pid for pid, rec in self._patches.items()
            if rec.session_id == session_id
        ]
        reverted = 0
        for pid in target_ids:
            if await self.revert_patch(session_id, pid, session_manager):
                reverted += 1
        if reverted:
            logger.info(
                "Reverted %d / %d patches for session %s",
                reverted, len(target_ids), session_id,
            )
        return reverted

    def list_patches(
        self,
        session_id: Optional[str] = None,
    ) -> List[PatchSpec]:
        """返回所有活动 patch 的 :class:`PatchSpec`。

        若提供 *session_id*，则仅返回该 session 的 patch。
        """
        return [
            rec.spec
            for rec in self._patches.values()
            if session_id is None or rec.session_id == session_id
        ]

    # ------------------------------------------------------------------
    # Patch-op dispatch（PatchOp 分派）
    # ------------------------------------------------------------------

    def _apply_op(
        self,
        source: str,
        encoding_name: str,
        op: PatchOp,
    ) -> str:
        """将单个 :class:`PatchOp` 分派到对应处理器。"""
        if op.op == "force_full_precision":
            return self._apply_precision_patch(
                source, encoding_name, op.variables,
            )
        if op.op == "insert_guard":
            return self._apply_guard_patch(
                source,
                encoding_name,
                op.guard_expr or "",
                op.guard_replacement or "0.0",
            )
        logger.warning("Unknown patch op type '%s'; skipping", op.op)
        return source

    # ------------------------------------------------------------------
    # Precision patch（精度提升）
    # ------------------------------------------------------------------

    @staticmethod
    def _apply_precision_patch(
        source: str,
        encoding: str,
        variables: List[str],
    ) -> str:
        """对列出的 *variables*（或全局）强制 full precision。

        **HLSL**
            * 将低精度类型（``min16float``, ``half``, ``min10float``,
              ``min16int``, ``min12int``, ``min16uint``）替换为全精度等价类型。
            * 在 *variables* 中每个变量声明前插入 ``precise`` 关键字。

        **GLSL**
            * 对列出的 *variables* 将 ``mediump``/``lowp`` 替换为 ``highp``，
              若未提供变量则全局替换。

        **SPIR-V assembly**
            * 移除列出的 *variables* 对应的
              ``OpDecorate %<var> RelaxedPrecision`` 行；若未提供变量，
              则移除所有此类装饰。
        """
        modified = source
        enc = encoding.lower()

        # ---- HLSL ---------------------------------------------------------
        if "hlsl" in enc:
            # 将低精度类型提升为全精度。
            _hlsl_type_map = {
                "min16float": "float",
                "min10float": "float",
                "min16int":   "int",
                "min12int":   "int",
                "min16uint":  "uint",
                "half":       "float",
            }
            for old_type, new_type in _hlsl_type_map.items():
                modified = modified.replace(old_type, new_type)

            # 为目标变量声明添加 ``precise``。
            for var in variables:
                # 匹配：<type> <var>（且前面未有 ``precise``）
                # <type> 是常见 HLSL 数值类型，可能带向量/矩阵维度后缀
                #（如 float4, float4x4）。
                pattern = re.compile(
                    r"(?<!\bprecise\s)"
                    r"(\b(?:float|double|int|uint|dword)"
                    r"(?:[1-4](?:x[1-4])?)?)"
                    rf"(\s+{re.escape(var)}\b)",
                )
                modified = pattern.sub(r"precise \1\2", modified)

        # ---- GLSL ---------------------------------------------------------
        elif "glsl" in enc:
            if variables:
                for var in variables:
                    # 替换声明 *var* 的那一行上的精度限定符。
                    pattern = re.compile(
                        rf"(\b(?:mediump|lowp)\b)"
                        rf"(\s+\w+\s+{re.escape(var)}\b)",
                    )
                    modified = pattern.sub(r"highp\2", modified)
            else:
                # 全局提升 —— 替换所有精度限定符。
                modified = re.sub(r"\bmediump\b", "highp", modified)
                modified = re.sub(r"\blowp\b", "highp", modified)

        # ---- SPIR-V assembly ----------------------------------------------
        elif "spirv" in enc or "spv" in enc:
            if variables:
                for var in PatchEngine._spirv_precision_ids(variables):
                    pattern = re.compile(
                        rf"^\s*OpDecorate\s+%{re.escape(var)}"
                        r"\s+RelaxedPrecision\s*$",
                        re.MULTILINE,
                    )
                    modified = pattern.sub("", modified)
                    renderdoc_pattern = re.compile(
                        rf"^([^\n]*(?:%{re.escape(var)}\b|_{re.escape(var)}\b)[^\n]*?)"
                        r"\s*:\s*\[\[RelaxedPrecision\]\](\s*;)\s*$",
                        re.MULTILINE,
                    )
                    modified = renderdoc_pattern.sub(r"\1\2", modified)
            else:
                # 移除 *所有* RelaxedPrecision 装饰。
                modified = re.sub(
                    r"^\s*OpDecorate\s+%\w+\s+RelaxedPrecision\s*$",
                    "",
                    modified,
                    flags=re.MULTILINE,
                )
                modified = re.sub(
                    r"^\s*OpMemberDecorate\s+%\w+\s+\d+\s+RelaxedPrecision\s*$",
                    "",
                    modified,
                    flags=re.MULTILINE,
                )
                modified = re.sub(
                    r"\s*:\s*\[\[RelaxedPrecision\]\](\s*;)",
                    r"\1",
                    modified,
                )

        return modified

    @staticmethod
    def _spirv_precision_ids(variables: List[str]) -> List[str]:
        """Parse SPIR-V ID operands once for matching and applying precision edits."""
        result: List[str] = []
        for value in variables:
            if not isinstance(value, str):
                raise ValueError("SPIR-V precision target must be an ID")
            token = value.strip()
            if token.startswith("%"):
                token = token[1:]
            if not re.fullmatch(r"[A-Za-z0-9_]+", token):
                raise ValueError("SPIR-V precision target must be a non-empty ID")
            result.append(token)
        return result

    @staticmethod
    def _collect_spirv_precision_targets(
        source: str,
        variables: List[str],
    ) -> List[Tuple[int, str]]:
        matches: List[Tuple[int, str]] = []
        exact_token_patterns = [
            re.compile(rf"(?:%{re.escape(var)}\b|_{re.escape(var)}\b)")
            for var in PatchEngine._spirv_precision_ids(variables)
        ]
        for line_no, line in enumerate(source.splitlines(), start=1):
            stripped = line.strip()
            if not stripped or "RelaxedPrecision" not in stripped:
                continue
            if not exact_token_patterns:
                matches.append((line_no, stripped))
                continue
            if any(pattern.search(stripped) for pattern in exact_token_patterns):
                matches.append((line_no, stripped))
        return matches

    # ------------------------------------------------------------------
    # Guard patch（防护插入）
    # ------------------------------------------------------------------

    @staticmethod
    def _apply_guard_patch(
        source: str,
        encoding: str,
        expr: str,
        guard: str,
    ) -> str:
        """对 *expr* 的每次出现加上 NaN / Inf guard。

        The guarded form replaces *expr* with::

            (isnan(expr) || isinf(expr)) ? guard : expr

        适用于 HLSL 与 GLSL 源码。SPIR-V assembly 的指令级 NaN/Inf
        防护必须由 agent 生成完整 source_text/diff_text。

        Parameters
        ----------
        source:
            Shader 源码文本。
        encoding:
            小写 encoding 标识（``"hlsl"``, ``"glsl"`` 等）。
        expr:
            要加 guard 的表达式。
        guard:
            当 *expr* 为 NaN 或 Inf 时使用的替代值
            （如 ``"0.0"`` 或 ``"float3(0,0,0)"``）。
        """
        if not expr:
            return source

        enc = encoding.lower()
        escaped = re.escape(expr)
        # 负向环视避免在标识符内部被替换。
        token_pattern = rf"(?<![a-zA-Z0-9_.]){escaped}(?![a-zA-Z0-9_.])"

        if "hlsl" in enc or "glsl" in enc:
            replacement = (
                f"(isnan({expr}) || isinf({expr}) ? {guard} : {expr})"
            )
            return re.sub(token_pattern, replacement, source)

        if "spirv" in enc or "spv" in enc:
            return source

        # 未知/通用 encoding —— 尽力做字面替换。
        replacement = (
            f"(isnan({expr}) || isinf({expr}) ? {guard} : {expr})"
        )
        return source.replace(expr, replacement)

    @classmethod
    def _resolve_source(
        cls,
        controller: Any,
        pipe: Any,
        refl: Any,
        stage: ShaderStage,
        session_id: str,
        *,
        requested_target: str = "",
        requested_encoding: str = "",
    ) -> Tuple[str, Any, str, bool]:
        target_name = str(requested_target or "").strip()
        encoding_name = str(requested_encoding or "").strip().lower()
        raw_requested = cls._is_raw_spirv_asm_request(target_name, encoding_name)

        rd = _get_rd()
        pipeline_obj = rd.ResourceId()
        try:
            if stage == ShaderStage.CS:
                pipeline_obj = pipe.GetComputePipelineObject()
            else:
                pipeline_obj = pipe.GetGraphicsPipelineObject()
        except Exception:
            pipeline_obj = rd.ResourceId()

        if not encoding_name and target_name.lower() in {"", "auto"}:
            encoding, disasm_target = cls._get_best_encoding(controller, session_id)
            source = str(controller.DisassembleShader(pipeline_obj, refl, disasm_target) or "")
            spirv = cls._encoding_name(encoding) in _SPIRV_ENCODING_NAMES
            if not spirv or cls._looks_like_raw_spirv_asm(source):
                return source, encoding, str(disasm_target), spirv
            # RenderDoc's own SPIR-V view is read-only; the editable default is raw SPIR-V ASM.
            raw_requested = True

        targets = [str(t) for t in controller.GetDisassemblyTargets(True)]
        supported_encodings = list(controller.GetTargetShaderEncodings())

        if cls._is_raw_dxil_asm_request(target_name, encoding_name):
            if cls._encoding_name(getattr(refl, "encoding", "")) != "dxil":
                raise RuntimeError("DXIL ASM requires a DXIL shader; legacy DXBC remains read-only")
            encoding = cls._find_requested_encoding(supported_encodings, "dxil")
            if encoding is None:
                raise RuntimeError("DXIL ASM replacement requires a replay backend that accepts DXIL")
            source = cls._disassemble_raw_dxil_bytes(refl)
            if not cls._looks_like_raw_dxil_asm(source):
                raise RuntimeError("DXC did not return editable DXIL LLVM IR")
            return source, encoding, "DXIL ASM", False

        if raw_requested:
            encoding = cls._find_requested_encoding(supported_encodings, encoding_name or "spirvasm")
            if encoding is None:
                encoding = cls._find_requested_encoding(supported_encodings, "spirv")
            if encoding is None:
                raise RuntimeError(
                    "Raw SPIR-V ASM editing requires a replay backend that supports SPIRVAsm source encoding "
                    "or SPIRV binary encoding with a local spirv-as assembler"
                )
            raw_target = cls._find_raw_spirv_asm_target(targets)
            if raw_target:
                source = controller.DisassembleShader(pipeline_obj, refl, raw_target)
                if cls._looks_like_raw_spirv_asm(str(source or "")):
                    return str(source), encoding, str(raw_target), True
            source = cls._disassemble_raw_spirv_bytes(refl)
            if cls._looks_like_raw_spirv_asm(source):
                return source, encoding, "SPIR-V ASM", True
            raise RuntimeError(
                "Raw SPIR-V ASM disassembly is unavailable: no raw SPIR-V target was exposed and external spirv-dis was not found"
            )

        target = ""
        if target_name and target_name.lower() != "auto":
            target = cls._find_matching_target(targets, target_name)
            if not target:
                raise RuntimeError(
                    f"Requested disassembly target is unavailable: {target_name}; "
                    f"available targets: {', '.join(str(t) for t in targets) or 'none'}")
        if not target:
            _, target = cls._get_best_encoding(controller, session_id)
        source = controller.DisassembleShader(pipeline_obj, refl, target)
        if not source:
            raise RuntimeError(f"Disassembly returned empty source for target '{target}'")
        if encoding_name:
            encoding = cls._find_requested_encoding(supported_encodings, encoding_name)
            if encoding is None:
                raise RuntimeError(f"Requested shader encoding is unavailable: {encoding_name}")
        else:
            encoding, _ = cls._get_best_encoding(controller, session_id)
        return (
            str(source), encoding, str(target),
            cls._encoding_name(encoding) in _SPIRV_ENCODING_NAMES
            and cls._looks_like_raw_spirv_asm(str(source)),
        )

    @staticmethod
    def _is_raw_spirv_asm_request(target: str, encoding: str) -> bool:
        target_key = str(target or "").strip().lower().replace("_", " ").replace("-", " ")
        encoding_key = str(encoding or "").strip().lower().replace("_", "")
        if encoding_key == "spirvasm":
            return True
        if not target_key:
            return False
        return target_key in {"spirv asm", "spir v asm", "spirvdis", "spirv dis", "spir v dis"} or (
            "spir" in target_key and ("asm" in target_key or "dis" in target_key)
        )

    @staticmethod
    def _is_raw_dxil_asm_request(target: str, encoding: str) -> bool:
        return (str(target or "").strip().lower().replace("_", " ") == "dxil asm"
                or str(encoding or "").strip().lower().replace("_", "") == "dxilasm")

    @staticmethod
    def _find_matching_target(targets: List[str], requested_target: str) -> str:
        requested = str(requested_target or "").strip().lower()
        for target in targets:
            if str(target).strip().lower() == requested:
                return str(target)
        return ""

    @staticmethod
    def _find_raw_spirv_asm_target(targets: List[str]) -> str:
        for target in targets:
            lowered = str(target).strip().lower()
            if "spir" not in lowered:
                continue
            if "renderdoc" in lowered:
                continue
            if "asm" in lowered or "dis" in lowered or lowered == "spir-v":
                return str(target)
        return ""

    @classmethod
    def _find_requested_encoding(
        cls,
        encodings: List[Any],
        requested_encoding: str,
    ) -> Optional[Any]:
        """Return the supported native encoding in the requested family, or ``None``."""
        normalized = str(requested_encoding or "").strip().lower().replace("_", "")
        if not normalized:
            return None
        wanted = _ENCODING_FAMILIES.get(normalized, {normalized})
        for item in encodings:
            if cls._encoding_name(item).replace("_", "") in wanted:
                return item
        return None

    @staticmethod
    def _looks_like_raw_spirv_asm(source: str) -> bool:
        text = str(source or "")
        if not text:
            return False
        # A header, comment, or diagnostic mentioning SPIR-V is not an instruction.
        return re.search(r"^[ \t]*(?:%[^\s=]+[ \t]*=[ \t]*)?Op[A-Z][A-Za-z0-9_]*\b", text, re.MULTILINE) is not None

    @staticmethod
    def _looks_like_raw_dxil_asm(source: str) -> bool:
        text = str(source or "")
        return (re.search(r"^[ \t]*define\b[^\n]*@[A-Za-z_.$][\w.$]*\s*\(", text, re.MULTILINE) is not None
                and re.search(r"^[ \t]*(?:%[^\s=]+[ \t]*=[ \t]*)?(?:tail[ \t]+)?call\b[^\n]*@dx\.op\.",
                              text, re.MULTILINE) is not None)

    @staticmethod
    def _disassemble_raw_dxil_bytes(refl: Any) -> str:
        payload = bytes(getattr(refl, "rawBytes", b""))
        if payload[:4] != b"DXBC":
            raise RuntimeError("DXIL shader has no original DXBC container bytes")
        tool = str(resolve_host_tool("dxc"))
        runtime_dir = cli_runtime_dir() / "patch_engine"
        runtime_dir.mkdir(parents=True, exist_ok=True)
        source_path = runtime_dir / f"dxil_{uuid.uuid4().hex[:10]}.dxil"
        try:
            source_path.write_bytes(payload)
            proc = process.run_tool([tool, "-dumpbin", str(source_path)], capture_output=True,
                                    text=True, timeout=20, check=False)
            if proc.returncode != 0:
                raise RuntimeError(f"dxc -dumpbin failed: {(proc.stderr or proc.stdout or '').strip()}")
            return proc.stdout
        finally:
            source_path.unlink(missing_ok=True)

    @staticmethod
    def _disassemble_raw_spirv_bytes(refl: Any) -> str:
        raw_bytes = getattr(refl, "rawBytes", None)
        if raw_bytes is None:
            return ""
        try:
            payload = bytes(raw_bytes)
        except Exception:
            try:
                payload = raw_bytes.tobytes()
            except Exception:
                return ""
        from rdc_tool.host_tools import resolve_host_tool
        tool = str(resolve_host_tool("spirv_dis"))
        runtime_dir = cli_runtime_dir() / "patch_engine"
        runtime_dir.mkdir(parents=True, exist_ok=True)
        stem = f"spirv_{uuid.uuid4().hex[:10]}"
        source_path = runtime_dir / f"{stem}.spv"
        output_path = runtime_dir / f"{stem}.spvasm"
        try:
            source_path.write_bytes(payload)
            proc = process.run_tool(
                [tool, str(source_path), "--raw-id", "-o", str(output_path)],
                capture_output=True,
                text=True,
                timeout=20,
                check=False,
            )
            if proc.returncode != 0:
                logger.warning(
                    "spirv-dis failed with exit code %s: %s",
                    proc.returncode,
                    (proc.stderr or proc.stdout or "").strip(),
                )
                return ""
            return output_path.read_text(encoding="utf-8")
        finally:
            for path in (source_path, output_path):
                try:
                    path.unlink()
                except Exception:
                    pass

    @classmethod
    def _source_bytes_for_build(
        cls,
        source: str,
        encoding_name: str,
        disassembly_target: str,
    ) -> bytes:
        normalized = str(encoding_name or "").strip().lower().replace("_", "")
        if normalized in {"dxil", "dxilasm"} and cls._is_raw_dxil_asm_request(disassembly_target, encoding_name):
            library = resolve_host_tool("dxcompiler")
            try:
                return dxc.assemble_and_validate(library, source)
            except OSError as exc:
                raise HostToolUnavailableError(f"Cannot load dxcompiler at {library}: {exc}") from exc
        if normalized in {"spirv", "openglspirv"} and cls._looks_like_raw_spirv_asm(source):
            return cls._assemble_spirv_asm(source)
        return str(source or "").encode("utf-8")

    @classmethod
    def _edit_plan_for_source(
        cls,
        *,
        encoding_name: str,
        disassembly_target: str = "",
        source: str = "",
    ) -> Dict[str, Any]:
        normalized = str(encoding_name or "").strip().lower().replace("_", "")
        target = str(disassembly_target or "").strip()
        target_key = target.lower()
        is_spirv_asm = (
            normalized in _SPIRV_ENCODING_NAMES
            and cls._looks_like_raw_spirv_asm(source)
        )
        if (normalized in {"dxil", "dxilasm"} and cls._is_raw_dxil_asm_request(target, normalized)
                and cls._looks_like_raw_dxil_asm(source)):
            missing = []
            for name in ("dxc", "dxcompiler"):
                try:
                    resolve_host_tool(name)
                except HostToolUnavailableError as exc:
                    missing.append(str(exc))
            return {
                "shader_format": {"source_encoding": "dxilasm", "container": "dxil", "disassembly_target": "DXIL ASM"},
                "input_kind": "text_ir", "can_edit_text": True, "can_build": True, "can_replace": True,
                "requires_toolchain": ["dxc", "dxcompiler"], "toolchain_available": not missing,
                "missing_toolchain": missing, "build_input_kind": "binary_dxil",
                "allowed_edit_inputs": ["source_text", "diff_text"], "allowed_ops": [],
                "recommended_next_tool": "rd.shader.edit_and_replace",
                "blocked_reason": "" if not missing else "; ".join(missing),
            }
        if normalized in {"hlsl", "glsl"}:
            return {
                "shader_format": {
                    "source_encoding": normalized,
                    "container": normalized,
                    "disassembly_target": target,
                },
                "input_kind": "debug_source",
                "can_edit_text": True,
                "can_build": True,
                "can_replace": True,
                "requires_toolchain": [],
                "build_input_kind": "text",
                "allowed_edit_inputs": ["source_text", "diff_text", "ops"],
                "allowed_ops": ["force_full_precision", "insert_guard"],
                "recommended_next_tool": "rd.shader.edit_and_replace",
                "blocked_reason": "",
            }
        if is_spirv_asm:
            requires = ["spirv-as"] if normalized in {"spirv", "openglspirv"} else []
            return {
                "shader_format": {
                    "source_encoding": normalized or "spirvasm",
                    "container": "spirv",
                    "disassembly_target": target,
                },
                "input_kind": "text_ir",
                "can_edit_text": True,
                "can_build": True,
                "can_replace": True,
                "requires_toolchain": requires,
                "build_input_kind": "binary_spirv" if requires else "text",
                "allowed_edit_inputs": ["source_text", "diff_text", "ops"],
                "allowed_ops": ["force_full_precision"],
                "recommended_next_tool": "rd.shader.edit_and_replace",
                "blocked_reason": "",
            }
        if normalized in {"dxil", "dxbc"} or "dxil" in target_key or "dxbc" in target_key:
            container = normalized if normalized in {"dxil", "dxbc"} else "dxil" if "dxil" in target_key else "dxbc"
            return {
                "shader_format": {
                    "source_encoding": normalized or container,
                    "container": container,
                    "disassembly_target": target,
                },
                "input_kind": "renderdoc_disassembly",
                "can_edit_text": False,
                "can_build": False,
                "can_replace": False,
                "requires_toolchain": [],
                "build_input_kind": "unsupported",
                "allowed_edit_inputs": [],
                "allowed_ops": [],
                "recommended_next_tool": "rd.shader.extract_binary",
                "blocked_reason": (
                    f"{container.upper()} disassembly is read-only in rdc-tool. "
                    "Use debug HLSL source when available, or inspect the binary with "
                    "rd.shader.extract_binary; do not pass disassembly text to edit_and_replace."
                ),
            }
        plan = {
            "shader_format": {
                "source_encoding": normalized,
                "container": normalized or "unknown",
                "disassembly_target": target,
            },
            "input_kind": "unsupported",
            "can_edit_text": False,
            "can_build": False,
            "can_replace": False,
            "requires_toolchain": [],
            "build_input_kind": "unsupported",
            "allowed_edit_inputs": [],
            "allowed_ops": [],
            "recommended_next_tool": "rd.shader.get_source",
            "blocked_reason": (
                f"Shader source encoding '{encoding_name}' is not safely editable by "
                "rd.shader.edit_and_replace."
            ),
        }
        if normalized in {"spirvasm", "openglspirvasm"}:
            plan["blocked_reason"] = "No raw SPIR-V instruction lines were observed; an encoding hint, header, or native diagnostic is not editable assembly."
        if normalized in {"spirv", "openglspirv"}:
            plan["recommended_next_tool"] = "rd.shader.get_disassembly"
            plan["blocked_reason"] = (
                "This RenderDoc SPIR-V disassembly is read-only. Request target='SPIR-V ASM' "
                "and inspect that result's edit_plan before attempting replacement."
            )
        return plan

    @staticmethod
    def _assemble_spirv_asm(source: str) -> bytes:
        from rdc_tool.host_tools import resolve_host_tool
        tool = str(resolve_host_tool("spirv_as"))
        runtime_dir = cli_runtime_dir() / "patch_engine"
        runtime_dir.mkdir(parents=True, exist_ok=True)
        stem = f"spirv_asm_{uuid.uuid4().hex[:10]}"
        source_path = runtime_dir / f"{stem}.spvasm"
        output_path = runtime_dir / f"{stem}.spv"
        try:
            source_path.write_text(str(source or ""), encoding="utf-8")
            proc = process.run_tool(
                [tool, str(source_path), "-o", str(output_path)],
                capture_output=True,
                text=True,
                timeout=20,
                check=False,
            )
            if proc.returncode != 0:
                diagnostics = (proc.stderr or proc.stdout or "").strip()
                raise RuntimeError(f"spirv-as failed: {diagnostics}")
            return output_path.read_bytes()
        except subprocess.TimeoutExpired as exc:
            raise RuntimeError("spirv-as timed out while assembling SPIR-V ASM") from exc
        finally:
            for path in (source_path, output_path):
                try:
                    path.unlink()
                except Exception:
                    pass

    @staticmethod
    def _apply_unified_diff(source: str, diff_text: str) -> Tuple[str, List[str]]:
        """Apply a unified diff with exact line matching; returns the new text and relocation notes.

        A hunk whose context and removed lines do not match at its header position is applied at the
        only place in the source where those lines occur exactly once; otherwise it is rejected with the
        1-based hunk index, the expected lines and the actual lines at the header position.
        """
        if not diff_text.strip():
            return source, []
        source_lines = source.splitlines(keepends=True)
        diff_lines = diff_text.splitlines(keepends=True)
        hunks: List[Tuple[int, List[Tuple[str, str]]]] = []

        for line in diff_lines:
            if line.startswith("@@"):
                match = re.match(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@", line)
                if match is None:
                    raise ValueError(f"Malformed diff hunk header: {line.rstrip()}")
                hunks.append((int(match.group(1)), []))
            elif not hunks:
                if not (line.startswith("---") or line.startswith("+++")):
                    raise ValueError(f"Unsupported diff header line: {line.rstrip()}")
            elif line.startswith("\\ No newline at end of file"):
                continue
            else:
                marker = line[0]
                if marker not in " -+":
                    raise ValueError(f"Unsupported diff marker: {marker}")
                hunks[-1][1].append((marker, line[1:]))
        if not hunks:
            raise ValueError("Unified diff did not contain any hunk")

        def lines_match(source_line: str, diff_payload: str) -> bool:
            return source_line == diff_payload or source_line.rstrip("\r\n") == diff_payload.rstrip("\r\n")

        def matches_at(start: int, expected: List[str]) -> bool:
            return (start + len(expected) <= len(source_lines)
                    and all(lines_match(source_lines[start + i], line) for i, line in enumerate(expected)))

        def show(lines: Sequence[str]) -> str:
            return "[" + ", ".join(repr(line.rstrip("\r\n")) for line in lines) + "]"

        result: List[str] = []
        notes: List[str] = []
        source_index = 0
        for hunk_number, (old_start, body) in enumerate(hunks, start=1):
            expected = [payload for marker, payload in body if marker != "+"]
            position = max(old_start - 1, source_index)
            if expected and not matches_at(position, expected):
                occurrences = [i for i in range(source_index, len(source_lines) - len(expected) + 1)
                               if matches_at(i, expected)]
                if len(occurrences) != 1 or sum(
                        1 for i in range(len(source_lines) - len(expected) + 1) if matches_at(i, expected)) != 1:
                    window = max(len(expected), 3)
                    actual = source_lines[position:position + min(window, 8)]
                    raise ValueError(
                        f"Diff hunk {hunk_number} does not match the current shader source at line {position + 1}: "
                        f"expected {len(expected)} context/removed line(s) {show(expected[:8])}"
                        f"{' ...' if len(expected) > 8 else ''}; actual lines starting at line {position + 1}: "
                        f"{show(actual)}; the expected lines occur "
                        f"{'nowhere' if not occurrences else 'more than once'} in the source")
                notes.append(f"Diff hunk {hunk_number} header said line {old_start} but its context matched only at "
                             f"line {occurrences[0] + 1}; applied there (offset {occurrences[0] + 1 - old_start:+d}).")
                position = occurrences[0]
            result.extend(source_lines[source_index:position])
            source_index = position
            for marker, payload in body:
                if marker == " ":
                    result.append(source_lines[source_index])
                    source_index += 1
                elif marker == "-":
                    source_index += 1
                else:
                    result.append(payload)

        result.extend(source_lines[source_index:])
        return "".join(result), notes

    # ------------------------------------------------------------------
    # Encoding selection（编码选择）
    # ------------------------------------------------------------------

    @staticmethod
    def _get_best_encoding(
        controller: Any,
        session_id: str,
    ) -> Tuple[Any, str]:
        """为当前 session 选择最易编辑的 shader encoding。

        该方法向 replay controller 查询可用的 disassembly targets
        （如 ``"HLSL"``, ``"GLSL 460"``, ``"SPIR-V (Human-readable)"``），
        以及 ``BuildTargetShader`` 可接受的 shader encodings。

        优先级为 **HLSL > GLSL > SPIRVAsm**，因为高层语言更易文本化修改。

        Returns
        -------
        tuple[ShaderEncoding, str]
            ``(ShaderEncoding, disassembly_target_name)``，分别用于
            ``DisassembleShader`` 与 ``BuildTargetShader``。

        Raises
        ------
        RuntimeError
            当不存在合适的 encoding / target 组合时抛出。
        """
        rd = _get_rd()

        targets: List[str] = [str(t) for t in controller.GetDisassemblyTargets(True)]
        encodings = list(controller.GetTargetShaderEncodings())

        # 构建 encoding 集合用于快速 membership 测试。
        encoding_set = set(encodings)

        # (ShaderEncoding, 用于匹配 disassembly target name 的关键字)
        preferences = [
            (rd.ShaderEncoding.HLSL,     "hlsl"),
            (rd.ShaderEncoding.GLSL,     "glsl"),
            (rd.ShaderEncoding.SPIRVAsm, "spir"),
        ]

        for enc, keyword in preferences:
            if enc not in encoding_set:
                continue
            for target_name in targets:
                if keyword in target_name.lower():
                    return enc, target_name

        # 未找到首选项时，回退到可用项。
        if encodings and targets:
            logger.warning(
                "No preferred encoding matched for session %s; falling "
                "back to encoding=%s target='%s'",
                session_id, encodings[0], targets[0],
            )
            return encodings[0], targets[0]

        raise RuntimeError(
            f"No shader encodings available for session {session_id}. "
            f"Disassembly targets={targets!r}, "
            f"Encodings={[str(e) for e in encodings]!r}"
        )

    @staticmethod
    def _build_compile_flags(refl: Any) -> Any:
        """构造 ``BuildTargetShader`` 需要的真实 ``ShaderCompileFlags`` 对象。"""
        rd = _get_rd()
        compile_flags = rd.ShaderCompileFlags()
        debug_info = getattr(refl, "debugInfo", None)
        raw_flags = getattr(debug_info, "compileFlags", None) if debug_info is not None else None
        if raw_flags is None:
            return compile_flags
        try:
            raw_values = getattr(raw_flags, "flags", raw_flags)
            cloned_flags = []
            for item in list(raw_values):
                flag = rd.ShaderCompileFlag()
                flag.name = str(getattr(item, "name", "") or "")
                flag.value = str(getattr(item, "value", "") or "")
                cloned_flags.append(flag)
            compile_flags.flags = cloned_flags
        except Exception:
            logger.warning("Failed to clone shader compile flags from reflection", exc_info=True)
        return compile_flags

    @staticmethod
    def _compile_flag_payload(compile_flags: Any) -> List[Dict[str, str]]:
        """将 ``ShaderCompileFlags`` 转成诊断友好的结构化载荷。"""
        raw_flags = getattr(compile_flags, "flags", None)
        if raw_flags is None:
            return []
        try:
            values = list(raw_flags)
        except Exception:
            return []
        payload: List[Dict[str, str]] = []
        for item in values:
            payload.append(
                {
                    "name": str(getattr(item, "name", "") or ""),
                    "value": str(getattr(item, "value", "") or ""),
                }
            )
        return payload

    @staticmethod
    def _encoding_name(encoding: Any) -> str:
        """从 ``ShaderEncoding`` enum 派生小写名称字符串。

        兼容不同 renderdoc 版本暴露的 ``ShaderEncoding.HLSL`` 或裸
        ``"HLSL"`` 形式。
        """
        try:
            rd = _get_rd()
            raw_value = int(encoding)
            for name in dir(rd.ShaderEncoding):
                if name.startswith("_"):
                    continue
                try:
                    if int(getattr(rd.ShaderEncoding, name)) == raw_value:
                        mapping = {
                            "HLSL": "hlsl",
                            "GLSL": "glsl",
                            "SPIRV": "spirv",
                            "SPIRVAsm": "spirvasm",
                            "OpenGLSPIRV": "openglspirv",
                            "OpenGLSPIRVAsm": "openglspirvasm",
                            "DXBC": "dxbc",
                            "DXIL": "dxil",
                            "Slang": "slang",
                        }
                        return mapping.get(name, str(name).strip().lower())
                except Exception:
                    continue
        except Exception:
            pass
        try:
            numeric = int(encoding)
        except (TypeError, ValueError):
            numeric = None
        if numeric is not None:
            numeric_map = {
                0: "unknown",
                1: "dxbc",
                2: "glsl",
                3: "spirv",
                4: "spirvasm",
                5: "hlsl",
                6: "dxil",
                7: "openglspirv",
                8: "openglspirvasm",
                9: "slang",
            }
            if numeric in numeric_map:
                return numeric_map[numeric]
        name = str(encoding)
        if "." in name:
            name = name.rsplit(".", 1)[-1]
        return name.lower()
