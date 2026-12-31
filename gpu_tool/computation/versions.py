"""Resource versions and the dependencies between passes.

A resource starts the frame at version 0, its content before the first captured
command. Every pass that writes it creates the next version, so a version has
one producer. Reads attach to the version visible at the reading event.

A write rarely proves that nothing of the old content survives, so each version
says what became of the one before it (``previous``):

- ``replaced``: cleared or discarded first; nothing of it is left.
- ``loaded``: the pass started from it, as its load op says.
- ``may_persist``: nothing says so, and the write may have covered only a part.

This holds per subresource. Seen as one resource, a texture with several mips or
slices never counts as ``replaced`` by a write to one of them.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable, Dict, Iterable, List, Sequence

from gpu_tool.computation.frame import DERIVED, EXACT, INFERRED, Access, Frame, weakest
from gpu_tool.computation.passes import API_PASS, Pass


@dataclass(slots=True)
class Consumer:
    pass_index: int
    event_ids: List[int]
    usages: List[str]
    certainty: str
    kind: str = "read"  # read or load


@dataclass(slots=True)
class Version:
    resource_id: str
    number: int
    producer: int | None  # pass index; None for the content before the frame
    event_ids: List[int]
    usages: List[str]
    certainty: str  # that the pass wrote the resource at all, not that every event did
    previous: str = ""  # replaced, loaded or may_persist; empty for version 0
    consumers: List[Consumer] = field(default_factory=list)
    # consumed; carried (unread, but may live on in the next version); overwritten_unread;
    # discarded (by the store op); or frame_end (unread in the frame, still there when it ends)
    outcome: str = ""
    stored: bool = True  # False when the pass ended with a discarding store op


@dataclass(frozen=True, slots=True)
class Edge:
    producer: int
    consumer: int
    resource_id: str
    version: int
    kind: str  # read, load or persist
    usages: tuple[str, ...]
    certainty: str


def _strongest(accesses: Sequence[Access]) -> str:
    return min((access.certainty for access in accesses), key=(EXACT, DERIVED, INFERRED, "unresolved").index)


def _consumer(pass_index: int, accesses: Sequence[Access], certainty: str = "", kind: str = "read") -> Consumer:
    return Consumer(pass_index, sorted({access.event_id for access in accesses}),
                    sorted({access.usage for access in accesses}), certainty or _strongest(accesses), kind)


def _resource_versions(resource_id: str, passes: Sequence[Pass], by_pass: Dict[int, List[Access]],
                       single_subresource: bool, selected: bool) -> List[Version]:
    current = Version(resource_id, 0, None, [], [], EXACT)
    versions = [current]
    discarded = False
    for pass_index in sorted(by_pass):
        item, accesses = passes[pass_index], by_pass[pass_index]
        attachment = next((a for a in item.attachments if a.resource_id == resource_id), None)
        if selected and not any(access.role in ("attachment", "clear", "discard") for access in accesses):
            attachment = None  # The pass attaches another subresource.
        reads = [access for access in accesses if access.reads]
        writes = [access for access in accesses if access.writes]
        resets = [access.event_id for access in accesses if access.role in ("clear", "discard")]
        # A clearing load op may be recorded as a clear at the pass begin, or only as the op itself.
        load_clears = attachment is not None and attachment.load == "clear"
        if not writes and not load_clears:
            if reads:
                current.consumers.append(_consumer(pass_index, reads))
            discarded = discarded or bool(resets)
            continue
        first_write = min((access.event_id for access in writes), default=item.begin)
        # An attachment's own test and blend reads are what its load op already states.
        reads = [access for access in reads if access.role != "attachment"]
        earlier = [access for access in reads if access.event_id <= first_write]
        if earlier:
            current.consumers.append(_consumer(pass_index, earlier))
        previous = "may_persist"
        if single_subresource and (
                discarded or attachment is not None and attachment.load in ("clear", "discard")
                or any(event_id <= first_write for event_id in resets)):
            previous = "replaced"
        elif attachment is not None and attachment.load == "load":
            previous = "loaded"
            current.consumers.append(Consumer(pass_index, [item.begin], [f"{attachment.role}_load"], EXACT, "load"))

        discarded = (attachment is not None and attachment.store == "discard"
                     or any(event_id > first_write for event_id in resets) and not any(
                         access.event_id > max(resets) for access in writes))
        current = Version(
            resource_id, current.number + 1, pass_index, sorted({access.event_id for access in writes}) or [item.begin],
            sorted({access.usage for access in writes}) or ["LoadOpClear"], _strongest(writes) if writes else EXACT,
            previous, stored=not discarded)
        versions.append(current)
        later = [access for access in reads if access.event_id > first_write and not access.writes]
        if later:
            current.consumers.append(_consumer(pass_index, later, INFERRED))
    for position, version in enumerate(versions):
        following = versions[position + 1].previous if position + 1 < len(versions) else ""
        if any(consumer.pass_index != version.producer for consumer in version.consumers):
            version.outcome = "consumed"
        elif not version.stored:
            version.outcome = "discarded"
        else:
            version.outcome = {"": "frame_end", "may_persist": "carried"}.get(following, "overwritten_unread")
    return versions


def pass_of_event(passes: Sequence[Pass]) -> Dict[int, int]:
    return {action.event_id: item.index for item in passes for action in item.actions}


def build_versions(frame: Frame, passes: Sequence[Pass], *, resource_ids: Iterable[str] | None = None,
                   select: Callable[[Access], bool] | None = None, single_subresource: bool = False,
                   ) -> Dict[str, List[Version]]:
    """Versions of every resource, or of ``resource_ids``; ``select`` narrows the accesses to one subresource."""
    wanted = None if resource_ids is None else set(resource_ids)
    owner = pass_of_event(passes)
    grouped: Dict[str, Dict[int, List[Access]]] = {}
    for event_id, accesses in frame.accesses_by_event.items():
        pass_index = owner.get(event_id)
        if pass_index is None:
            continue
        for access in accesses:
            if (wanted is None or access.resource_id in wanted) and (select is None or select(access)):
                grouped.setdefault(access.resource_id, {}).setdefault(pass_index, []).append(access)
    for item in passes:  # A clearing load op may be all the record says about an attachment.
        if item.basis == API_PASS and select is None:
            for attachment in item.attachments:
                if attachment.load == "clear" and (wanted is None or attachment.resource_id in wanted):
                    grouped.setdefault(attachment.resource_id, {}).setdefault(item.index, [])
    return {
        resource_id: _resource_versions(
            resource_id, passes, by_pass,
            single_subresource or resource_id not in frame.resources or frame.resources[resource_id].subresources == 1,
            select is not None)
        for resource_id, by_pass in grouped.items()
    }


def build_edges(versions: Dict[str, List[Version]]) -> List[Edge]:
    """Dependencies between passes, ordered by consumer. Content from before the frame has no producer and no edge."""
    edges: List[Edge] = []
    for resource_id, items in versions.items():
        for position, version in enumerate(items):
            if version.producer is None:
                continue
            for consumer in version.consumers:
                if consumer.pass_index != version.producer:
                    edges.append(Edge(version.producer, consumer.pass_index, resource_id, version.number, consumer.kind,
                                      tuple(consumer.usages), weakest(consumer.certainty, version.certainty)))
            following = items[position + 1] if position + 1 < len(items) else None
            if following is not None and following.previous == "may_persist" and not any(
                    consumer.pass_index == following.producer for consumer in version.consumers):
                edges.append(Edge(version.producer, following.producer, resource_id, version.number, "persist", (), INFERRED))
    edges.sort(key=lambda edge: (edge.consumer, edge.producer, edge.resource_id))
    return edges
