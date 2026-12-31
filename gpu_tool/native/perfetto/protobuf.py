"""Reading protobuf's wire format without a schema compiler: the few messages we need, named by field number."""

from __future__ import annotations

import struct
from typing import Dict, Iterator, List, Tuple, Union

Value = Union[int, memoryview]
Message = Dict[int, List[Value]]

VARINT, FIXED64, LENGTH_DELIMITED, FIXED32 = 0, 1, 2, 5


class MalformedMessage(ValueError):
    """The bytes are not a protobuf message."""


def _varint(data: memoryview, position: int) -> Tuple[int, int]:
    result = shift = 0
    while True:
        if position >= len(data) or shift > 63:
            raise MalformedMessage("truncated or oversized varint")
        byte = data[position]
        position += 1
        result |= (byte & 0x7F) << shift
        if byte < 0x80:
            return result, position
        shift += 7


def fields(data: memoryview) -> Iterator[Tuple[int, Value]]:
    """Each field as (number, value): an unsigned integer, or the bytes of a string, message or packed list."""
    position, size = 0, len(data)
    while position < size:
        key, position = _varint(data, position)
        number, kind = key >> 3, key & 7
        if kind == VARINT:
            value, position = _varint(data, position)
            yield number, value
            continue
        if kind == LENGTH_DELIMITED:
            length, position = _varint(data, position)
        elif kind in (FIXED64, FIXED32):
            length = 8 if kind == FIXED64 else 4
        else:
            raise MalformedMessage(f"unsupported wire type {kind}")
        if number == 0 or position + length > size:
            raise MalformedMessage("truncated field")
        chunk = data[position:position + length]
        position += length
        yield number, chunk if kind == LENGTH_DELIMITED else int.from_bytes(chunk, "little")


def parse(data: Value) -> Message:
    message: Message = {}
    for number, value in fields(_bytes(data)):
        message.setdefault(number, []).append(value)
    return message


def _bytes(value: Value) -> memoryview:
    if isinstance(value, int):
        raise MalformedMessage("expected a length-delimited field")
    return value


def integer(message: Message, number: int, default: int = 0) -> int:
    """The last value of a scalar field, as protobuf defines it for repeated occurrences."""
    value = message[number][-1] if number in message else default
    if not isinstance(value, int):
        raise MalformedMessage(f"field {number} is not a number")
    return value


def signed(value: int) -> int:
    return value - (1 << 64) if value >> 63 else value


def double(value: Value) -> float:
    if not isinstance(value, int):
        raise MalformedMessage("expected a fixed64 field")
    return struct.unpack("<d", value.to_bytes(8, "little"))[0]


def text(message: Message, number: int) -> str:
    return bytes(_bytes(message[number][-1])).decode("utf-8", "replace") if number in message else ""


def integers(message: Message, number: int) -> List[int]:
    """A repeated scalar field, packed or not."""
    values: List[int] = []
    for value in message.get(number, ()):
        if isinstance(value, int):
            values.append(value)
            continue
        position = 0
        while position < len(value):
            item, position = _varint(value, position)
            values.append(item)
    return values


def messages(message: Message, number: int) -> List[Message]:
    return [parse(value) for value in message.get(number, ())]
