"""How passes, resources and versions of a frame appear in operation results."""

from __future__ import annotations

from typing import Any, Dict, List, Mapping, Sequence, Set, Tuple

from gpu_tool.computation.frame import Frame, Resource
from gpu_tool.computation.passes import Pass
from gpu_tool.computation.versions import Version


def resource_payload(resource: Resource | None, resource_id: str) -> Dict[str, Any]:
    if resource is None:
        return {"resource_id": resource_id, "name": resource_id, "type": "unknown"}
    described: Dict[str, Any] = {"resource_id": resource_id, "name": resource.name, "type": resource.kind}
    if resource.kind == "buffer":
        return {**described, "byte_size": resource.signature[0]}
    dimension, width, height, depth, slices, mips, samples, texture_format = resource.signature
    return {**described, "dimension": dimension, "format": texture_format, "width": width, "height": height, "depth": depth,
            "array_size": slices, "mips": mips, "samples": samples}


def resource_table(frame: Frame, resource_ids: Set[str]) -> List[Dict[str, Any]]:
    return [resource_payload(frame.resources.get(resource_id), resource_id) for resource_id in sorted(resource_ids, key=id_order)]


def id_order(resource_id: str) -> Tuple[int, str]:
    digits = resource_id.rsplit("::", 1)[-1]
    return (int(digits) if digits.isdigit() else 0, resource_id)


def page(args: Mapping[str, Any], total: int, default: int) -> Tuple[int, int, Dict[str, Any]]:
    offset, limit = int(args.get("offset", 0)), int(args.get("limit", default))
    end = min(offset + limit, total)
    return offset, end, {"offset": offset, "limit": limit, "total": total, "next_offset": end if end < total else None}


def pass_reference(item: Pass) -> Dict[str, Any]:
    return {"index": item.index, "name": item.name, "name_source": item.name_source, "kind": item.kind, "basis": item.basis,
            "begin_event_id": item.begin, "end_event_id": item.end}


def describe_pass(frame: Frame, item: Pass, written_in_frame: Set[str]) -> Dict[str, Any]:
    """A pass with what it reads and writes; inputs nothing in the frame writes are static and only counted."""
    attachments = {attachment.resource_id for attachment in item.attachments}
    reads: Dict[str, Dict[str, Any]] = {}
    writes: Dict[str, Dict[str, Any]] = {}
    static: Set[str] = set()
    for action in item.actions:
        for access in frame.accesses_by_event.get(action.event_id, ()):
            if access.resource_id in attachments and access.role in ("attachment", "clear", "discard"):
                continue
            if access.reads and access.resource_id not in written_in_frame:
                static.add(access.resource_id)
            for wanted, target in ((access.reads and access.resource_id in written_in_frame, reads), (access.writes, writes)):
                if wanted:
                    use = target.setdefault(access.resource_id, {
                        "resource_id": access.resource_id, "name": frame.name_of(access.resource_id), "usages": [],
                        "certainty": access.certainty})
                    if access.usage not in use["usages"]:
                        use["usages"].append(access.usage)
    return {
        **pass_reference(item), "marker_path": list(item.markers), "counts": item.counts,
        "attachments": [{"resource_id": attachment.resource_id, "name": frame.name_of(attachment.resource_id),
                         "role": attachment.role, "load": attachment.load, "store": attachment.store}
                        for attachment in item.attachments],
        "inputs": list(reads.values()), "outputs": list(writes.values()), "static_input_count": len(static),
    }


def written_resources(frame: Frame) -> Set[str]:
    return {access.resource_id for access in frame.accesses if access.writes}


def version_payload(version: Version, passes: Sequence[Pass]) -> Dict[str, Any]:
    result: Dict[str, Any] = {
        "version": version.number,
        "producer": None if version.producer is None else {
            "pass_index": version.producer, "pass_name": passes[version.producer].name, "event_ids": version.event_ids,
            "usages": version.usages, "certainty": version.certainty},
        "consumers": [{"pass_index": consumer.pass_index, "pass_name": passes[consumer.pass_index].name, "kind": consumer.kind,
                       "event_ids": consumer.event_ids, "usages": consumer.usages, "certainty": consumer.certainty}
                      for consumer in version.consumers],
        "outcome": version.outcome,
    }
    if version.producer is not None:
        result["previous_content"] = version.previous
    return result
