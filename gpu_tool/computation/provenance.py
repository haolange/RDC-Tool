"""Tracing a resource's content back to what produced it.

The trace is a graph of resource versions. An edge points from a version to
one that the events writing it read, or that its producing pass started from.
Its precision is the event: a pass that writes a target in many draws depends on
the inputs of exactly those draws, not on everything the pass touched.
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from typing import Collection, Dict, List, Mapping, Sequence, Set, Tuple

from gpu_tool.computation.frame import INFERRED, Frame
from gpu_tool.computation.passes import Pass
from gpu_tool.computation.versions import Version

Key = Tuple[str, int]  # resource id and version number


@dataclass(slots=True)
class Node:
    resource_id: str
    version: Version
    depth: int
    writers: List[int]  # the events whose inputs were followed
    frontier: str = ""  # why the trace stops here


@dataclass(slots=True)
class Link:
    target: Key
    source: Key
    pass_index: int
    event_ids: List[int]
    usages: List[str]
    certainty: str


@dataclass(slots=True)
class Trace:
    nodes: Dict[Key, Node] = field(default_factory=dict)
    links: List[Link] = field(default_factory=list)


def version_at(versions: Sequence[Version], event_id: int | None) -> Version:
    """The version visible after ``event_id``, or at the end of the frame."""
    return next((version for version in reversed(versions)
                 if version.producer is None or event_id is None or version.event_ids[0] <= event_id), versions[0])


def _stop_reason(frame: Frame, version: Version, writers: Sequence[int]) -> str:
    if version.producer is None:
        return "before_frame"
    accesses = [access for event_id in writers for access in frame.accesses_by_event.get(event_id, ())]
    if any(access.role == "cpu" and access.resource_id == version.resource_id for access in accesses):
        return "cpu_write"
    # The geometry an acceleration structure is built from is given by address, so no input is recorded.
    return "untracked_inputs" if any(frame.actions_by_event[event_id].kind == "acceleration_structure"
                                     for event_id in writers) else ""


def trace(frame: Frame, passes: Sequence[Pass], versions: Mapping[str, List[Version]], resource_id: str, *,
          event_id: int | None = None, writer_events: Collection[int] | None = None,
          max_depth: int = 8, max_nodes: int = 200) -> Trace:
    """Walk back breadth first from the content of ``resource_id`` as it is after ``event_id``.

    ``writer_events`` narrows the first step to known writers, such as the events a pixel history names: the trace
    starts at the last version one of them wrote.
    """
    result = Trace()
    start = version_at(versions[resource_id], event_id)
    if writer_events is not None:
        start = next((version for version in versions[resource_id][start.number:0:-1]
                      if any(event in writer_events for event in version.event_ids)), versions[resource_id][0])
    queue: deque[Key] = deque([(resource_id, start.number)])
    writers = [event for event in start.event_ids
               if (event_id is None or event <= event_id) and (writer_events is None or event in writer_events)]
    result.nodes[queue[0]] = Node(resource_id, start, 0, writers)
    while queue:
        key = queue.popleft()
        node = result.nodes[key]
        version = node.version
        node.frontier = _stop_reason(frame, version, node.writers)
        if version.producer is None:
            continue
        if node.depth >= max_depth:
            node.frontier = "max_depth"
            continue
        for link in _sources(frame, passes, versions, key, node):
            known = result.nodes.get(link.source)
            if known is None:
                if len(result.nodes) >= max_nodes:
                    node.frontier = "max_nodes"
                    continue
                source = versions[link.source[0]][link.source[1]]
                result.nodes[link.source] = Node(link.source[0], source, node.depth + 1, list(source.event_ids))
                queue.append(link.source)
            result.links.append(link)
    return result


def _sources(frame: Frame, passes: Sequence[Pass], versions: Mapping[str, List[Version]], key: Key, node: Node) -> List[Link]:
    version = node.version
    assert version.producer is not None
    found: Dict[Key, Link] = {}

    def add(source: Key, events: Sequence[int], usages: Sequence[str], certainty: str) -> None:
        link = found.setdefault(source, Link(key, source, version.producer, [], [], certainty))
        link.event_ids = sorted({*link.event_ids, *events})
        link.usages = sorted({*link.usages, *usages})
        link.certainty = min(link.certainty, certainty, key=("exact", "derived", "inferred", "unresolved").index)

    writers: Set[int] = set(node.writers)
    for event_id in sorted(writers):
        for access in frame.accesses_by_event.get(event_id, ()):
            if not access.reads or access.role == "attachment" and access.resource_id == version.resource_id:
                continue
            source = _version_read_at(versions[access.resource_id], version.producer, event_id)
            if (access.resource_id, source.number) != key:
                add((access.resource_id, source.number), [event_id], [access.usage], access.certainty)
    if version.previous in ("loaded", "may_persist"):
        previous = versions[version.resource_id][version.number - 1]
        load = next((consumer for consumer in previous.consumers
                     if consumer.pass_index == version.producer and consumer.kind == "load"), None)
        if load is not None:
            add((version.resource_id, previous.number), load.event_ids, load.usages, load.certainty)
        else:
            add((version.resource_id, previous.number), [], ["may_persist"], INFERRED)
    return list(found.values())


def _version_read_at(versions: Sequence[Version], pass_index: int, event_id: int) -> Version:
    """The version a read at ``event_id`` in ``pass_index`` sees: one written by this pass only if written before."""
    for version in reversed(versions):
        if version.producer is None or version.producer < pass_index or (
                version.producer == pass_index and version.event_ids[0] < event_id):
            return version
    return versions[0]
