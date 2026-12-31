"""Fingerprints of a shader at three levels of abstraction, and which bindings its code reads or writes.

- L0: the exact bytes the API was given.
- L1: the code alone. Names, ids, source text and debug, reflection and signature data do not change it.
- L2: control flow and instruction mix. Equal for code that differs only in constants or operand choice.

Equal at one level implies nothing about the one above it. What a shader is
for, and whether two versions mean the same, is a judgement left to the reader.
"""
from __future__ import annotations

import hashlib
import json
import re
from typing import Any, Dict, Tuple

from gpu_tool.computation import dx_shader, spirv

_GLSL_COMMENT = re.compile(r"/\*.*?\*/|//[^\n]*", re.DOTALL)


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def language_of(encoding: str, raw: bytes) -> str:
    if raw[:4] == spirv.MAGIC.to_bytes(4, "little"):
        return "spirv"
    if dx_shader.is_container(raw):
        return dx_shader.code_chunk(raw)[0].lower().replace("shex", "dxbc").replace("shdr", "dxbc")
    return encoding.lower()


def fingerprint(encoding: str, raw: bytes, disassembly: str = "") -> Dict[str, Any]:
    """Levels that this shader's language and the available disassembly do not support carry a reason instead."""
    language = language_of(encoding, raw)
    features: Dict[str, Any] | None = None
    if language == "spirv":
        module = spirv.parse(raw)
        code: bytes | None = spirv.canonical_bytes(module)
        features = spirv.features(module)
    elif language in ("dxbc", "dxil"):
        code = dx_shader.code_chunk(raw)[1]
        features = dx_shader.features(disassembly) if disassembly else None
    elif language == "glsl":
        code = " ".join(_GLSL_COMMENT.sub(" ", raw.decode("utf-8", "replace")).split()).encode()
    else:
        code = None
    return {
        "language": language,
        "byte_size": len(raw),
        "l0": _sha256(raw),
        "l1": _sha256(code) if code is not None else None,
        "l2": _sha256(json.dumps([language, features], sort_keys=True).encode()) if features is not None else None,
        "features": features,
        "unavailable": {
            **({} if code is not None else {"l1": f"no code normalisation for {language}"}),
            **({} if features is not None else {"l2": "no disassembly to read control flow from"
                                                if language in ("dxbc", "dxil") else f"no structural reader for {language}"}),
        },
    }


def binding_access(encoding: str, raw: bytes, disassembly: str = "") -> Dict[Tuple[int, int], Tuple[bool, bool]]:
    """``(set or space, binding or register) -> (reads, writes)`` of read-write bindings, as far as the code shows it."""
    language = language_of(encoding, raw)
    if language == "spirv":
        return spirv.binding_access(spirv.parse(raw))
    return dx_shader.uav_access(disassembly) if language in ("dxbc", "dxil") and disassembly else {}
