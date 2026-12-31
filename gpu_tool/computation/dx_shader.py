"""Reading D3D shaders: the code inside a DXBC container, and what its disassembly says about it.

Disassembly is DXBC assembly (shader model 4 and 5) or the LLVM IR text dxc
prints for DXIL (shader model 6). Both are text formats fixed by their tools;
an instruction neither table knows is counted but not classified.
"""
from __future__ import annotations

import re
import struct
from collections import Counter
from typing import Any, Dict, Iterable, List, Tuple

_CODE_CHUNKS = (b"DXIL", b"SHEX", b"SHDR")

_ASM_PROFILE = re.compile(r"[a-z]{2}_\d_\d$")
_ASM_LINE = re.compile(r"^\s*(?:\d+:\s*)?([a-z][a-z0-9_]*)\b(.*)$")
_ASM_UAV = re.compile(r"\bu(\d+)(?:\[(\d+)\])?", re.IGNORECASE)
_ASM_UAV_DECLARATION = re.compile(r"\bU(\d+)\[(\d+):\d+\].*?\bspace\s*=\s*(\d+)")
_ASM_CATEGORIES: Tuple[Tuple[str, re.Pattern[str]], ...] = tuple((name, re.compile(pattern)) for name, pattern in (
    ("image_sample", r"sample"), ("image_gather", r"gather4"), ("atomic", r"(imm_)?atomic_"),
    ("image_read", r"ld_uav"), ("image_write", r"store_uav"), ("load", r"ld"), ("store", r"store_"),
    ("derivative", r"deriv_"), ("discard", r"discard"), ("barrier", r"sync"), ("call", r"call"),
    ("comparison", r"[iud]?(eq|ne|ge|lt)$"), ("conversion", r"(ftoi|ftou|itof|utof|dtof|ftod|f16tof32|f32tof16)"),
    ("bitwise", r"(and|or|xor|not|ishl|ishr|ushr|bfi|[iu]bfe|countbits|firstbit)"),
    ("arithmetic", r"([iud]?(add|mul|mad|div|min|max|neg)|dp[234]|sqrt|rsq|rcp|exp|log|frc|round|sincos|dfma)"),
))
_DXIL_CALL = re.compile(r"(?:(%[\w.]+)\s*=\s*)?call\s.*?@dx\.op\.(\w+)[\w.]*\((.*)$")
_DXIL_CATEGORIES: Tuple[Tuple[str, re.Pattern[str]], ...] = tuple((name, re.compile(pattern)) for name, pattern in (
    ("image_sample", r"sample"), ("image_gather", r"textureGather"), ("image_fetch", r"textureLoad"),
    ("image_write", r"textureStore"), ("atomic", r"atomic"), ("load", r"(rawB|b)ufferLoad|cbufferLoad"),
    ("store", r"(rawB|b)ufferStore"), ("derivative", r"deriv"), ("discard", r"discard"), ("barrier", r"barrier"),
    ("subgroup", r"(wave|quad)"),
))
_LLVM_CATEGORIES = {"fadd": "arithmetic", "fsub": "arithmetic", "fmul": "arithmetic", "fdiv": "arithmetic", "add": "arithmetic",
                    "sub": "arithmetic", "mul": "arithmetic", "icmp": "comparison", "fcmp": "comparison", "and": "bitwise",
                    "or": "bitwise", "xor": "bitwise", "shl": "bitwise", "lshr": "bitwise", "ashr": "bitwise"}
_DXIL_READS = frozenset({"textureLoad", "bufferLoad", "rawBufferLoad", "rawBufferVectorLoad"})
_DXIL_WRITES = frozenset({"textureStore", "textureStoreSample", "bufferStore", "rawBufferStore", "rawBufferVectorStore"})
_DXIL_UPDATES = frozenset({"atomicBinOp", "atomicCompareExchange", "bufferUpdateCounter"})
_HANDLE = re.compile(r"%dx\.types\.Handle (%[\w.]+)")
_RESOURCE_ROW = re.compile(r"^;.*\bU(\d+)\s+u(\d+)(?:,space(\d+))?\s", re.MULTILINE)
_BINDING = re.compile(r"%dx\.types\.ResBind (?:\{ i32 (-?\d+), i32 -?\d+, i32 (\d+), i8 (\d+) \}|zeroinitializer)")


def is_container(raw: bytes) -> bool:
    return raw[:4] == b"DXBC"


def code_chunk(raw: bytes) -> Tuple[str, bytes]:
    """The chunk holding the instructions, without the reflection, signature, statistics and debug chunks around it."""
    if len(raw) < 32 or not is_container(raw):
        raise ValueError("Not a DXBC container")
    count, = struct.unpack_from("<I", raw, 28)
    if len(raw) < 32 + count * 4:
        raise ValueError("DXBC container is truncated")
    chunks: Dict[bytes, bytes] = {}
    for offset in struct.unpack_from(f"<{count}I", raw, 32):
        if offset + 8 > len(raw):
            raise ValueError("DXBC chunk exceeds the container")
        size, = struct.unpack_from("<I", raw, offset + 4)
        if offset + 8 + size > len(raw):
            raise ValueError("DXBC chunk exceeds the container")
        chunks[raw[offset:offset + 4]] = raw[offset + 8:offset + 8 + size]
    for name in _CODE_CHUNKS:
        if name in chunks:
            return name.decode(), chunks[name]
    raise ValueError("DXBC container holds no shader code")


def is_dxil_text(disassembly: str) -> bool:
    return "@dx.op." in disassembly or "define void" in disassembly


def _asm(disassembly: str) -> Iterable[Tuple[str, str]]:
    for line in disassembly.splitlines():
        match = _ASM_LINE.match(line.split("//", 1)[0])
        if match is not None and not _ASM_PROFILE.match(match.group(1)):
            yield match.group(1), match.group(2)


def features(disassembly: str) -> Dict[str, Any]:
    return _dxil_features(disassembly) if is_dxil_text(disassembly) else _asm_features(disassembly)


def _asm_features(disassembly: str) -> Dict[str, Any]:
    operations: Counter[str] = Counter()
    flow: Counter[str] = Counter()
    size, workgroup = 0, None
    for opcode, operands in _asm(disassembly):
        if opcode.startswith("dcl_"):
            if opcode == "dcl_thread_group":
                workgroup = [int(value) for value in re.findall(r"\d+", operands)][:3]
            continue
        size += 1
        flow[opcode.split("_")[0]] += 1
        category = next((name for name, pattern in _ASM_CATEGORIES if pattern.match(opcode)), None)
        if category is not None:
            operations[category] += 1
    return {"loops": flow["loop"], "branches": flow["if"], "switches": flow["switch"], "instructions": size,
            "operations": dict(sorted(operations.items())), "workgroup_size": workgroup}


def _dxil_features(disassembly: str) -> Dict[str, Any]:
    operations: Counter[str] = Counter()
    size = branches = switches = loops = 0
    for line in disassembly.splitlines():
        text = line.split(";", 1)[0].strip()
        if not line.startswith("  ") or not text:
            continue
        size += 1
        branches += text.startswith("br i1")
        switches += text.startswith("switch ")
        loops += "!llvm.loop" in text
        call = _DXIL_CALL.match(text)
        name = call.group(2) if call is not None else ""
        category = (next((label for label, pattern in _DXIL_CATEGORIES if pattern.match(name)), None) if name
                    else _LLVM_CATEGORIES.get(text.split("= ", 1)[-1].split(" ", 1)[0]))
        if category is not None:
            operations[category] += 1
    return {"loops": loops, "branches": branches, "switches": switches, "instructions": size,
            "operations": dict(sorted(operations.items())), "workgroup_size": None}


def uav_access(disassembly: str) -> Dict[Tuple[int, int], Tuple[bool, bool]]:
    """``(space, register) -> (reads, writes)`` of every UAV the disassembly names; bindless heap access has no register."""
    return _dxil_uav_access(disassembly) if is_dxil_text(disassembly) else _asm_uav_access(disassembly)


def _asm_uav_access(disassembly: str) -> Dict[Tuple[int, int], Tuple[bool, bool]]:
    ranges = {int(index): (int(space), int(register)) for index, register, space in _ASM_UAV_DECLARATION.findall(disassembly)}
    result: Dict[Tuple[int, int], Tuple[bool, bool]] = {}
    for opcode, operands in _asm(disassembly):
        reads = opcode.startswith(("ld_uav", "ld_structured", "ld_raw", "atomic_", "imm_atomic_"))
        writes = opcode.startswith(("store_", "atomic_", "imm_atomic_"))
        if not reads and not writes:
            continue
        for index, _ in _ASM_UAV.findall(operands):
            slot = ranges.get(int(index), (0, int(index)))
            known = result.get(slot, (False, False))
            result[slot] = (known[0] or reads, known[1] or writes)
    return result


def _dxil_uav_access(disassembly: str) -> Dict[Tuple[int, int], Tuple[bool, bool]]:
    rows = {int(index): (int(space or 0), int(register)) for index, register, space in _RESOURCE_ROW.findall(disassembly)}
    handles: Dict[str, Tuple[int, int]] = {}
    result: Dict[Tuple[int, int], Tuple[bool, bool]] = {}
    for line in disassembly.splitlines():
        call = _DXIL_CALL.match(line.strip())
        if call is None:
            continue
        target, name, arguments = call.groups()
        if name == "createHandle":
            values: List[str] = [part.strip().split(" ")[-1] for part in arguments.split(",")]
            if values[1] == "1" and values[2].isdigit() and int(values[2]) in rows:
                handles[target] = rows[int(values[2])]
        elif name == "createHandleFromBinding":
            binding = _BINDING.search(arguments)
            if binding is not None and binding.group(3) == "1":
                handles[target] = (int(binding.group(2)), int(binding.group(1)))
        else:
            used = _HANDLE.search(arguments)
            slot = handles.get(used.group(1)) if used is not None else None
            if slot is None:
                continue
            if name == "annotateHandle":
                handles[target] = slot
                continue
            known = result.get(slot, (False, False))
            result[slot] = (known[0] or name in _DXIL_READS | _DXIL_UPDATES, known[1] or name in _DXIL_WRITES | _DXIL_UPDATES)
    return result
