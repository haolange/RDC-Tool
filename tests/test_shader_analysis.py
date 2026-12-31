"""Shader fingerprints and binding access on small hand-assembled shaders."""
from __future__ import annotations

import struct

import pytest

from gpu_tool.computation import dx_shader, shader_fingerprint, spirv


def _text(value: str) -> tuple[int, ...]:
    raw = value.encode() + b"\0"
    raw += b"\0" * (-len(raw) % 4)
    return struct.unpack(f"<{len(raw) // 4}I", raw)


def _module(*instructions: tuple[int, ...]) -> bytes:
    words = [spirv.MAGIC, 0x00010500, 0, 100, 0]
    for opcode, *operands in instructions:
        words += [(len(operands) + 1) << 16 | opcode, *operands]
    return struct.pack(f"<{len(words)}I", *words)


def _compute(*, base: int = 1, constant: int = 5, names: bool = False, debug: bool = False, types_reversed: bool = False,
             workgroup: int = 8) -> bytes:
    """``buffers[0].x = image load``, plus an atomic on a third binding, with ids starting at ``base``."""
    main, void, function, uint, pointer, buffer, zero, label, unused = range(base, base + 9)
    image_type, image_pointer, image, float_, loaded, vec4, texel, coordinate = range(base + 9, base + 17)
    counter, struct_, member, wide, imported, sized, triple = range(base + 17, base + 24)
    scalars = [(21, uint, 32, 0), (22, float_, 32)]
    return _module(
        (17, 1), *([(10, *_text("SPV_KHR_non_semantic_info"))] if debug else []),
        *([(11, imported, *_text("NonSemantic.Shader.DebugInfo.100"))] if debug else []), (14, 0, 1),
        (15, 5, main, *_text("main")), (16, main, 17, 8, 4, 1),
        *([(5, buffer, *_text("results"))] if names else []),
        (71, buffer, 34, 1), (71, buffer, 33, 2), (71, image, 34, 0), (71, image, 33, 3), (71, counter, 34, 0), (71, counter, 33, 4),
        (72, struct_, 0, 35, 0), (71, sized, 11, 25),
        (19, void), (33, function, void), *(reversed(scalars) if types_reversed else scalars),
        (30, struct_, uint), (32, pointer, 12, struct_), (32, member, 12, uint), (23, vec4, float_, 4), (23, triple, uint, 3),
        (25, image_type, float_, 1, 0, 0, 0, 2, 1), (32, image_pointer, 0, image_type), (43, uint, zero, constant),
        (43, uint, wide, workgroup), (44, triple, sized, wide, zero, zero),
        *([(43, uint, unused, 99)] if debug else []),
        (59, pointer, buffer, 12), (59, pointer, counter, 12), (59, image_pointer, image, 0),
        (54, void, main, 0, function), (248, label), *([(8, unused, 3, 1)] if debug else []),
        (61, image_type, loaded, image), (98, vec4, texel, loaded, zero),
        (65, member, coordinate, buffer, zero), (62, coordinate, zero),
        (234, uint, unused + 60, counter, zero, zero, zero), (253,), (56,))


def test_l1_ignores_names_ids_debug_data_and_declaration_order() -> None:
    plain = shader_fingerprint.fingerprint("SPIRV", _compute())
    for variant in (_compute(base=40), _compute(names=True), _compute(debug=True), _compute(types_reversed=True)):
        other = shader_fingerprint.fingerprint("SPIRV", variant)
        assert (other["l0"] == plain["l0"], other["l1"], other["l2"]) == (False, plain["l1"], plain["l2"])


def test_a_changed_constant_is_a_change_of_code_but_not_of_structure() -> None:
    plain, changed = (shader_fingerprint.fingerprint("SPIRV", _compute(constant=value)) for value in (5, 6))
    assert plain["l1"] != changed["l1"] and plain["l2"] == changed["l2"]
    # Only a decoration connects this constant to the shader.
    assert shader_fingerprint.fingerprint("SPIRV", _compute(workgroup=16))["l1"] != plain["l1"]


def test_spirv_features_and_binding_access() -> None:
    result = shader_fingerprint.fingerprint("SPIRV", _compute())
    assert result["features"]["workgroup_size"] == [8, 4, 1]
    assert result["features"]["operations"] == {"image_read": 1, "atomic": 1, "load": 1, "store": 1}
    assert shader_fingerprint.binding_access("SPIRV", _compute()) == {(1, 2): (False, True), (0, 3): (True, False), (0, 4): (True, True)}


@pytest.mark.parametrize("raw", [b"", b"\x03\x02\x23\x07", _compute()[:-4] + b"\xff\xff\xff\xff", b"\0" * 24])
def test_a_broken_module_is_an_error(raw: bytes) -> None:
    with pytest.raises(ValueError):
        spirv.parse(raw)


def _container(**chunks: bytes) -> bytes:
    offsets, body, position = [], b"", 32 + 4 * len(chunks)
    for name, data in chunks.items():
        offsets.append(position + len(body))
        body += name.encode() + struct.pack("<I", len(data)) + data
    return b"DXBC" + bytes(16) + struct.pack("<3I", 1, position + len(body), len(chunks)) + struct.pack(f"<{len(chunks)}I", *offsets) + body


def test_a_d3d_container_is_compared_by_its_code_chunk() -> None:
    first = shader_fingerprint.fingerprint("DXBC", _container(RDEF=b"names", SHEX=b"code"))
    second = shader_fingerprint.fingerprint("DXBC", _container(SHEX=b"code", SPDB=b"debug data"))
    assert first["l0"] != second["l0"] and first["l1"] == second["l1"] and first["language"] == "dxbc"
    assert first["l2"] is None and "disassembly" in first["unavailable"]["l2"]
    assert shader_fingerprint.fingerprint("DXIL", _container(STAT=b"s", DXIL=b"bitcode"))["language"] == "dxil"
    with pytest.raises(ValueError):
        dx_shader.code_chunk(_container(SHEX=b"code")[:-2])


_SM51 = """
cs_5_1
      dcl_uav_typed_texture2d (float,float,float,float) U0[3:3], space=2
      dcl_uav_structured U1[0:0], 16, space=0
      dcl_thread_group 8, 8, 1
   0: ld_structured_indexable(structured_buffer, stride=16)(mixed,mixed,mixed,mixed) r0.x, l(0), l(0), U1[0].xxxx
   1: if_nz r0.x
   2:   mad r0.xy, r0.xxxx, l(2.0, 2.0, 0, 0), l(1.0, 1.0, 0, 0)
   3:   store_uav_typed U0[3].xyzw, vThreadID.xyyy, r0.xyxx  // u7 in a comment
   4: endif
   5: ret
"""
_SM50 = """
   0: ld_uav_typed_indexable(texture2d)(float,float,float,float) r0.x, vThreadID.xyyy, u0.xyzw
   1: imm_atomic_iadd r0.x, u2, l(0), l(1)
   2: store_uav_typed u1.xyzw, vThreadID.xyyy, r0.xxxx
"""
_DXIL = """
; Name                                 Type  Format         Dim      ID      HLSL Bind  Count
; ------------------------------ ---------- ------- ----------- ------- -------------- ------
; Output                                UAV     f32          2d      U0             u1     1
; Counters                              UAV  struct         r/w      U1      u0,space3     1

define void @main() {
  %1 = call %dx.types.Handle @dx.op.createHandle(i32 57, i8 1, i32 0, i32 1, i1 false)  ; CreateHandle(resourceClass,rangeId)
  %2 = call %dx.types.Handle @dx.op.createHandle(i32 57, i8 1, i32 1, i32 0, i1 false)
  %3 = call i32 @dx.op.atomicBinOp.i32(i32 78, %dx.types.Handle %2, i32 0, i32 0, i32 0, i32 undef, i32 1)
  %4 = icmp eq i32 %3, 0
  br i1 %4, label %5, label %6
  call void @dx.op.textureStore.f32(i32 67, %dx.types.Handle %1, i32 0, i32 0, i32 undef, float 1.0, float 1.0, float 1.0, float 1.0, i8 15)
  ret void
}
"""
_DXIL_66 = """
define void @main() {
  %1 = call %dx.types.Handle @dx.op.createHandleFromBinding(i32 217, %dx.types.ResBind { i32 4, i32 4, i32 1, i8 1 }, i32 4, i1 false)
  %2 = call %dx.types.Handle @dx.op.annotateHandle(i32 216, %dx.types.Handle %1, %dx.types.ResourceProperties { i32 4098, i32 1033 })
  %3 = call %dx.types.ResRet.f32 @dx.op.textureLoad.f32(i32 66, %dx.types.Handle %2, i32 undef, i32 0, i32 0, i32 undef, i32 undef, i32 undef, i32 undef)
  %4 = call %dx.types.Handle @dx.op.createHandleFromBinding(i32 217, %dx.types.ResBind zeroinitializer, i32 0, i1 false)
}
"""


@pytest.mark.parametrize(("text", "expected"), [
    (_SM51, {(0, 0): (True, False), (2, 3): (False, True)}),
    (_SM50, {(0, 0): (True, False), (0, 2): (True, True), (0, 1): (False, True)}),
    (_DXIL, {(0, 1): (False, True), (3, 0): (True, True)}),
    (_DXIL_66, {(1, 4): (True, False)}),
], ids=["sm5.1", "sm5.0", "sm6.0", "sm6.6"])
def test_uav_access_from_disassembly(text: str, expected: dict) -> None:
    assert dx_shader.uav_access(text) == expected


def test_features_from_disassembly() -> None:
    assembly = dx_shader.features(_SM51)
    assert (assembly["instructions"], assembly["branches"], assembly["workgroup_size"]) == (6, 1, [8, 8, 1])
    assert assembly["operations"] == {"arithmetic": 1, "image_write": 1, "load": 1}
    assert dx_shader.features(_DXIL)["operations"] == {"atomic": 1, "comparison": 1, "image_write": 1}
    assert dx_shader.features(_DXIL)["branches"] == 1


def test_glsl_ignores_comments_and_spacing_and_an_unknown_language_says_what_is_missing() -> None:
    first, second = (shader_fingerprint.fingerprint("GLSL", text) for text in (b"void main() { }", b"// c\nvoid  main()\n{ /* x */ }"))
    assert first["l1"] == second["l1"] and "l2" in first["unavailable"]
    assert set(shader_fingerprint.fingerprint("OpenGLSPIRVText", b"?")["unavailable"]) == {"l1", "l2"}
