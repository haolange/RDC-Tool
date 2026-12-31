"""shader.* operations."""

from __future__ import annotations

import difflib
import hashlib
from pathlib import Path
from typing import Any, Dict, List, Tuple

from gpu_tool import coerce
from gpu_tool.backends.renderdoc import (
    artifact_payloads,
    context_records,
    frame_facts,
    live_state,
    replay_access,
    shader_patches,
    texture_naming,
    truth_matrix,
)
from gpu_tool.core import context_store, envelope, worker_state
from gpu_tool.errors import CoreError, RuntimeToolError
from gpu_tool.host_tools import HostToolUnavailableError
from gpu_tool.models import PatchSpec, ShaderStage, _new_id
from gpu_tool.native.renderdoc import renderdoc_api, shader_values
from gpu_tool.native.renderdoc.patch_engine import (
    PatchEngine,
    _compiler_output_is_fatal,
    _shader_build_input_provenance,
)
from gpu_tool.platform import dxc


async def _disassembly_target_metadata(controller: Any) -> Dict[str, Any]:
    result = {"available_targets": [], "available_targets_status": "unsupported", "available_targets_error": None}
    native_targets = getattr(controller, "GetDisassemblyTargets", None)
    if callable(native_targets):
        try:
            result["available_targets"] = [str(item) for item in await renderdoc_api._offload(native_targets, True)]
            result["available_targets_status"] = "complete"
        except Exception as exc:
            replay_access._event_effect_attempted()
            result["available_targets_status"] = "unavailable"
            result["available_targets_error"] = str(exc)
    return result


@replay_access._guard_rejection
async def dispatch(action: str, args: Dict[str, Any]) -> envelope.Outcome:
    # A compile that patches the bound shader resolves, patches and builds exactly as a replacement would,
    # then frees the build instead of replacing.
    build_only = action == "compile" and bool(args.get("diff_text") or args.get("ops"))
    if build_only:
        action = "edit_and_replace"
    if "stage" in args:
        requested_stage = str(args["stage"]).strip()
        if requested_stage not in renderdoc_api._stage_candidates():
            return envelope.failure(
                f"Invalid shader stage: {args['stage']}",
                code="invalid_shader_stage",
                category="validation",
                details={
                    "requested_stage": requested_stage,
                    "allowed_stages": renderdoc_api._stage_candidates(),
                    "failure_stage": "validate_stage",
                    "effects_attempted": False,
                    "context_preserved": True,
                },
            )
    if action == "compile":
        session_id = str(args.get("session_id") or context_store.snapshot().get("runtime", {}).get("session_id") or "").strip()
        if not session_id:
            return envelope.failure(
                "shader.compile requires session_id or a current context session",
                code="validation_error",
                category="validation",
            )
        if session_id not in live_state._runtime.replays:
            return envelope.failure(
                "shader.compile requires session_id to reference a live replay session",
                code="validation_error",
                category="validation",
                details={"session_id": session_id},
            )
        if args.get("event_id") is not None:
            await replay_access._validate_action_events(session_id, [args["event_id"]])
        controller = await replay_access._get_controller(session_id)
        rd = renderdoc_api._get_rd()
        try:
            source_payload = shader_patches._normalize_shader_source_input(args)
        except (OSError, ValueError) as exc:
            return envelope.failure(
                str(exc),
                code="validation_error",
                category="validation",
                details={
                    "source_kind": "invalid",
                    "resolved_source_path": str(args.get("source_path") or ""),
                    "include_dirs": coerce._as_list(args.get("include_dirs"), default=[]),
                    "entry": str(args.get("entry") or "main"),
                    "target": str(args.get("target") or ""),
                    "failure_stage": "validate_compile_input",
                    "effects_attempted": False,
                    "context_preserved": True,
                },
            )
        source = str(source_payload["source"])
        stage = renderdoc_api._parse_stage(args.get("stage"))
        entry = str(args.get("entry") or "main").strip() or "main"
        requested_encoding_name = str(args.get("source_encoding") or "").strip().lower()
        target_hint = str(args.get("target") or "").strip().lower()
        if not requested_encoding_name:
            if "#version" in source.lower():
                requested_encoding_name = "glsl"
            elif target_hint.startswith("spirv") or source.lstrip().startswith("Op"):
                requested_encoding_name = "spirvasm"
            else:
                requested_encoding_name = "hlsl"
        supported_encodings = list(await renderdoc_api._offload(controller.GetTargetShaderEncodings) or [])
        supported_encoding_names = [shader_patches._shader_encoding_name(item) for item in supported_encodings]
        # Resolve the same native encoding and ASM-to-binary route as PatchEngine.
        build_encoding = PatchEngine._find_requested_encoding(supported_encodings, requested_encoding_name)
        if build_encoding is None and requested_encoding_name in {"spirvasm", "spirv_asm"}:
            build_encoding = PatchEngine._find_requested_encoding(supported_encodings, "spirv")
        if build_encoding is None and requested_encoding_name in {"dxilasm", "dxil_asm"}:
            build_encoding = PatchEngine._find_requested_encoding(supported_encodings, "dxil")
        replacement_supported, replacement_reason = truth_matrix._session_replace_capability(session_id, controller)
        edit_plan = shader_patches._shader_edit_plan(
            source_encoding=requested_encoding_name,
            source=source,
            source_available=True,
        )
        source_details = {
            "source_kind": str(source_payload.get("source_kind") or ""),
            "resolved_source_path": str(source_payload.get("resolved_source_path") or ""),
            "include_dirs": list(source_payload.get("include_dirs") or []),
            "entry": entry,
            "target": str(args.get("target") or ""),
        }
        prebuild_proof = {
            "failure_stage": "validate_compile_input",
            "effects_attempted": False,
            "context_preserved": True,
        }
        if build_encoding is None:
            return envelope.failure(
                f"Requested shader source encoding is unsupported for this session: {requested_encoding_name}",
                code="shader_compile_encoding_unsupported", category="validation",
                details={
                    "requested_source_encoding": requested_encoding_name,
                    "supported_source_encodings": supported_encoding_names,
                    "runtime_replacement_supported": bool(replacement_supported),
                    "runtime_replacement_reason": replacement_reason,
                    "edit_plan": edit_plan, **source_details, **prebuild_proof,
                },
            )
        if requested_encoding_name in {"dxil", "dxbc"}:
            return envelope.failure(
                f"{requested_encoding_name.upper()} compile requires a binary container input, not source text.",
                code="shader_compile_encoding_unsupported",
                category="validation",
                details={
                    "requested_source_encoding": requested_encoding_name,
                    "supported_source_encodings": supported_encoding_names,
                    "runtime_replacement_supported": bool(replacement_supported),
                    "runtime_replacement_reason": replacement_reason,
                    "edit_plan": edit_plan,
                    "failure_stage": "validate_compile_input",
                    "effects_attempted": False,
                    "context_preserved": True,
                    "failure_reason": "binary_container_text_input_unsupported",
                    "recommended_next_tool": "shader.extract_binary",
                    **source_details,
                },
            )
        build_encoding_name = shader_patches._shader_encoding_name(build_encoding)
        try:
            build_bytes = await renderdoc_api._offload(
                PatchEngine._source_bytes_for_build, source, build_encoding_name,
                "DXIL ASM" if requested_encoding_name in {"dxilasm", "dxil_asm"} else "SPIR-V ASM"
            )
        except (HostToolUnavailableError, dxc.DxcError) as exc:
            missing = isinstance(exc, HostToolUnavailableError)
            stage_name = getattr(exc, "stage", "toolchain")
            return envelope.failure(
                str(exc), code="host_tool_unavailable" if missing else f"shader_{stage_name}_failed",
                category="capability" if missing else "validation",
                details={"requested_source_encoding": requested_encoding_name, **source_details, **prebuild_proof,
                         "failure_stage": stage_name, "diagnostics": getattr(exc, "diagnostics", str(exc)),
                         "line": getattr(exc, "line", None)},
            )
        except (OSError, ValueError, RuntimeError) as exc:
            return envelope.failure(
                str(exc), code="shader_compile_assembly_failed", category="validation",
                details={"requested_source_encoding": requested_encoding_name,
                         "build_encoding": build_encoding_name, **source_details,
                         **prebuild_proof, "failure_stage": "assemble_compile_input"},
            )
        compile_flags = rd.ShaderCompileFlags()
        shader_id, messages = await renderdoc_api._offload(
            controller.BuildTargetShader,
            entry,
            build_encoding,
            build_bytes,
            compile_flags,
            renderdoc_api._rd_stage(stage),
        )
        if not renderdoc_api._is_null_resource_id(shader_id) and _compiler_output_is_fatal(messages):
            await renderdoc_api._offload(controller.FreeTargetResource, shader_id)
            return envelope.failure(
                str(messages), code="shader_compile_failed", category="runtime",
                details={"session_id": session_id, "stage": stage.upper(),
                         "requested_source_encoding": requested_encoding_name,
                         "failure_stage": "native_build_diagnostics", **source_details},
            )
        if renderdoc_api._is_null_resource_id(shader_id):
            return envelope.failure(
                str(messages or "BuildTargetShader returned a null shader id"),
                code="shader_compile_failed",
                category="runtime",
                details={
                    "session_id": session_id,
                    "stage": stage.upper(),
                    "entry": entry,
                    "requested_source_encoding": requested_encoding_name,
                    "supported_source_encodings": supported_encoding_names,
                    "runtime_replacement_supported": bool(replacement_supported),
                    "runtime_replacement_reason": replacement_reason,
                    "edit_plan": edit_plan,
                    **source_details,
                },
            )
        result: Dict[str, Any] = {
            "session_id": session_id,
            "shader_id": str(shader_id),
            "entry": entry,
            "stage": stage.upper(),
            "source_encoding": requested_encoding_name,
            "build_encoding": build_encoding_name,
            "build_input": _shader_build_input_provenance(
                build_bytes, encoding=build_encoding_name,
                original_shader_id="", target_shader_id=shader_id,
            ),
            "supported_source_encodings": supported_encoding_names,
            "runtime_replacement_supported": bool(replacement_supported),
            "runtime_replacement_reason": replacement_reason,
            "messages": str(messages or ""),
            "compiler_messages": str(messages or ""),
            "edit_plan": edit_plan,
            **source_details,
        }
        assembled_input = (
            build_encoding_name in {"spirv", "openglspirv"}
            and PatchEngine._looks_like_raw_spirv_asm(source)
        )
        if build_encoding_name == "dxil" and requested_encoding_name in {"dxilasm", "dxil_asm"}:
            raw_bytes = build_bytes
            artifact_kind = "validated-dxil-build-input"
        elif assembled_input:
            # Publish the exact accepted module as build input, never inferred device code.
            raw_bytes = build_bytes
            artifact_kind = "assembled-spirv-build-input"
        else:
            artifact_kind = "native-shader-readback"
            try:
                entry_points = await renderdoc_api._offload(controller.GetShaderEntryPoints, shader_id)
                if entry_points:
                    reflection = await renderdoc_api._offload(controller.GetShader, rd.ResourceId(), shader_id, entry_points[0])
                    raw_bytes = shader_patches._shader_raw_bytes(reflection)
                else:
                    raw_bytes = b""
            except Exception:
                raw_bytes = b""
        if raw_bytes:
            result["artifact_kind"] = artifact_kind
            output_path = args.get("output_path")
            suffix = shader_patches._shader_binary_suffix(build_encoding_name)
            if output_path:
                out = Path(str(output_path))
                if out.suffix == "":
                    out = out.with_suffix(suffix)
                out.parent.mkdir(parents=True, exist_ok=True)
                out.write_bytes(raw_bytes)
                result["saved_path"] = str(out)
            else:
                assert worker_state.artifact_store is not None
                artifact = await worker_state.artifact_store.store(raw_bytes, mime="application/octet-stream", suffix=suffix)
                result["artifact_path"] = artifact_payloads._artifact_path(artifact)
            result["byte_size"] = len(raw_bytes)
        return envelope.success(**result)

    coerce._require(args, "session_id")
    session_id = str(args["session_id"])
    controller = await replay_access._get_controller(session_id)
    if action == "get_fingerprint":
        event_id = replay_access._active_event(session_id)
        if args.get("event_id") is not None:
            _, _, by_event = await replay_access._load_action_index(session_id, controller=controller)
            event_id = replay_access._require_action_event(session_id, int(args["event_id"]), by_event)
        async with replay_access.restored(session_id):
            await renderdoc_api._offload(controller.SetFrameEvent, event_id, True)
            shaders = await frame_facts.bound_shaders(session_id, event_id)
        if args.get("stage") is not None:
            if args["stage"] not in shaders:
                return envelope.failure(f"The action at event {event_id} runs no {args['stage']} shader", code="shader_not_bound",
                                        category="validation", details={"event_id": event_id, "bound_stages": sorted(shaders)})
            shaders = {args["stage"]: shaders[args["stage"]]}
        return envelope.success(session_id=session_id, event_id=event_id, shaders=shaders)
    if action == "get_disassembly":
        requested_target = str(args.get("target", "auto")).strip()
        requested_encoding = str(args.get("source_encoding") or "")
        if (requested_target and requested_target.lower() != "auto"
                and not PatchEngine._is_raw_spirv_asm_request(requested_target, requested_encoding)
                and not PatchEngine._is_raw_dxil_asm_request(requested_target, requested_encoding)):
            target_discovery = await _disassembly_target_metadata(controller)
            if target_discovery["available_targets_status"] != "complete":
                return envelope.failure(
                    "Unable to discover native disassembly targets", code="shader_disassembly_unavailable", category="runtime",
                    details={"session_id": session_id, "requested_target": requested_target,
                             "failure_stage": "validate_target", "failure_reason": "target_discovery_failed",
                             "effects_attempted": False, "context_preserved": True, **target_discovery},
                )
            targets = target_discovery["available_targets"]
            if not PatchEngine._find_matching_target(targets, requested_target):
                return envelope.failure(
                    f"Requested disassembly target is unavailable: {requested_target}; "
                    f"available targets: {', '.join(targets) or 'none'}",
                    code="shader_disassembly_unavailable",
                    category="validation",
                    details={
                        "session_id": session_id,
                        "requested_target": requested_target,
                        "available_targets": targets,
                        "failure_stage": "validate_target",
                        "failure_reason": "target_unavailable",
                        "effects_attempted": False,
                        "context_preserved": True,
                    },
                )
    inspection_original_event = replay_access._active_event(session_id) if action in {"get_source", "get_disassembly", "get_constant_buffer_contents", "edit_and_replace"} else 0
    event_id = await replay_access._ensure_event(session_id, args.get("event_id"))
    pipe = await renderdoc_api._offload(controller.GetPipelineState)

    async def _resolve_shader_binding(
        *,
        shader_id: str = "",
        stage_name: Any = None,
        require_reflection: bool = False,
    ) -> Tuple[str, str, Any]:
        requested_shader_id = str(shader_id or "").strip()
        requested_stage = renderdoc_api._parse_stage(stage_name) if stage_name is not None and str(stage_name).strip() else ""
        if requested_shader_id:
            matches: List[Tuple[str, str, Any]] = []
            for candidate_stage in renderdoc_api._stage_candidates():
                rd_stage = renderdoc_api._rd_stage(candidate_stage)
                bound = await renderdoc_api._offload(pipe.GetShader, rd_stage)
                if renderdoc_api._is_null_resource_id(bound):
                    continue
                if requested_shader_id in texture_naming._resource_id_tokens(bound):
                    reflection = await renderdoc_api._offload(pipe.GetShaderReflection, rd_stage)
                    matches.append((candidate_stage, str(bound), reflection))
            if not matches:
                bound_stages = await renderdoc_api._bound_stage_shaders(pipe)
                raise CoreError(
                    code="shader_binding_lookup_failed",
                    message=(f"Shader not bound at current event: {requested_shader_id}; "
                             f"bound stages at event {int(event_id)}: {renderdoc_api._format_bound_stages(bound_stages)}"),
                    category="runtime",
                    details={
                        "session_id": session_id,
                        "resolved_event_id": int(event_id),
                        "shader_id": requested_shader_id,
                        "bound_stages": [{"stage": s.upper(), "shader_id": i} for s, i in bound_stages],
                        "failure_stage": "resolve_binding",
                        "failure_reason": "shader_id_not_bound",
                    },
                )
            resolved_stage, resolved_shader_id, reflection = matches[0]
            if requested_stage and resolved_stage != requested_stage:
                raise CoreError(
                    code="shader_stage_mismatch",
                    message=(
                        f"Shader stage mismatch for {requested_shader_id}: "
                        f"expected {requested_stage}, got {resolved_stage}; omit stage to use {resolved_stage}"
                    ),
                    category="validation",
                    details={
                        "session_id": session_id,
                        "resolved_event_id": int(event_id),
                        "shader_id": requested_shader_id,
                        "expected_stage": requested_stage,
                        "bound_stage": resolved_stage,
                        "failure_stage": "resolve_binding",
                        "failure_reason": "stage_mismatch",
                    },
                )
        else:
            bound_stages = await renderdoc_api._bound_stage_shaders(pipe)
            if requested_stage:
                resolved_stage = requested_stage
            elif len(bound_stages) == 1:
                resolved_stage = bound_stages[0][0]
            elif any(stage == "ps" for stage, _ in bound_stages):
                resolved_stage = "ps"
            else:
                raise CoreError(
                    code="shader_binding_lookup_failed",
                    message=(f"Specify stage: bound stages at event {int(event_id)}: "
                             f"{renderdoc_api._format_bound_stages(bound_stages)}"),
                    category="validation",
                    details={
                        "session_id": session_id,
                        "resolved_event_id": int(event_id),
                        "bound_stages": [{"stage": s.upper(), "shader_id": i} for s, i in bound_stages],
                        "failure_stage": "resolve_binding",
                        "failure_reason": "stage_ambiguous",
                    },
                )
            rd_stage_explicit = renderdoc_api._rd_stage(resolved_stage)
            bound_shader = await renderdoc_api._offload(pipe.GetShader, rd_stage_explicit)
            if renderdoc_api._is_null_resource_id(bound_shader):
                raise CoreError(
                    code="shader_binding_lookup_failed",
                    message=(f"No shader bound at stage {resolved_stage.upper()} for event {int(event_id)}; "
                             f"bound stages: {renderdoc_api._format_bound_stages(bound_stages)}"),
                    category="runtime",
                    details={
                        "session_id": session_id,
                        "resolved_event_id": int(event_id),
                        "stage": resolved_stage.upper(),
                        "bound_stages": [{"stage": s.upper(), "shader_id": i} for s, i in bound_stages],
                        "failure_stage": "resolve_binding",
                        "failure_reason": "stage_unbound",
                    },
                )
            resolved_shader_id = str(bound_shader)
            reflection = await renderdoc_api._offload(pipe.GetShaderReflection, rd_stage_explicit)
        if require_reflection and reflection is None:
            raise CoreError(
                code="shader_reflection_unavailable",
                message=f"Shader reflection unavailable at event {int(event_id)}",
                category="runtime",
                details={
                    "session_id": session_id,
                    "resolved_event_id": int(event_id),
                    "shader_id": resolved_shader_id,
                    "stage": resolved_stage.upper(),
                    "failure_stage": "resolve_binding",
                    "failure_reason": "reflection_unavailable",
                },
            )
        return resolved_stage, resolved_shader_id, reflection

    if action in {"list_replacements", "revert_replacement", "edit_and_replace", "get_messages", "extract_binary", "get_source", "list_entry_points", "get_bindpoint_mapping", "get_constant_block_layout", "get_constant_buffer_contents", "get_reflection", "get_disassembly"}:
        pass
    else:
        return envelope.failure(f"Unsupported shader action: {action}", code="runtime_error")

    if action == "list_replacements":
        replacements = shader_patches._list_replacement_payloads(session_id)
        return envelope.success(replacements=replacements)

    if action == "revert_replacement":
        coerce._require(args, "replacement_id")
        replacement_id = str(args["replacement_id"])
        repl = shader_patches._list_replacement_payloads(session_id)
        if live_state._patch_engine is None:
            return envelope.failure("Shader patch engine is not initialized", code="shader_replace_unavailable", category="runtime")
        reverted = await live_state._patch_engine.revert_patch(session_id, replacement_id, live_state._session_manager)
        if not reverted:
            live_ids = [str(r.get("replacement_id")) for r in repl]
            return envelope.failure(
                f"Unknown replacement_id: {replacement_id}; live replacement ids: {', '.join(live_ids) or 'none'}",
                code="replacement_not_found",
                category="not_found",
                details={"replacement_id": replacement_id, "session_id": session_id, "live_replacement_ids": live_ids},
            )
        remaining_replacements = [
            r for r in repl if str(r.get("replacement_id")) != replacement_id
        ]
        live_state._runtime.shader_replacements[session_id] = remaining_replacements
        live_state._runtime.restored_shader_sessions.add(session_id)
        shader_patches._sync_context_session_replacements(session_id, remaining_replacements)
        return envelope.success(replacement_id=replacement_id, reverted=True)

    if action == "edit_and_replace":
        if live_state._patch_engine is None:
            return envelope.capability_failure(
                "shader_replace_unavailable",
                "Runtime shader replacement is not initialized",
                capability="shader_replace",
                reason="Shader patch engine is not initialized.",
                source="runtime_build",
                action=action,
            )
        patch_supported, patch_reason = truth_matrix._session_replace_capability(session_id, controller)
        if not patch_supported:
            return envelope.capability_failure(
                "shader_replace_backend_unsupported",
                "Runtime shader replacement is unavailable for this replay backend",
                capability="shader_replace",
                reason=patch_reason,
                source="renderdoc_runtime",
                action=action,
                session_id=session_id,
                resolved_event_id=int(event_id),
            )
        ops_payload = coerce._as_list(args.get("ops"), default=[])
        source_payload: Dict[str, Any] = {}
        source_text = ""
        has_source_input = any(
            args.get(name) not in (None, "")
            for name in ("source_text", "source_path")
        )
        if has_source_input:
            try:
                source_payload = shader_patches._normalize_shader_source_input(args)
                source_text = str(source_payload["source"])
            except (OSError, ValueError) as exc:
                return envelope.failure(
                    str(exc),
                    code="validation_error",
                    category="validation",
                    details={
                        "source_kind": "invalid",
                        "resolved_source_path": str(args.get("source_path") or ""),
                        "include_dirs": coerce._as_list(args.get("include_dirs"), default=[]),
                        "entry": str(args.get("entry") or ""),
                        "target": str(args.get("target") or ""),
                        "failure_stage": "validate_edit_input",
                    },
                )
        diff_text = str(args.get("diff_text") or "")
        edit_input_count = sum(
            1
            for item in (
                bool(ops_payload),
                bool(source_text),
                bool(diff_text),
            )
            if item
        )
        if edit_input_count != 1:
            return envelope.failure(
                "A shader patch requires exactly one edit input: ops, source_text/source_path, or diff_text",
                code="validation_error",
                category="validation",
            )
        if ops_payload:
            supported_ops = {"force_full_precision", "insert_guard"}
            invalid_ops = [
                str((item or {}).get("op") if isinstance(item, dict) else "")
                for item in ops_payload
                if str((item or {}).get("op") if isinstance(item, dict) else "") not in supported_ops
            ]
            if invalid_ops:
                return envelope.failure(
                    "Unsupported shader patch op. Use force_full_precision, insert_guard, source_text, or diff_text.",
                    code="validation_error",
                    category="validation",
                    details={
                        "unsupported_ops": invalid_ops,
                        "supported_ops": sorted(supported_ops),
                        "agent_text_edit_inputs": ["source_text", "diff_text"],
                    },
                )
        shader_id = str(args.get("shader_id", "")).strip()
        try:
            stage, shader_id, _ = await _resolve_shader_binding(
                shader_id=shader_id,
                stage_name=args.get("stage"),
                require_reflection=False,
            )
        except CoreError as exc:
            return envelope.failure(exc.message, code=exc.code, category=exc.category, details=dict(exc.details))
        source_target = str(args.get("source_target") or "")
        source_encoding = str(args.get("source_encoding") or "")
        expected_source_hash = str(args.get("expected_source_hash") or "")
        max_diff_ops = coerce._as_int(args.get("max_diff_ops"), 20)
        preserve_outputs = coerce._as_bool(args.get("preserve_outputs"), True)
        patch_spec = PatchSpec.model_validate(
            {
                "patch_id": str(args.get("replacement_id") or _new_id("repl")),
                "target_event_id": int(event_id),
                "target_stage": ShaderStage(stage),
                "target_shader_id": shader_id,
                "intent": str(args.get("intent") or "shader_replace"),
                "ops": ops_payload,
                "source_text": source_text,
                "source_path": str(source_payload.get("resolved_source_path") or args.get("source_path") or ""),
                "diff_text": diff_text,
                "source_target": source_target,
                "source_encoding": source_encoding,
                "entry": str(args.get("entry") or ""),
                "target": str(args.get("target") or ""),
                "include_dirs": list(source_payload.get("include_dirs") or coerce._as_list(args.get("include_dirs"), default=[])),
                "expected_source_hash": expected_source_hash,
                "max_diff_ops": max_diff_ops,
                "preserve_outputs": preserve_outputs,
                "build_only": build_only,
            }
        )
        emit_patch_artifacts = build_only or coerce._as_bool(args.get("emit_patch_artifacts"), False)
        patch_output_dir = str(args.get("output_dir") or "").strip()
        patch_result = await live_state._patch_engine.apply_patch(
            session_id=session_id,
            event_id=int(event_id),
            stage=ShaderStage(stage),
            session_manager=live_state._session_manager,
            patch_spec=patch_spec,
        )
        if not patch_result.success:
            error_details = {
                "session_id": session_id,
                "resolved_event_id": int(event_id),
                "stage": stage.upper(),
                "shader_id": shader_id,
                "replacement_id": patch_spec.patch_id,
            }
            if patch_result.error_details:
                error_details.update(dict(patch_result.error_details))
            # Any failure before ReplaceResource left the shader unreplaced: return the replay to the inspected event.
            if error_details.get("replacement_attempted") is False and inspection_original_event > 0:
                error_details.pop("context_preserved", None)
                try:
                    restored_event = await replay_access._ensure_event(session_id, inspection_original_event)
                    if restored_event != inspection_original_event or replay_access._active_event(session_id) != inspection_original_event:
                        raise RuntimeError("Replay event did not match the original event after restoration")
                except Exception as restore_error:
                    return envelope.failure(
                        f"Failed to restore replay after shader edit was rejected: {restore_error}",
                        code="shader_edit_recovery_failed", category="runtime",
                        details={**error_details, "context_id": worker_state.current_context_id(),
                                 "original_error_code": patch_result.error_code, "replay_state_restored": False},
                    )
                error_details.update(context_id=worker_state.current_context_id(), replay_state_restored=True,
                                     restored_event_id=inspection_original_event)
            return envelope.failure(
                patch_result.error_message or "Shader replacement failed",
                code=patch_result.error_code or "shader_replace_failed",
                category=patch_result.error_category or "runtime",
                details=error_details,
            )
        no_source_change = bool(
            patch_result.applied_to_shader_hash
            and patch_result.applied_to_shader_hash == patch_result.original_shader_hash
            and any(
                "no source changes before recompilation" in str(msg).lower()
                for msg in (patch_result.messages or [])
            )
        )
        replacement = {
            "replacement_id": patch_spec.patch_id,
            "stage": stage.upper(),
            "resolved_event_id": int(event_id),
            "original_shader_id": shader_id,
            "status": "noop" if no_source_change else "applied",
            "messages": list(patch_result.messages or []),
            "applied_to_shader_hash": patch_result.applied_to_shader_hash,
            "original_shader_hash": patch_result.original_shader_hash,
            "compile": {
                "encoding": str(patch_result.encoding or ""),
                "disassembly_target": str(patch_result.disassembly_target or ""),
                "entry_point": str(patch_result.entry_point or ""),
                "compile_flags": list(patch_result.compile_flags or []),
                "build_input": dict(patch_result.build_input),
            },
            "patch_spec": shader_patches._patch_spec_payload_from_args(
                patch_spec,
                ops_payload=ops_payload,
                source_text=source_text,
                diff_text=diff_text,
                source_target=source_target,
                source_encoding=source_encoding,
                expected_source_hash=expected_source_hash,
                max_diff_ops=max_diff_ops,
                preserve_outputs=preserve_outputs,
            ),
        }
        edit_plan = dict(patch_result.edit_plan) or shader_patches._shader_edit_plan(
            source_encoding=str(patch_result.encoding or ""),
            disassembly_target=str(patch_result.disassembly_target or ""),
            source=str(patch_result.source_before_text or ""),
            source_available=bool(patch_result.source_before_text),
        )
        replacement["edit_plan"] = edit_plan
        if emit_patch_artifacts or patch_output_dir:
            base_stem = f"shader_patch_ev{int(event_id)}_{stage}_{patch_spec.patch_id}"
            before_payload = await artifact_payloads._store_text_artifact_payload(
                str(patch_result.source_before_text or ""),
                stem=f"{base_stem}_before",
                suffix=".txt",
                output_dir=patch_output_dir,
                title="shader_source_before",
            )
            after_payload = await artifact_payloads._store_text_artifact_payload(
                str(patch_result.source_after_text or ""),
                stem=f"{base_stem}_after",
                suffix=".txt",
                output_dir=patch_output_dir,
                title="shader_source_after",
            )
            diff_text = ""
            if patch_result.source_before_text or patch_result.source_after_text:
                diff_text = "".join(
                    difflib.unified_diff(
                        str(patch_result.source_before_text or "").splitlines(keepends=True),
                        str(patch_result.source_after_text or "").splitlines(keepends=True),
                        fromfile="before",
                        tofile="after",
                    )
                )
            diff_payload = await artifact_payloads._store_text_artifact_payload(
                diff_text,
                stem=f"{base_stem}_diff",
                suffix=".diff",
                output_dir=patch_output_dir,
                title="shader_patch_diff",
                mime="text/x-diff",
            )
            patch_artifacts = {
                "source_before": before_payload,
                "source_after": after_payload,
                "patch_diff": diff_payload,
            }
            if patch_result.build_input_bytes:
                is_spirv = patch_result.build_input.get("byte_kind") == "spirv-module"
                patch_artifacts["build_input"] = await artifact_payloads._store_bytes_artifact_payload(
                    patch_result.build_input_bytes, stem=f"{base_stem}_build_input",
                    suffix=".spv" if is_spirv else ".txt", output_dir=patch_output_dir,
                    title="shader_build_input", mime="application/octet-stream" if is_spirv else "text/plain",
                )
            replacement["artifacts"] = {
                key: value
                for key, value in patch_artifacts.items()
                if value
            }
        if build_only:
            return envelope.success(
                session_id=session_id,
                status="noop" if no_source_change else "built",
                resolved_event_id=int(event_id),
                stage=stage.upper(),
                original_shader_id=shader_id,
                original_shader_hash=patch_result.original_shader_hash,
                patched_source_hash=patch_result.applied_to_shader_hash,
                messages=replacement["messages"],
                compile=replacement["compile"],
                edit_plan=edit_plan,
                artifacts=replacement.get("artifacts", {}),
            )
        if not no_source_change:
            shader_patches._store_replacement_payload(session_id, replacement)
            try:
                await shader_patches._validate_remote_replacement_persistence(session_id, replacement)
            except Exception as exc:
                remaining = [
                    item
                    for item in context_records._replacement_metadata_entries(session_id)
                    if str(item.get("replacement_id") or "") != str(replacement.get("replacement_id") or "")
                ]
                live_state._runtime.shader_replacements[session_id] = remaining
                shader_patches._sync_context_session_replacements(session_id, remaining)
                if live_state._patch_engine is not None:
                    try:
                        await live_state._patch_engine.revert_patch(
                            session_id,
                            str(replacement.get("replacement_id") or ""),
                            live_state._session_manager,
                        )
                    except Exception:
                        worker_state.logger.debug(
                            "Best-effort replacement revert after remote persistence validation failed",
                            exc_info=True,
                        )
                details = {
                    "session_id": session_id,
                    "resolved_event_id": int(event_id),
                    "stage": stage.upper(),
                    "shader_id": shader_id,
                    "replacement_id": str(replacement.get("replacement_id") or ""),
                    "failure_stage": "validate_remote_recovery",
                    "failure_reason": "remote_replacement_persistence_failed",
                    "replacement_attempted": True,
                    "cleanup_attempted": True,
                    "context_preserved": True,
                    "exception_type": type(exc).__name__,
                }
                if isinstance(exc, RuntimeToolError):
                    nested = dict(getattr(exc, "details", {}) or {})
                    nested_details = dict(nested.get("details") or {})
                    details.update(nested)
                    details.update(nested_details)
                    code = str(nested.get("code") or nested_details.get("code") or "shader_replace_preserve_outputs_failed")
                    category = str(nested.get("category") or nested_details.get("category") or "runtime")
                    message = str(exc)
                else:
                    code = "shader_replace_preserve_outputs_failed"
                    category = "runtime"
                    message = str(exc)
                return envelope.failure(
                    message or "Remote shader replacement failed persistence validation",
                    code=code,
                    category=category,
                    details=details,
                )
        return envelope.success(
            replacement_id=replacement["replacement_id"],
            status=replacement["status"],
            resolved_event_id=int(event_id),
            messages=replacement["messages"],
            edit_plan=edit_plan,
            replacement=replacement,
        )

    if action == "get_messages":
        severity_min = str(args.get("severity_min", "info"))
        replacements = live_state._runtime.shader_replacements.get(session_id, [])
        messages = []
        for r in replacements:
            for msg in r.get("messages", []):
                messages.append({"severity": "info", "message": msg})
        return envelope.success(messages=messages, severity_min=severity_min)

    if action == "extract_binary":
        shader_id = str(args.get("shader_id", "")).strip()
        try:
            stage, shader_id, reflection = await _resolve_shader_binding(
                shader_id=shader_id,
                stage_name=args.get("stage"),
                require_reflection=True,
            )
        except CoreError as exc:
            return envelope.failure(exc.message, code=exc.code, category=exc.category, details=dict(exc.details))
        raw_bytes = shader_patches._shader_raw_bytes(reflection)
        if not raw_bytes:
            return envelope.capability_failure(
                "shader_binary_export_unavailable",
                "Shader reflection does not expose raw bytes for the requested shader",
                capability="shader_binary_export",
                reason="Shader reflection does not expose raw bytes for the requested shader.",
                source="renderdoc_runtime",
                action=action,
                session_id=session_id,
                shader_id=shader_id,
                resolved_event_id=int(event_id),
            )
        encoding_name = shader_patches._shader_encoding_name(getattr(reflection, "encoding", ""))
        container = str(args.get("container") or encoding_name or "bin").strip().lower() or "bin"
        result: Dict[str, Any] = {
            "shader_id": shader_id,
            "encoding": encoding_name,
            "container": container,
            "byte_size": len(raw_bytes),
            "resolved_event_id": int(event_id),
        }
        output_path = args.get("output_path")
        suffix = shader_patches._shader_binary_suffix(container or encoding_name)
        if output_path:
            out = Path(str(output_path))
            if out.suffix == "":
                out = out.with_suffix(suffix)
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_bytes(raw_bytes)
            result["saved_path"] = str(out)
        else:
            assert worker_state.artifact_store is not None
            artifact = await worker_state.artifact_store.store(raw_bytes, mime="application/octet-stream", suffix=suffix)
            result["artifact_path"] = artifact_payloads._artifact_path(artifact)
        if coerce._as_bool(args.get("as_base64"), False):
            import base64

            result["base64"] = base64.b64encode(raw_bytes).decode("ascii")
        return envelope.success(**result)
    async def _inspection_error(message: str, code: str, details: Dict[str, Any], category: str = "runtime") -> envelope.Outcome:
        if inspection_original_event > 0:
            try:
                restored_event = await replay_access._ensure_event(session_id, inspection_original_event)
                if restored_event != inspection_original_event or replay_access._active_event(session_id) != inspection_original_event:
                    raise RuntimeError("Replay event did not match the original event after restoration")
            except Exception as restore_error:
                return envelope.failure(
                    f"Failed to restore replay after shader inspection failed: {restore_error}",
                    code="shader_inspection_recovery_failed", category="runtime",
                    details={**details, "context_id": worker_state.current_context_id(), "session_id": session_id,
                             "resolved_event_id": int(event_id), "original_error_code": code,
                             "replay_state_restored": False},
                )
            details = {**details, "context_id": worker_state.current_context_id(),
                       "replay_state_restored": True, "restored_event_id": inspection_original_event}
        return envelope.failure(message, code=code, category=category, details=details)

    if action == "get_source":
        requested_shader_id = str(args.get("shader_id", "")).strip()
        try:
            stage_name, resolved_shader_id, reflection = await _resolve_shader_binding(
                shader_id=requested_shader_id,
                stage_name=args.get("stage"),
                require_reflection=True,
            )
        except CoreError as exc:
            if exc.code in {"shader_binding_lookup_failed", "shader_reflection_unavailable"}:
                return await _inspection_error(exc.message, exc.code, dict(exc.details))
            return envelope.failure(exc.message, code=exc.code, category=exc.category, details=dict(exc.details))
        try:
            source_encoding = shader_patches._shader_encoding_name(getattr(reflection, "encoding", ""))
            debug_info = getattr(reflection, "debugInfo", None)
            native_files = getattr(debug_info, "files", None) if debug_info is not None else None
            if native_files is None:
                return await _inspection_error(
                    "Native shader source metadata is unavailable", "shader_source_metadata_unavailable",
                    {"failure_stage": "source_lookup", "failure_reason": "source_metadata_unavailable",
                     "shader_id": resolved_shader_id, "stage": stage_name.upper()}, category="capability",
                )
            # Native files contain captured text; filenames never authorize host file reads.
            files = []
            for native_file in native_files:
                filename, contents = native_file.filename, native_file.contents
                if not isinstance(filename, str) or not isinstance(contents, str):
                    raise TypeError("Native shader source filename and contents must be text")
                files.append({"filename": filename, "contents": contents})
            debug_encoding = shader_patches._shader_encoding_name(getattr(debug_info, "encoding", ""))
            if debug_encoding in {"unknown", "none"}:
                debug_encoding = ""
            entry_point = getattr(debug_info, "entrySourceName", None)
            if entry_point is not None and not isinstance(entry_point, str):
                raise TypeError("Native source entry name must be text")
            entry_point = entry_point or None
            source_debug = getattr(debug_info, "sourceDebugInformation", None)
            if source_debug is not None and not isinstance(source_debug, bool):
                raise TypeError("Native source debugging availability must be boolean")
            native_flags = getattr(debug_info, "compileFlags", None)
            compile_flags = None
            if native_flags is not None:
                compile_flags = []
                for flag in native_flags.flags:
                    if not isinstance(flag.name, str) or not isinstance(flag.value, str):
                        raise TypeError("Native shader compile flags must contain text names and values")
                    compile_flags.append({"name": flag.name, "value": flag.value})
        except Exception as exc:
            return await _inspection_error(
                f"Failed to read native shader source: {exc}", "shader_source_lookup_failed",
                {"failure_stage": "source_lookup", "failure_reason": "native_source_read_failed",
                 "shader_id": resolved_shader_id, "stage": stage_name.upper()},
            )
        # RenderDoc defines the first file as the entry source, not the first nonempty include.
        source = files[0]["contents"] if files and files[0]["contents"].strip() else None
        common = {
            "source": source, "files": files, "source_available": source is not None,
            "source_encoding": debug_encoding or None, "entry_point": entry_point,
            "compile_flags": compile_flags,
            "source_debug_information": bool(source_debug) if source_debug is not None else None,
            "shader_id": resolved_shader_id, "stage": stage_name.upper(), "resolved_event_id": int(event_id),
        }
        if source is not None:
            return envelope.success(**common, edit_plan=shader_patches._shader_edit_plan(source_encoding=debug_encoding, source=source))
        edit_plan = shader_patches._shader_edit_plan(source_encoding=source_encoding, source_available=False)
        replacement_supported, replacement_reason = truth_matrix._session_replace_capability(session_id, controller)
        try:
            supported_encodings = await renderdoc_api._offload(truth_matrix._supported_source_encoding_names, controller)
        except Exception as exc:
            full_source_replacement = {
                "available": None,
                "reason": f"Could not query target shader encodings: {exc}",
            }
        else:
            text_encodings = [name for name in supported_encodings if name in {"hlsl", "glsl"}]
            full_source_replacement = {
                "available": bool(replacement_supported and text_encodings),
                "runtime_replacement_supported": replacement_supported,
                "runtime_replacement_reason": replacement_reason,
                "supported_source_encodings": supported_encodings,
                "supported_text_encodings": text_encodings,
                "input_kind": "user_full_source",
                "allowed_edit_inputs": ["source_text", "source_path"],
                "recommended_next_tool": "shader.edit_and_replace" if replacement_supported and text_encodings else None,
                "note": (
                    "Full replacement requires separately supplied source; native disassembly remains read-only. "
                    "A single-contribution comparison requires matching semantics and baseline validation."
                ),
            }
        edit_plan["full_source_replacement"] = full_source_replacement
        fallback_args = shader_patches._shader_source_fallback_args(
            session_id=session_id, event_id=int(event_id), stage=stage_name,
            shader_id=resolved_shader_id, source_encoding=source_encoding,
        )
        fallback = {
            "tool": "shader.get_disassembly", "args": fallback_args,
            "reason": "entry shader source contents are unavailable" if files else "original shader source is unavailable from capture debug information",
        }
        return envelope.success(
            **common, fallback=fallback, fallback_tool="shader.get_disassembly", fallback_args=fallback_args,
            edit_plan=edit_plan, failure_stage="source_lookup",
            failure_reason="entry_source_contents_unavailable" if files else "source_debug_info_unavailable",
        )

    if action == "get_constant_buffer_contents":
        requested_shader_id = str(args.get("shader_id", "")).strip()
        try:
            stage_name, resolved_shader_id, reflection = await _resolve_shader_binding(
                shader_id=requested_shader_id,
                stage_name=args.get("stage"),
                require_reflection=True,
            )
        except CoreError as exc:
            return envelope.failure(exc.message, code=exc.code, category=exc.category, details=dict(exc.details))
        slot_value = coerce._as_int(args.get("slot"), 0) if args.get("slot") is not None else None
        native_shader_id = await renderdoc_api._offload(pipe.GetShader, renderdoc_api._rd_stage(stage_name))
        cbuffer_entries = await shader_values._collect_constant_buffers(
            controller,
            pipe,
            reflection,
            stage_name,
            native_shader_id,
            slot=slot_value,
            array_index=coerce._as_int(args.get("array_index"), 0),
            include_contents=True,
            max_bytes=coerce._as_int(args.get("max_bytes"), 1048576),
            flatten=coerce._as_bool(args.get("flatten"), True),
        )
        cbuffer_payload = dict(cbuffer_entries[0]) if cbuffer_entries else {}
        decoded_values = cbuffer_payload.get("flattened_contents") or cbuffer_payload.get("contents")
        if cbuffer_payload and not decoded_values:
            resource_id = str(cbuffer_payload.get("resource_id") or "").strip()
            offset = coerce._as_int(cbuffer_payload.get("offset"), 0)
            byte_size = coerce._as_int(cbuffer_payload.get("byte_size") or cbuffer_payload.get("size"), 0)
            window = shader_values._constant_buffer_byte_window(byte_size, coerce._as_int(cbuffer_payload.get("size"), 0), coerce._as_int(args.get("max_bytes"), 1048576))
            read_length = min(window["required_bytes"], window["permitted_bytes"])
            if resource_id and read_length > 0:
                try:
                    rid = await replay_access._resolve_resource_id(session_id, resource_id)
                    raw = await renderdoc_api._offload(controller.GetBufferData, rid, offset, read_length)
                    raw_bytes = bytes(raw or b"")
                    if len(raw_bytes) != read_length:
                        raise ValueError(f"Native constant buffer read returned {len(raw_bytes)} bytes for {read_length} requested")
                    cbuffer_payload["raw_fallback"] = {
                        "resource_id": resource_id,
                        "offset": offset,
                        "byte_size": len(raw_bytes),
                        "hex_preview": raw_bytes[:256].hex(),
                        "preview_bytes": min(len(raw_bytes), 256),
                        "preview_truncated": len(raw_bytes) > 256,
                        "block_bytes": window["required_bytes"],
                        "requested_bytes": read_length,
                        "truncated": len(raw_bytes) < window["required_bytes"],
                        "recommended_next_tool": "export.buffer",
                        "recommended_args": {
                            "session_id": session_id,
                            "buffer_id": resource_id,
                            "offset": offset,
                            "size": min(window["required_bytes"], window["binding_bytes"] or window["required_bytes"]),
                        },
                    }
                    cbuffer_payload["decode_status"] = "raw_fallback"
                    return envelope.success(cbuffer=cbuffer_payload, shader_id=resolved_shader_id, resolved_event_id=int(event_id))
                except Exception as exc:
                    cbuffer_payload["raw_fallback_error"] = str(exc)
            return await _inspection_error(
                "Constant buffer reflection data is unavailable and raw buffer data could not be read",
                code="constant_buffer_data_unavailable",
                details={
                    "session_id": session_id,
                    "shader_id": resolved_shader_id,
                    "resolved_event_id": int(event_id),
                    "stage": stage_name.upper(),
                    "slot": slot_value,
                    "cbuffer": cbuffer_payload,
                    "failure_stage": "decode_constant_buffer",
                    "failure_reason": window["status"] if not window["complete_range_permitted"] else "reflection_unavailable_without_raw_fallback",
                },
            )
        if not cbuffer_payload:
            return await _inspection_error(
                "No constant buffer data is available for the requested stage/slot",
                code="constant_buffer_data_unavailable",
                details={"session_id": session_id, "shader_id": resolved_shader_id, "resolved_event_id": int(event_id), "stage": stage_name.upper(), "slot": slot_value,
                         "failure_stage": "decode_constant_buffer", "failure_reason": "slot_unavailable"},
            )
        return envelope.success(cbuffer=cbuffer_payload, shader_id=resolved_shader_id, resolved_event_id=int(event_id))

    if action in {"list_entry_points", "get_bindpoint_mapping", "get_constant_block_layout", "get_reflection", "get_disassembly"}:
        shader_id = str(args.get("shader_id", "")).strip()
        try:
            stage, shader_id, reflection = await _resolve_shader_binding(
                shader_id=shader_id,
                stage_name=args.get("stage"),
                require_reflection=action in {"get_reflection", "get_disassembly"},
            )
        except CoreError as exc:
            return envelope.failure(exc.message, code=exc.code, category=exc.category, details=dict(exc.details))
        if action == "list_entry_points":
            entries = []
            if reflection is not None:
                entries.append({"name": str(getattr(reflection, "entryPoint", "main")), "stage": stage.upper()})
            return envelope.success(entry_points=entries, shader_id=shader_id, resolved_event_id=int(event_id))
        if action == "get_bindpoint_mapping":
            mapping = []
            if reflection is not None:
                for ro in getattr(reflection, "readOnlyResources", []) or []:
                    mapping.append({"resource_name": str(getattr(ro, "name", "")), "bindpoint": int(getattr(ro, "bindPoint", 0)), "type": "SRV", "stage": stage.upper()})
                for rw in getattr(reflection, "readWriteResources", []) or []:
                    mapping.append({"resource_name": str(getattr(rw, "name", "")), "bindpoint": int(getattr(rw, "bindPoint", 0)), "type": "UAV", "stage": stage.upper()})
            return envelope.success(mapping=mapping, shader_id=shader_id, resolved_event_id=int(event_id))
        if action == "get_constant_block_layout":
            block_name_or_index = args.get("block_name_or_index")
            blocks = getattr(reflection, "constantBlocks", []) or []
            selected = None
            if isinstance(block_name_or_index, int):
                if 0 <= block_name_or_index < len(blocks):
                    selected = blocks[block_name_or_index]
            else:
                key = str(block_name_or_index)
                for block in blocks:
                    if str(getattr(block, "name", "")) == key:
                        selected = block
                        break
            if selected is None and blocks:
                selected = blocks[0]
            if selected is None:
                return envelope.success(layout={}, shader_id=shader_id, resolved_event_id=int(event_id))
            layout = {
                "name": str(getattr(selected, "name", "")),
                "byte_size": int(getattr(selected, "byteSize", 0)),
                "vars": [
                    {
                        "name": str(getattr(v, "name", "")),
                        "offset": int(getattr(v, "byteOffset", 0)),
                        "type": str(getattr(getattr(v, "type", None), "descriptor", None)),
                    }
                    for v in (getattr(selected, "variables", []) or [])
                ],
            }
            return envelope.success(layout=layout, shader_id=shader_id, resolved_event_id=int(event_id))
        if action == "get_reflection":
            native_debug_info = getattr(reflection, "debugInfo", None) if reflection is not None else None
            native_debuggable = getattr(native_debug_info, "debuggable", None)
            native_source_debug = getattr(native_debug_info, "sourceDebugInformation", None)
            native_debug_status = getattr(native_debug_info, "debugStatus", None)
            refl = {
                "entry_points": [str(getattr(reflection, "entryPoint", "main"))] if reflection else [],
                "inputs": [],
                "outputs": [],
                "resources": [],
                "constant_blocks": [],
                "samplers": [],
                "debug_info": {
                    "debuggable": bool(native_debuggable) if native_debuggable is not None else None,
                    "source_debug_information": bool(native_source_debug) if native_source_debug is not None else None,
                    "status": str(native_debug_status) if native_debug_status is not None else None,
                },
            }
            if reflection is not None:
                for ro in getattr(reflection, "readOnlyResources", []) or []:
                    refl["resources"].append({"name": str(getattr(ro, "name", "")), "bindpoint": int(getattr(ro, "bindPoint", 0)), "type": "SRV"})
                for cb in getattr(reflection, "constantBlocks", []) or []:
                    refl["constant_blocks"].append({"name": str(getattr(cb, "name", "")), "byte_size": int(getattr(cb, "byteSize", 0))})
            return envelope.success(reflection=refl, shader_id=shader_id, resolved_event_id=int(event_id))
        if action == "get_disassembly":
            requested_target = str(args.get("target", "auto"))
            requested_encoding = str(args.get("source_encoding") or "")
            try:
                text, resolved_encoding, resolved_target, is_raw_spirv_asm = await renderdoc_api._offload(
                    PatchEngine._resolve_source,
                    controller,
                    pipe,
                    reflection,
                    ShaderStage(stage),
                    session_id,
                    requested_target=requested_target if requested_target != "auto" else "",
                    requested_encoding=requested_encoding,
                )
            except HostToolUnavailableError as exc:
                return await _inspection_error(
                    str(exc), "host_tool_unavailable",
                    {"failure_stage": "disassembly", "replacement_attempted": False,
                     "effects_attempted": False, "context_preserved": True}, category="capability")
            except RuntimeError as exc:
                return envelope.failure(
                    str(exc),
                    code="shader_disassembly_unavailable",
                    category="runtime",
                    details={
                        "session_id": session_id,
                        "resolved_event_id": int(event_id),
                        "shader_id": shader_id,
                        "requested_target": requested_target,
                        "requested_source_encoding": requested_encoding,
                        "failure_stage": "disassembly",
                        "failure_reason": "source_unavailable",
                    },
                )
            target_discovery = await _disassembly_target_metadata(controller)
            source_encoding_name = shader_patches._shader_encoding_name(resolved_encoding)
            if PatchEngine._is_raw_spirv_asm_request(requested_target, requested_encoding) or bool(is_raw_spirv_asm):
                source_encoding_name = "spirvasm"
            elif PatchEngine._is_raw_dxil_asm_request(requested_target, requested_encoding):
                source_encoding_name = "dxilasm"
            edit_plan = shader_patches._shader_edit_plan(
                source_encoding=source_encoding_name,
                disassembly_target=str(resolved_target or ""),
                source=str(text or ""),
                source_available=bool(text),
            )
            if not text:
                return envelope.success(
                    disassembly="",
                    target=str(resolved_target or ""),
                    source_encoding=source_encoding_name,
                    is_raw_spirv_asm=bool(is_raw_spirv_asm),
                    edit_plan=edit_plan,
                    shader_id=shader_id,
                    resolved_event_id=int(event_id),
                    source_hash="",
                    **target_discovery,
                )
            return envelope.success(
                disassembly=str(text),
                target=str(resolved_target or ""),
                source_encoding=source_encoding_name,
                is_raw_spirv_asm=bool(is_raw_spirv_asm),
                edit_plan=edit_plan,
                shader_id=shader_id,
                resolved_event_id=int(event_id),
                source_hash=hashlib.sha256(str(text).encode("utf-8")).hexdigest(),
                **target_discovery,
            )

    return envelope.failure(f"Unsupported shader action: {action}", code="runtime_error")
