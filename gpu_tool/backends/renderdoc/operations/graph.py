"""graph.* operations: dependencies computed from one frame, and the comparison of two."""

from __future__ import annotations

import base64
from typing import Any, Dict, Mapping, Sequence, Set, Tuple

from gpu_tool import coerce, progress
from gpu_tool.backends.renderdoc import frame_facts, frame_payloads, live_state, pixel_trace, replay_access
from gpu_tool.backends.renderdoc.frame_facts import FrameFacts
from gpu_tool.computation import capture_diff, provenance
from gpu_tool.computation.frame import Access, Frame
from gpu_tool.computation.versions import build_edges, build_versions
from gpu_tool.core import envelope
from gpu_tool.errors import CoreError
from gpu_tool.native.renderdoc import renderdoc_api

_COMPUTE_SECTIONS = ["bindings", "push_constants"]
_GRAPHICS_SECTIONS = [*_COMPUTE_SECTIONS, "vertex_input", "blend", "depth_stencil", "rasterizer", "topology", "viewports_scissors"]


async def _resolved(session_id: str, args: Mapping[str, Any], resource_ids: Set[str] | None = None,
                    ) -> Tuple[FrameFacts, Frame, int]:
    """Facts with open access directions settled within the caller's budget, and how many stay open."""
    facts = await frame_facts.load(session_id)
    budget = int(args.get("max_state_events", 256))
    remaining = len(facts.unresolved(resource_ids))
    if budget and remaining:
        async with replay_access.restored(session_id):
            remaining = await frame_facts.resolve(session_id, facts, max_state_events=budget, resource_ids=resource_ids)
    return facts, facts.frame(), remaining


async def _frame_resource(session_id: str, facts: FrameFacts, requested: Any) -> str:
    resource_id = str(await replay_access._resolve_resource_id(session_id, requested))
    if resource_id not in facts.recorded.resources:
        raise CoreError(code="resource_not_trackable", category="validation",
                        message=f"{resource_id} is neither a texture nor a buffer", details={"resource_id": resource_id})
    return resource_id


async def _render_graph(session_id: str, args: Mapping[str, Any]) -> envelope.Outcome:
    facts, frame, remaining = await _resolved(session_id, args)
    passes = facts.passes
    versions = build_versions(frame, passes)
    edges = build_edges(versions)
    offset, end, paging = envelope.page(args, len(passes), 100)
    shown = [edge for edge in edges if offset <= edge.consumer < end]
    before_frame = [
        {"to": consumer.pass_index, "resource_id": resource_id, "usages": consumer.usages, "certainty": consumer.certainty}
        for resource_id, items in versions.items() if len(items) > 1
        for consumer in items[0].consumers if offset <= consumer.pass_index < end]
    unread = [{"pass_index": version.producer, "resource_id": resource_id, "version": version.number, "outcome": version.outcome}
              for resource_id, items in versions.items() for version in items
              if version.producer is not None and offset <= version.producer < end
              and version.outcome in ("overwritten_unread", "discarded", "frame_end")]
    referenced = {edge.resource_id for edge in shown} | {item["resource_id"] for item in (*before_frame, *unread)}
    return envelope.success(
        session_id=session_id, granularity="resource", passes=[frame_payloads.pass_reference(item) for item in passes[offset:end]],
        edges=[{"from": edge.producer, "to": edge.consumer, "resource_id": edge.resource_id, "version": edge.version,
                "kind": edge.kind, "usages": list(edge.usages), "certainty": edge.certainty} for edge in shown],
        inputs_from_before_frame=before_frame, unread_outputs=sorted(unread, key=lambda item: item["pass_index"]),
        resources=frame_payloads.resource_table(frame, referenced), totals={"passes": len(passes), "edges": len(edges)}, pagination=paging,
        unresolved_accesses=remaining)


async def _resource_versions(session_id: str, args: Mapping[str, Any]) -> envelope.Outcome:
    if args.get("resource_id") is None:
        if args.get("granularity", "resource") != "resource":
            return envelope.failure("granularity=subresource needs a resource_id", code="validation_error", category="validation")
        facts, frame, remaining = await _resolved(session_id, args)
        versions = build_versions(frame, facts.passes)
        written = sorted((resource_id for resource_id, items in versions.items() if len(items) > 1), key=frame_payloads.id_order)
        offset, end, paging = envelope.page(args, len(written), 100)
        lifetimes = []
        for resource_id in written[offset:end]:
            items = versions[resource_id]
            used = [index for version in items for index in (version.producer, *(c.pass_index for c in version.consumers))
                    if index is not None]
            lifetimes.append({
                **frame_payloads.resource_payload(frame.resources.get(resource_id), resource_id), "version_count": len(items) - 1,
                "first_pass": min(used), "last_pass": max(used), "read_before_first_write": bool(items[0].consumers),
                "producers": [version.producer for version in items[1:]], "last_outcome": items[-1].outcome})
        return envelope.success(session_id=session_id, granularity="resource", lifetimes=lifetimes, pagination=paging,
                                unresolved_accesses=remaining)

    facts = await frame_facts.load(session_id)
    resource_id = await _frame_resource(session_id, facts, args["resource_id"])
    facts, frame, remaining = await _resolved(session_id, args, {resource_id})
    resource = frame.resources[resource_id]
    common = {"session_id": session_id, "resource": frame_payloads.resource_payload(resource, resource_id), "unresolved_accesses": remaining}
    if args.get("granularity", "resource") == "resource":
        versions = build_versions(frame, facts.passes, resource_ids=[resource_id]).get(resource_id, [])
        return envelope.success(**common, granularity="resource",
                                versions=[frame_payloads.version_payload(version, facts.passes) for version in versions])
    async with replay_access.restored(session_id):
        ranges, unknown = await frame_facts.subresource_ranges(
            session_id, facts, resource_id, max_state_events=int(args.get("max_state_events", 256)))
    offset, end, paging = envelope.page(args, resource.subresources, 64)
    cells = []
    for index in range(offset, end):
        mip, slice_ = index % resource.mips, index // resource.mips
        versions = build_versions(
            frame, facts.passes, resource_ids=[resource_id], single_subresource=True,
            select=lambda access, mip=mip, slice_=slice_: any(
                item.covers(mip, slice_) for item in ranges.get((access.event_id, access.usage), ())))
        cells.append({"mip": mip, "slice": slice_, "versions": [
            frame_payloads.version_payload(version, facts.passes) for version in versions.get(resource_id, [])]})
    return envelope.success(**common, granularity="subresource", subresources=cells, pagination=paging,
                            accesses_covering_all_subresources_by_default=unknown)


async def _trace_provenance(session_id: str, args: Mapping[str, Any]) -> envelope.Outcome:
    facts = await frame_facts.load(session_id)
    resource_id = await _frame_resource(session_id, facts, args["resource_id"])
    event_id = None
    if args.get("event_id") is not None:
        action = facts.recorded.action_at(int(args["event_id"]))
        if action is None or int(args["event_id"]) < 1:
            return envelope.failure(f"Event is outside the frame: {args['event_id']}", code="event_not_found", category="not_found",
                                    details={"event_id": args["event_id"], "last_event_id": facts.recorded.actions[-1].event_id})
        event_id = action.event_id
    facts, frame, remaining = await _resolved(session_id, args)
    versions = build_versions(frame, facts.passes)
    if resource_id not in versions:
        return envelope.failure("No recorded command of this frame uses the resource", code="resource_unused",
                                category="validation", details={"resource_id": resource_id})
    pixel_writers = None
    if args.get("pixel") is not None:
        try:
            async with replay_access.restored(session_id):
                pixel_writers = await frame_facts.pixel_writers(session_id, resource_id, coerce._as_dict(args["pixel"]), event_id)
        except pixel_trace.PixelHistoryInputAttachmentConflict as conflict:
            return await pixel_trace._pixel_history_conflict_error(session_id, replay_access._active_event(session_id), conflict)
    result = provenance.trace(
        frame, facts.passes, versions, resource_id, event_id=event_id, writer_events=pixel_writers,
        max_depth=int(args.get("max_depth", 8)), max_nodes=int(args.get("max_nodes", 200)))
    names = {key: f"{key[0]}@{key[1]}" for key in result.nodes}
    nodes = [{
        "node": names[key], "resource_id": key[0], "version": key[1], "depth": node.depth,
        "producer": None if node.version.producer is None else {
            "pass_index": node.version.producer, "pass_name": facts.passes[node.version.producer].name,
            "event_ids": node.writers, "certainty": node.version.certainty},
        "frontier": node.frontier or None,
    } for key, node in result.nodes.items()]
    return envelope.success(
        session_id=session_id, root=nodes[0]["node"], nodes=nodes,
        edges=[{"from": names[link.source], "to": names[link.target], "pass_index": link.pass_index, "event_ids": link.event_ids,
                "usages": link.usages, "certainty": link.certainty} for link in result.links],
        frontier=[{"node": node["node"], "reason": node["frontier"]} for node in nodes if node["frontier"]],
        resources=frame_payloads.resource_table(frame, {key[0] for key in result.nodes}), pixel_writer_events=pixel_writers,
        unresolved_accesses=remaining)


async def _pair_states(left_id: str, right_id: str, pairs: Sequence[capture_diff.Pair],
                       ) -> Dict[Tuple[int, int], Tuple[Dict[str, Any], Dict[str, Any]]]:
    reporter = progress.current_reporter()
    states = {}
    for index, pair in enumerate(pairs):
        if reporter is not None and index % 8 == 0:
            reporter.emit("compare_state", "Reading pipeline state of aligned actions", progress_pct=100.0 * index / len(pairs),
                          details={"pairs": len(pairs)})
        states[(pair.left, pair.right)] = (await _comparable_state(left_id, pair.left), await _comparable_state(right_id, pair.right))
    return states


async def _comparable_state(session_id: str, event_id: int) -> Dict[str, Any]:
    """The state a draw or dispatch uses, without identities that differ between any two captures."""
    frame = (await frame_facts.load(session_id)).recorded
    compute = frame.actions_by_event[event_id].kind == "dispatch"
    snapshot = await live_state._pipeline_service.snapshot_pipeline(
        session_id, event_id, live_state._session_manager, sections=_COMPUTE_SECTIONS if compute else _GRAPHICS_SECTIONS)
    shaders = await frame_facts.bound_shaders(session_id, event_id)
    state: Dict[str, Any] = {"shaders": shaders, "bindings": {}, "push_constants": _push_constants(snapshot.push_constants, compute)}
    for binding in snapshot.bindings:
        if binding.stage not in shaders:
            continue
        slot = f"{binding.stage}.{binding.type}.{binding.set_or_space}.{binding.binding}[{binding.array_index}]"
        view = {name: binding.descriptor.get(name) for name in (
            "type", "firstMip", "numMips", "firstSlice", "numSlices", "byteOffset", "byteSize", "swizzle")}
        sampler = {name: value for name, value in binding.sampler.items() if name not in ("object", "creationTimeConstants")}
        # Push constants and other inline data have no resource of their own.
        resource_id = binding.resource_id if binding.resource_id in frame.resources else ""
        state["bindings"][slot] = {"resource": resource_id, "format": binding.format, "view": view, "sampler": sampler}
    if not compute:
        state.update(
            blend={"targets": [item.model_dump(mode="json") for item in snapshot.blend_states], **snapshot.blend_options},
            depth_stencil=snapshot.depth_stencil.model_dump(mode="json", exclude={"details"}),
            rasterizer=snapshot.rasterizer.get("data"), topology=snapshot.topology,
            viewports=snapshot.viewports, scissors=snapshot.scissors,
            **await _vertex_fetch(session_id, frame.accesses_by_event.get(event_id, ()), snapshot.vertex_inputs))
    return state


async def _vertex_fetch(session_id: str, accesses: Sequence[Access], attributes: Sequence[Mapping[str, Any]]) -> Dict[str, Any]:
    """How a draw reads its vertices. The buffers themselves are recorded accesses and compared as those."""
    used = [attribute for attribute in attributes if attribute["used"]]
    fetched = {access.usage for access in accesses}
    pipe = await renderdoc_api._offload((await replay_access._get_controller(session_id)).GetPipelineState)
    state: Dict[str, Any] = {"vertex_attributes": used}
    if "VertexBuffer" in fetched:
        buffers, slots = await renderdoc_api._offload(pipe.GetVBuffers), {attribute["vertexBuffer"] for attribute in used}
        state["vertex_buffers"] = {str(slot): {"offset": int(item.byteOffset), "stride": int(item.byteStride)}
                                   for slot, item in enumerate(buffers) if slot in slots}
    if "IndexBuffer" in fetched:
        index_buffer = await renderdoc_api._offload(pipe.GetIBuffer)
        state["index_buffer"] = {"offset": int(index_buffer.byteOffset), "stride": int(index_buffer.byteStride)}
    return state


def _push_constants(section: Mapping[str, Any], compute: bool) -> Dict[str, str]:
    if section.get("status") != "available":
        return {}
    data = base64.b64decode(section["data"]["data"])
    return {item["stage"]: data[item["byte_offset"]:item["byte_offset"] + item["byte_size"]].hex()
            for item in section["stage_ranges"] if (item["stage"] == "computeShader") == compute}


async def _diff_captures(args: Mapping[str, Any]) -> envelope.Outcome:
    left_id, right_id = str(args["session_id"]), str(args["other_session_id"])
    if left_id == right_id:
        return envelope.failure("Comparing captures needs two different sessions", code="validation_error", category="validation")
    left_facts, right_facts = await frame_facts.load(left_id), await frame_facts.load(right_id)
    left, right = left_facts.recorded, right_facts.recorded
    diff = capture_diff.align_captures(left, left_facts.passes, right, right_facts.passes)
    # Every pair replays both captures once.
    order = capture_diff.state_order(diff, left)
    compared = order[:int(args.get("max_state_events", 256)) // 2]
    async with replay_access.restored(left_id), replay_access.restored(right_id):
        states = await _pair_states(left_id, right_id, compared)
    capture_diff.find_differences(diff, left, right, states)

    aligned_left, aligned_right = {pair.left for pair in diff.passes}, {pair.right for pair in diff.passes}
    used_left, used_right = ({access.resource_id for access in frame.accesses} for frame in (left, right))
    matched_right = {right_resource for right_resource, _ in diff.resources.values()}
    changed = [{"name": left.name_of(left_resource), "left": frame_payloads.resource_payload(left.resources.get(left_resource), left_resource),
                "right": frame_payloads.resource_payload(right.resources.get(right_resource), right_resource)}
               for left_resource, (right_resource, basis) in diff.resources.items() if basis == "name_only"]
    differing = {item.passes for item in diff.differences}
    passes = {
        "aligned": [{"left": pair.left, "right": pair.right, "name": left_facts.passes[pair.left].name, "basis": pair.basis,
                     "differs": (pair.left, pair.right) in differing} for pair in diff.passes],
        "only_left": [frame_payloads.pass_reference(item) for item in left_facts.passes if item.index not in aligned_left],
        "only_right": [frame_payloads.pass_reference(item) for item in right_facts.passes if item.index not in aligned_right],
    }
    only_left, only_right = frame_payloads.resource_table(left, used_left - diff.resources.keys()), frame_payloads.resource_table(right, used_right - matched_right)
    offset, end, paging = envelope.page(args, len(diff.differences), 100)
    identical = not (diff.differences or passes["only_left"] or passes["only_right"] or changed or only_left or only_right
                     or any(diff.unmatched_actions))
    basis_counts: Dict[str, int] = {}
    for _, basis in diff.resources.values():
        basis_counts[basis] = basis_counts.get(basis, 0) + 1
    return envelope.success(
        session_id=left_id, other_session_id=right_id,
        identical=identical and len(compared) == len(order), passes=passes,
        unmatched_actions={side: [{"pass_index": index, "event_id": event_id} for index, event_id in items]
                           for side, items in zip(("left", "right"), diff.unmatched_actions)},
        resources={"aligned_by": basis_counts, "changed": changed, "only_left": only_left, "only_right": only_right},
        differences=[{
            "kind": item.kind, "subject": item.subject, "left": item.left, "right": item.right,
            "pass": {"left": item.passes[0], "right": item.passes[1], "name": left_facts.passes[item.passes[0]].name},
            "events": [{"left": first, "right": second} for first, second in item.events[:16]], "event_count": len(item.events),
        } for item in diff.differences[offset:end]],
        pagination=paging, coverage={"aligned_actions": len(diff.actions), "with_state": len(order), "states_compared": len(compared)})


@replay_access._guard_rejection
async def dispatch(action: str, args: Dict[str, Any]) -> envelope.Outcome:
    session_id = str(args["session_id"])
    if action == "get_render_graph":
        return await _render_graph(session_id, args)
    if action == "get_resource_versions":
        return await _resource_versions(session_id, args)
    if action == "trace_provenance":
        return await _trace_provenance(session_id, args)
    if action == "diff_captures":
        return await _diff_captures(args)
    return envelope.failure(f"Unsupported graph action: {action}", code="runtime_error")
