"""Reading a SPIR-V module: canonical form, structure, and which bindings it reads or writes."""
from __future__ import annotations

import struct
from collections import Counter
from dataclasses import dataclass
from typing import Any, Dict, FrozenSet, List, Set, Tuple

MAGIC = 0x07230203
Instruction = Tuple[int, Tuple[int, ...]]

_DEBUG = frozenset({2, 3, 4, 5, 6, 7, 8, 317, 330})  # OpSource* .. OpLine, OpNoLine, OpModuleProcessed
_EXT_INST_IMPORT, _EXT_INST, _ENTRY_POINT, _EXECUTION_MODE = 11, 12, 15, 16
_FUNCTION, _PARAMETER, _CALL, _VARIABLE, _LOAD, _STORE, _COPY_MEMORY = 54, 55, 57, 59, 61, 62, 63
_DECORATE, _LABEL = 71, 248
_EXTENSION, _MEMORY_MODEL, _CAPABILITY, _EXECUTION_MODE_ID = 10, 14, 17, 331
_DECORATIONS = frozenset({_DECORATE, 72, 332, 5632, 5633})  # by target: plain, member, by id, string, member string
_RESULT_FIRST = frozenset({_EXT_INST_IMPORT, 73, *range(19, 40)})  # result id without a result type: imports, groups, types
_BINDING, _DESCRIPTOR_SET, _LOCAL_SIZE = 33, 34, 17
_WORKGROUP_SIZE = (11, 25)  # BuiltIn WorkgroupSize
# Results that still name the memory or image their operands name: access chains, copies, phi and select, image views.
_ALIASES = {65: 2, 66: 2, 67: 2, 70: 2, 83: 2, 86: 2, 100: 2, 60: 2, 245: 2, 169: 3}
_RESOURCE_CLASSES = frozenset({0, 2, 12})  # UniformConstant, Uniform, StorageBuffer

# Which operand words are ids: "i" an id, "l" a literal; the last letter repeats.
# "m" is an optional mask literal followed by ids. Anything absent takes ids only.
_OPERANDS: Dict[int, str] = {
    10: "l", 11: "il", 12: "iiili", 14: "l", 15: "lisi", 16: "il", 17: "l", 21: "il", 22: "il", 23: "iil", 24: "iil",
    25: "iil", 32: "ili", 39: "il", 43: "iil", 50: "iil", 52: "iili", 54: "iili", 59: "iili", 61: "iiil", 62: "iil",
    68: "iiil", 71: "il", 72: "il", 79: "iiiil", 81: "iiil", 82: "iiiil", 246: "iil", 247: "il", 250: "iiil", 251: "iili",
    87: "iiiim", 88: "iiiim", 89: "iiiiim", 90: "iiiiim", 91: "iiiim", 92: "iiiim", 93: "iiiiim", 94: "iiiiim",
    95: "iiiim", 96: "iiiiim", 97: "iiiiim", 98: "iiiim", 99: "iiim",
    305: "iiiim", 306: "iiiim", 307: "iiiiim", 308: "iiiiim", 309: "iiiim", 310: "iiiim", 311: "iiiiim", 312: "iiiiim",
    331: "ili", 332: "ili", 5632: "il", 5633: "il",
    313: "iiiim", 314: "iiiiim", 315: "iiiiim", 320: "iiiim", 342: "iiili",
    **{opcode: "iiili" for opcode in range(349, 365)},
}
_CATEGORIES: Tuple[Tuple[str, FrozenSet[int]], ...] = (
    ("image_sample", frozenset({*range(87, 95), *range(305, 313)})), ("image_fetch", frozenset({95, 313})),
    ("image_gather", frozenset({96, 97, 314, 315})), ("image_read", frozenset({98, 320})), ("image_write", frozenset({99})),
    ("atomic", frozenset(range(227, 243))), ("derivative", frozenset(range(207, 216))),
    ("discard", frozenset({252, 4416, 5380})), ("arithmetic", frozenset(range(126, 153))),
    ("comparison", frozenset(range(154, 192))), ("bitwise", frozenset(range(194, 206))),
    ("conversion", frozenset(range(109, 125))), ("load", frozenset({_LOAD})), ("store", frozenset({_STORE})),
    ("ext_inst", frozenset({_EXT_INST})), ("subgroup", frozenset(range(333, 367))), ("barrier", frozenset({224, 225})),
    ("call", frozenset({_CALL})),
)


@dataclass(frozen=True)
class Module:
    instructions: Tuple[Instruction, ...]
    version: int


def parse(raw: bytes) -> Module:
    if len(raw) < 20 or len(raw) % 4:
        raise ValueError("SPIR-V module is truncated")
    words = struct.unpack(f"<{len(raw) // 4}I", raw)
    if words[0] != MAGIC:
        raise ValueError("Not a little-endian SPIR-V module")
    instructions, position = [], 5
    while position < len(words):
        count, opcode = words[position] >> 16, words[position] & 0xFFFF
        if count == 0 or position + count > len(words):
            raise ValueError("SPIR-V instruction exceeds the module")
        instructions.append((opcode, words[position + 1:position + count]))
        position += count
    return Module(tuple(instructions), words[1])


def _string_words(operands: Tuple[int, ...], start: int) -> int:
    """How many words the zero-terminated string at ``start`` takes."""
    for index in range(start, len(operands)):
        if any((operands[index] >> shift) & 0xFF == 0 for shift in (0, 8, 16, 24)):
            return index - start + 1
    return len(operands) - start


def _text(operands: Tuple[int, ...], start: int) -> str:
    return struct.pack(f"<{len(operands) - start}I", *operands[start:]).split(b"\0", 1)[0].decode("utf-8", "replace")


def _id_positions(opcode: int, operands: Tuple[int, ...]) -> List[bool]:
    pattern = _OPERANDS.get(opcode, "i")
    flags: List[bool] = []
    for letter in pattern[:-1]:
        flags.extend([False] * _string_words(operands, len(flags)) if letter == "s" else [letter == "i"])
    rest = len(operands) - len(flags)
    if opcode == 251:  # OpSwitch: literal and label pairs after the default label
        flags = [True, True] + [index % 2 == 1 for index in range(len(operands) - 2)]
    elif rest > 0:
        flags.extend([False, *[True] * (rest - 1)] if pattern[-1] == "m" else [pattern[-1] == "i"] * rest)
    return flags[:len(operands)]


def executable(module: Module) -> List[Instruction]:
    """The module without names, source, line information, non-semantic instruction sets and what enables them."""
    non_semantic = {operands[0] for opcode, operands in module.instructions
                    if opcode == _EXT_INST_IMPORT and _text(operands, 1).startswith("NonSemantic.")}
    return [(opcode, operands) for opcode, operands in module.instructions
            if opcode not in _DEBUG and not (opcode == _EXT_INST_IMPORT and operands[0] in non_semantic)
            and not (opcode == _EXTENSION and _text(operands, 0) == "SPV_KHR_non_semantic_info")
            and not (opcode == _EXT_INST and operands[2] in non_semantic)]


def canonical_bytes(module: Module) -> bytes:
    """The code in one spelling: equal for modules that differ only in names, ids, debug data or declaration order.

    Types, constants, variables and decorations are written where the code first needs them, and ids are numbered in
    that order, so what nothing uses does not appear.
    """
    instructions = executable(module)
    code_start = next((index for index, (opcode, _) in enumerate(instructions) if opcode == _FUNCTION), len(instructions))
    declarations: Dict[int, Instruction] = {}
    decorations: Dict[int, List[Instruction]] = {}
    capabilities: List[Instruction] = []
    roots: List[Instruction] = []
    for instruction in instructions[:code_start]:
        opcode, operands = instruction
        if opcode in _DECORATIONS:
            decorations.setdefault(operands[0], []).append(instruction)
        elif opcode in (_CAPABILITY, _EXTENSION):
            capabilities.append(instruction)
        elif opcode in _RESULT_FIRST:
            declarations[operands[0]] = instruction
        elif opcode in (_ENTRY_POINT, _EXECUTION_MODE, _EXECUTION_MODE_ID, _MEMORY_MODEL):
            roots.append(instruction)
        else:
            declarations[operands[1]] = instruction

    # A specialised workgroup size is a constant no code refers to.
    roots += [declarations.pop(target) for target, items in decorations.items() if target in declarations
              and any(operands[1:] == _WORKGROUP_SIZE for _, operands in items)]

    numbers: Dict[int, int] = {}
    words: List[int] = [module.version]

    def emit(instruction: Instruction) -> None:
        opcode, operands = instruction
        flags = _id_positions(opcode, operands)
        ids = [word for word, is_id in zip(operands, flags) if is_id]
        for word in ids:
            declaration = declarations.pop(word, None)
            if declaration is not None and declaration is not instruction:
                emit(declaration)
        first_seen = [word for word in dict.fromkeys(ids) if word not in numbers]
        words.append((len(operands) + 1) << 16 | opcode)
        words.extend(numbers.setdefault(word, len(numbers) + 1) if is_id else word for word, is_id in zip(operands, flags))
        for word in first_seen:
            for decoration in decorations.pop(word, ()):
                emit(decoration)

    for instruction in (*sorted(capabilities), *roots, *instructions[code_start:]):
        emit(instruction)
    return struct.pack(f"<{len(words)}I", *words)


def features(module: Module) -> Dict[str, Any]:
    """What the code does, without how it is spelled: control flow, instruction mix, interface size."""
    instructions = executable(module)
    counts = Counter(opcode for opcode, _ in instructions)
    in_function = False
    size = 0
    for opcode, _ in instructions:
        in_function = in_function or opcode == _FUNCTION
        size += in_function
    entry = next((operands for opcode, operands in instructions if opcode == _ENTRY_POINT), None)
    workgroup = next((list(operands[2:5]) for opcode, operands in instructions
                      if opcode == _EXECUTION_MODE and operands[1] == _LOCAL_SIZE), None)
    return {
        "functions": counts[_FUNCTION], "blocks": counts[_LABEL], "loops": counts[246], "branches": counts[250],
        "switches": counts[251], "instructions": size,
        "operations": {name: total for name, opcodes in _CATEGORIES if (total := sum(counts[op] for op in opcodes))},
        "workgroup_size": workgroup,
        "interface_variables": len(entry) - 2 - _string_words(entry, 2) if entry else 0,
    }


def binding_access(module: Module) -> Dict[Tuple[int, int], Tuple[bool, bool]]:
    """``(set, binding) -> (reads, writes)`` for every resource variable the code can reach.

    Static: it says what the code contains, not which branch ran. Memory reached
    through raw device addresses belongs to no binding and is not listed.
    """
    slots: Dict[int, Dict[int, int]] = {}
    bases: Dict[int, Set[int]] = {}
    parameters: Dict[int, List[int]] = {}
    calls: List[Tuple[int, Tuple[int, ...]]] = []
    images: Set[int] = set()
    function = 0
    for opcode, operands in module.instructions:
        if opcode == _DECORATE and operands[1] in (_BINDING, _DESCRIPTOR_SET):
            slots.setdefault(operands[0], {})[operands[1]] = operands[2]
        elif opcode == _VARIABLE and operands[2] in _RESOURCE_CLASSES:
            bases[operands[1]] = {operands[1]}
            if operands[2] == 0:
                images.add(operands[1])
        elif opcode == _FUNCTION:
            function = operands[1]
        elif opcode == _PARAMETER:
            parameters.setdefault(function, []).append(operands[1])
        elif opcode == _CALL:
            calls.append((operands[2], operands[3:]))

    def named(value: int) -> Set[int]:
        return bases.get(value, set())

    changed = True
    while changed:  # Parameters and phis can name a resource before its definition is seen.
        changed = False
        flows = [(operands[1], operands[_ALIASES[opcode]:]) for opcode, operands in module.instructions if opcode in _ALIASES]
        flows += [(operands[1], operands[2:3]) for opcode, operands in module.instructions
                  if opcode == _LOAD and named(operands[2]) & images]
        flows += [(parameter, (argument,)) for callee, arguments in calls
                  for parameter, argument in zip(parameters.get(callee, ()), arguments)]
        for result, sources in flows:
            reached = set().union(*(named(source) for source in sources))
            if not reached <= named(result):
                bases[result] = named(result) | reached
                changed = True

    reads: Set[int] = set()
    writes: Set[int] = set()
    for opcode, operands in module.instructions:
        if opcode == _LOAD:
            reads |= named(operands[2]) - images
        elif opcode == _STORE:
            writes |= named(operands[0])
        elif opcode == _COPY_MEMORY:
            writes |= named(operands[0])
            reads |= named(operands[1])
        elif 87 <= opcode <= 98 or 305 <= opcode <= 315 or opcode == 320:
            reads |= named(operands[2])
        elif opcode == 99:
            writes |= named(operands[0])
        elif opcode == 228:  # OpAtomicStore
            writes |= named(operands[0])
        elif 227 <= opcode <= 242:
            reads |= named(operands[2])
            if opcode != 227:
                writes |= named(operands[2])
    return {(slot.get(_DESCRIPTOR_SET, 0), slot[_BINDING]): (variable in reads, variable in writes)
            for variable, slot in slots.items() if _BINDING in slot and variable in bases}
