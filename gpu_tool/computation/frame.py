"""The recorded frame as plain data: what every analysis in this package starts from.

A backend fills these records from its own capture format. Resource and event
ids are opaque strings and integers; nothing here knows where they came from.

Certainty of a statement, strongest first:

- ``exact``: the API recorded it (a copy source, a vertex fetch, a load op, depth writes switched off).
- ``derived``: it follows from recorded state or shader code, but not that it took effect
  (a texture the shader samples, a colour target a draw may not have covered).
- ``inferred``: the most the record allows; the opposite is possible (a read-write binding
  whose shader was not inspected, contents that may survive a partial write).
- ``unresolved``: the record cannot say.
"""
from __future__ import annotations

from bisect import bisect_left
from dataclasses import dataclass, field
from functools import cached_property
from typing import Dict, List, Mapping, Tuple

EXACT, DERIVED, INFERRED, UNRESOLVED = CERTAINTIES = ("exact", "derived", "inferred", "unresolved")


def weakest(*certainties: str) -> str:
    return max(certainties, key=CERTAINTIES.index)


@dataclass(frozen=True, slots=True)
class Subresource:
    """A mip and array-slice range of a texture."""

    first_mip: int
    mips: int
    first_slice: int
    slices: int

    def covers(self, mip: int, slice_: int) -> bool:
        return (self.first_mip <= mip < self.first_mip + self.mips
                and self.first_slice <= slice_ < self.first_slice + self.slices)


@dataclass(frozen=True, slots=True)
class Action:
    """One GPU action or pass boundary. ``kind`` is draw, dispatch, acceleration_structure, copy, resolve, clear,
    mips, present, pass_begin, pass_next, pass_end or boundary (of a command buffer)."""

    event_id: int
    kind: str
    name: str = ""
    markers: Tuple[str, ...] = ()
    color_outputs: Tuple[str, ...] = ()
    depth_output: str = ""
    destination: str = ""  # what a clear or transfer writes
    size: Tuple[int, ...] = ()  # indices/vertices and instances of a draw, groups of a dispatch
    # Load or store op by role ("color", "depth") where a pass boundary records one.
    pass_ops: Mapping[str, str] = field(default_factory=dict)
    starts: Tuple[int, ...] = ()  # first index, base vertex, first vertex and first instance of a draw


@dataclass(frozen=True, slots=True)
class Access:
    """One use of a resource by the action at ``event_id``. ``role`` is shader, fetch, transfer, attachment, clear,
    discard, cpu or present."""

    event_id: int
    resource_id: str
    usage: str
    role: str
    reads: bool
    writes: bool
    certainty: str


@dataclass(frozen=True, slots=True)
class Resource:
    resource_id: str
    name: str
    kind: str  # texture or buffer
    signature: Tuple[object, ...]  # everything but identity and name: dimensions, format, byte size
    mips: int = 1
    slices: int = 1
    named: bool = True  # False when the name was generated from the id

    @property
    def subresources(self) -> int:
        return self.mips * self.slices if self.kind == "texture" else 1


@dataclass(frozen=True)
class Frame:
    actions: Tuple[Action, ...]
    accesses: Tuple[Access, ...]
    resources: Mapping[str, Resource]

    @cached_property
    def actions_by_event(self) -> Dict[int, Action]:
        return {action.event_id: action for action in self.actions}

    @cached_property
    def accesses_by_event(self) -> Dict[int, List[Access]]:
        result: Dict[int, List[Access]] = {}
        for access in self.accesses:
            result.setdefault(access.event_id, []).append(access)
        return result

    def action_at(self, event_id: int) -> Action | None:
        """The action an API-call event belongs to: the first one at or after it."""
        index = bisect_left(self.actions, event_id, key=lambda action: action.event_id)
        return self.actions[index] if index < len(self.actions) else None

    def name_of(self, resource_id: str) -> str:
        resource = self.resources.get(resource_id)
        return resource.name if resource is not None else resource_id
