"""RenderDoc's record of a frame as the plain facts the ``computation`` package analyses.

Reading the record does not move the replay. What RenderDoc records per event is
which resource was bound and how, not whether a read-write binding was read,
written or both, nor whether a depth target was written. ``resolve`` answers that
from pipeline state and shader code, at the cost of replaying to each event, so
its callers restore the event and bound the number of events.

Facts describe the capture, so they stay valid as long as the replay is open and
are kept with it. Shader replacements do not change them.
"""
from __future__ import annotations

import re
from bisect import bisect_left
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Mapping, Sequence, Set, Tuple

from gpu_tool import progress
from gpu_tool.backends.renderdoc import pixel_trace, replay_access
from gpu_tool.computation import shader_fingerprint
from gpu_tool.computation.frame import DERIVED, EXACT, INFERRED, Access, Action, Frame, Resource, Subresource
from gpu_tool.computation.passes import Pass, build_passes
from gpu_tool.errors import CoreError
from gpu_tool.native.renderdoc import renderdoc_api
from gpu_tool.native.renderdoc.native_values import native_value
from gpu_tool.native.renderdoc.pipeline_service import depth_stencil_writes
from gpu_tool.native.renderdoc.replay_facts import usage_access

# Draws of one pass whose depth state is read before the rest of the pass is assumed to match them.
DEPTH_SAMPLES_PER_PASS = 32
_USAGE_BATCH = 256
_STAGES = {"VS": "Vertex", "HS": "Hull", "DS": "Domain", "GS": "Geometry", "PS": "Pixel", "CS": "Compute",
           "TS": "Task", "MS": "Mesh"}
_ROLES = {
    "VertexBuffer": "fetch", "IndexBuffer": "fetch", "Indirect": "fetch", "StreamOut": "shader", "InputTarget": "shader",
    "ColorTarget": "attachment", "DepthStencilTarget": "attachment", "Clear": "clear", "Discard": "discard",
    "GenMips": "transfer", "Resolve": "transfer", "ResolveSrc": "transfer", "ResolveDst": "transfer", "Copy": "transfer",
    "CopySrc": "transfer", "CopyDst": "transfer", "CPUWrite": "cpu",
}
_RECORDED_ROLES = frozenset({"fetch", "transfer", "clear", "discard", "cpu"})
# RenderDoc names a pass boundary after its load or store ops, such as "BeginRenderPass(C=Clear, D=Load)". Vulkan also
# records clears and discards as usage; for D3D12 the name is the only record outside the structured API call.
_PASS_OPS = re.compile(r"\(([^()]*)\)\s*$")
_OP_NAMES = {"load": "load", "preserve": "load", "clear": "clear", "don't care": "discard", "discard": "discard",
             "store": "store", "resolve": "store"}

ResolvedAccess = Tuple[bool, bool, str]


@dataclass
class FrameFacts:
    recorded: Frame
    passes: List[Pass]  # from the record alone, so a pass keeps its index however much has been resolved
    resolved: Dict[Tuple[int, str, str], ResolvedAccess] = field(default_factory=dict)
    # By shader id and entry point:
    shader_bindings: Dict[Tuple[str, str], Dict[Tuple[int, int], Tuple[bool, bool]]] = field(default_factory=dict)
    fingerprints: Dict[Tuple[str, str], Dict[str, Any]] = field(default_factory=dict)

    def frame(self) -> Frame:
        """The recorded frame with every access that has been resolved so far."""
        if not self.resolved:
            return self.recorded
        accesses = []
        for access in self.recorded.accesses:
            known = self.resolved.get((access.event_id, access.resource_id, access.usage))
            accesses.append(access if known is None else Access(
                access.event_id, access.resource_id, access.usage, access.role, *known))
        return Frame(self.recorded.actions, tuple(accesses), self.recorded.resources)

    def unresolved(self, resource_ids: Set[str] | None = None) -> List[Access]:
        """Accesses whose direction is open and matters: a depth target its pass clears is written whatever draws do."""
        owned = {(action.event_id, attachment.resource_id) for item in self.passes for attachment in item.attachments
                 if attachment.role == "depth" and attachment.load in ("clear", "discard") for action in item.actions}
        return [access for access in self.recorded.accesses
                if access.certainty == INFERRED and (resource_ids is None or access.resource_id in resource_ids)
                and (access.event_id, access.resource_id, access.usage) not in self.resolved
                and not (access.usage == "DepthStencilTarget" and (access.event_id, access.resource_id) in owned)]


def _action_kind(flags: Any, names: Any) -> str:
    def has(name: str) -> bool:
        return bool(flags & getattr(names, name))

    if has("CommandBufferBoundary"):
        return "boundary"
    if has("BeginPass"):
        return "pass_next" if has("EndPass") else "pass_begin"
    if has("EndPass"):
        return "pass_end"
    for kind, members in (("present", ("Present",)), ("draw", ("Drawcall", "MeshDispatch")),
                          ("dispatch", ("Dispatch", "DispatchRay")), ("acceleration_structure", ("BuildAccStruct",)),
                          ("clear", ("Clear",)), ("resolve", ("Resolve",)), ("mips", ("GenMips",)), ("copy", ("Copy",))):
        if any(has(member) for member in members):
            return kind
    return ""


def pass_ops(name: str) -> Dict[str, str]:
    """Load or store ops by attachment role from the name RenderDoc gives a pass boundary."""
    match = _PASS_OPS.search(name)
    result: Dict[str, str] = {}
    for part in match.group(1).split(", ") if match is not None else ():
        role, _, op = part.rpartition("=")
        if op in ("", "-", "Resume", "Suspend") or role == "S":
            continue
        result["depth" if role.startswith("D") else "color"] = _OP_NAMES.get(op.lower(), "unknown")
    return result


def _actions(rd: Any, controller: Any) -> List[Action]:
    names = rd.ActionFlags
    structured = controller.GetStructuredFile()

    def text(resource_id: Any) -> str:
        return "" if renderdoc_api._is_null_resource_id(resource_id) else str(resource_id)

    result: List[Action] = []
    pending: List[Tuple[Any, Tuple[str, ...]]] = [(action, ()) for action in reversed(controller.GetRootActions())]
    while pending:
        action, markers = pending.pop()
        flags = action.flags
        children = list(action.children)
        if children:
            # Indirect calls and command buffers group their commands the way application markers do.
            named = bool(flags & names.PushMarker) and not flags & (
                names.MultiAction | names.CmdList | names.CommandBufferBoundary)
            inner = (*markers, str(action.customName)) if named and action.customName else markers
            pending.extend((child, inner) for child in reversed(children))
            if flags & (names.PushMarker | names.MultiAction | names.CmdList):
                continue
        kind = _action_kind(flags, names)
        if not kind:
            continue
        name = str(action.customName or action.GetName(structured))
        result.append(Action(
            event_id=int(action.eventId), kind=kind, name=name, markers=markers,
            color_outputs=tuple(text(output) for output in action.outputs if text(output)),
            depth_output=text(action.depthOut), destination=text(action.copyDestination),
            size=((int(action.numIndices), int(action.numInstances)) if kind == "draw"
                  else tuple(int(value) for value in action.dispatchDimension) if kind == "dispatch" else ()),
            starts=((int(action.indexOffset), int(action.baseVertex), int(action.vertexOffset), int(action.instanceOffset))
                    if kind == "draw" else ()),
            pass_ops=pass_ops(name) if kind in ("pass_begin", "pass_end") else {}))
    result.sort(key=lambda item: item.event_id)
    return result


def _resources(rd: Any, controller: Any) -> Dict[str, Tuple[Any, Resource]]:
    descriptions = {item.resourceId: item for item in controller.GetResources()}
    result: Dict[str, Tuple[Any, Resource]] = {}
    for texture in controller.GetTextures():
        described = descriptions.get(texture.resourceId)
        result[str(texture.resourceId)] = (texture.resourceId, Resource(
            str(texture.resourceId), str(described.name) if described is not None else str(texture.resourceId), "texture",
            (native_value(texture.type), int(texture.width), int(texture.height), int(texture.depth),
             int(texture.arraysize), int(texture.mips), int(texture.msSamp), str(texture.format.Name())),
            mips=max(1, int(texture.mips)), slices=max(1, int(texture.arraysize)),
            named=described is not None and not described.autogeneratedName))
    for buffer in controller.GetBuffers():
        described = descriptions.get(buffer.resourceId)
        result[str(buffer.resourceId)] = (buffer.resourceId, Resource(
            str(buffer.resourceId), str(described.name) if described is not None else str(buffer.resourceId), "buffer",
            (int(buffer.length),), named=described is not None and not described.autogeneratedName))
    return result


def _access(event_id: int, resource_id: str, name: str, reads: bool | None, writes: bool | None) -> Access:
    role = _ROLES.get(name, "shader")
    if role in _RECORDED_ROLES:
        certainty = EXACT
    elif name == "DepthStencilTarget" or name.endswith("_RWResource"):
        reads, writes, certainty = True, True, INFERRED
    else:
        certainty = DERIVED
    return Access(event_id, resource_id, name, role, bool(reads), bool(writes), certainty)


def _usage_batch(rd: Any, controller: Any, events: Sequence[int], batch: Sequence[Tuple[str, Any]],
                 known: Dict[int, Dict[str, Any]]) -> List[Access]:
    result: Dict[Tuple[int, str, str], Access] = {}
    for resource_id, native_id in batch:
        for usage in controller.GetUsage(native_id):
            described = known.get(int(usage.usage))
            if described is None:
                described = known[int(usage.usage)] = usage_access(rd, usage.usage)
            name = described["usage_name"]
            if name in (None, "Unused", "Barrier"):
                continue
            # Usage is recorded at API calls; everything after the last action belongs to it.
            index = min(bisect_left(events, int(usage.eventId)), len(events) - 1)
            access = _access(events[index], resource_id, name, described["is_read"], described["is_write"])
            result[(access.event_id, resource_id, name)] = access
    return list(result.values())


async def load(session_id: str) -> FrameFacts:
    """The facts of this session's frame, read once per open replay."""
    controller = await replay_access._get_controller(session_id)
    handle = replay_access._get_replay_handle(session_id)
    if handle.frame_facts is not None:
        return handle.frame_facts
    rd = renderdoc_api._get_rd()
    actions = await renderdoc_api._offload(_actions, rd, controller)
    resources = await renderdoc_api._offload(_resources, rd, controller)
    events = [action.event_id for action in actions]
    accesses = [Access(action.event_id, action.destination, "Present", "present", True, False, EXACT)
                for action in actions if action.kind == "present" and action.destination]
    pending = [(resource_id, native_id) for resource_id, (native_id, _) in resources.items()]
    reporter = progress.current_reporter()
    known: Dict[int, Dict[str, Any]] = {}
    for start in range(0, len(pending) if events else 0, _USAGE_BATCH):
        if reporter is not None:
            reporter.emit("resource_usage", "Reading resource usage", progress_pct=100.0 * start / len(pending),
                          details={"resources": len(pending)})
        accesses += await renderdoc_api._offload(
            _usage_batch, rd, controller, events, pending[start:start + _USAGE_BATCH], known)
    accesses.sort(key=lambda access: access.event_id)
    frame = Frame(tuple(actions), tuple(accesses), {key: resource for key, (_, resource) in resources.items()})
    handle.frame_facts = FrameFacts(frame, build_passes(frame))
    return handle.frame_facts


def _state_events(facts: FrameFacts, resource_ids: Set[str] | None) -> Tuple[List[int], Dict[int, List[Access]]]:
    """Events whose state decides an open question, ordered by event, and the open depth questions by pass index.

    A few events per pass decide the depth questions; the rest follow from those.
    """
    bindings: Set[int] = set()
    depth: Dict[int, List[Access]] = {}
    owner = {action.event_id: item.index for item in facts.passes for action in item.actions}
    for access in facts.unresolved(resource_ids):
        if access.usage == "DepthStencilTarget":
            depth.setdefault(owner[access.event_id], []).append(access)
        else:
            bindings.add(access.event_id)
    for accesses in depth.values():
        step = max(1, (len(accesses) - 1) / (DEPTH_SAMPLES_PER_PASS - 1))
        bindings.update(accesses[min(round(index * step), len(accesses) - 1)].event_id
                        for index in range(min(len(accesses), DEPTH_SAMPLES_PER_PASS)))
    return sorted(bindings), depth


def shader_code(rd: Any, controller: Any, pipe: Any, stage: Any, reflection: Any) -> Tuple[str, bytes, str]:
    """``(encoding, bytes, disassembly)``; the disassembly only where the bytes alone cannot be analysed."""
    raw = bytes(reflection.rawBytes)
    encoding = native_value(reflection.encoding)
    language = shader_fingerprint.language_of(encoding, raw)
    if language not in ("dxbc", "dxil"):
        return encoding, raw, ""
    pipeline = (pipe.GetComputePipelineObject() if stage == rd.ShaderStage.Compute else pipe.GetGraphicsPipelineObject())
    target = next((name for name in controller.GetDisassemblyTargets(True) if language == "dxil" and "DXC" in name), "")
    return encoding, raw, str(controller.DisassembleShader(pipeline, reflection, target))


def _read_state(rd: Any, controller: Any, facts: FrameFacts, accesses: Sequence[Access],
                ) -> Dict[Tuple[int, str, str], ResolvedAccess]:
    """What pipeline state and shader code at one event say about its open accesses."""
    controller.SetFrameEvent(accesses[0].event_id, True)
    pipe = controller.GetPipelineState()
    result: Dict[Tuple[int, str, str], ResolvedAccess] = {}
    for access in accesses:
        key = (access.event_id, access.resource_id, access.usage)
        if access.usage == "DepthStencilTarget":
            writes = depth_stencil_writes(controller)
            if writes is not None:
                result[key] = (True, writes, DERIVED if writes else EXACT)
            continue
        prefix = access.usage.split("_", 1)[0]
        reads = writes = found = False
        for native_name in (_STAGES.values() if prefix == "All" else (_STAGES[prefix],)):
            stage = getattr(rd.ShaderStage, native_name)
            reflection = pipe.GetShaderReflection(stage)
            if reflection is None:
                continue
            shader = (str(reflection.resourceId), str(reflection.entryPoint))
            used = [item for item in pipe.GetReadWriteResources(stage)
                    if str(item.descriptor.resource) == access.resource_id
                    or str(item.descriptor.secondary) == access.resource_id]
            if used and shader not in facts.shader_bindings:
                try:
                    facts.shader_bindings[shader] = shader_fingerprint.binding_access(
                        *shader_code(rd, controller, pipe, stage, reflection))
                except ValueError:  # Code this reader does not understand leaves the question open.
                    facts.shader_bindings[shader] = {}
            for item in used:
                if not 0 <= item.access.index < len(reflection.readWriteResources):
                    continue
                binding = reflection.readWriteResources[item.access.index]
                known = facts.shader_bindings[shader].get(
                    (int(binding.fixedBindSetOrSpace), int(binding.fixedBindNumber)))
                if known is not None:
                    found, reads, writes = True, reads or known[0], writes or known[1]
        if found:
            result[key] = (reads, writes, DERIVED)
    return result


async def resolve(session_id: str, facts: FrameFacts, *, max_state_events: int,
                  resource_ids: Iterable[str] | None = None) -> int:
    """Settle access directions the record leaves open and return how many remain open. Moves the replay."""
    wanted = None if resource_ids is None else set(resource_ids)
    controller = await replay_access._get_controller(session_id)
    rd = renderdoc_api._get_rd()
    events, depth = _state_events(facts, wanted)
    reporter = progress.current_reporter()
    open_accesses: Dict[int, List[Access]] = {}
    for access in facts.unresolved():
        open_accesses.setdefault(access.event_id, []).append(access)
    for index, event_id in enumerate(events[:max_state_events]):
        if reporter is not None and index % 16 == 0:
            reporter.emit("access_state", "Reading pipeline state", details={"events": min(len(events), max_state_events)},
                          progress_pct=100.0 * index / min(len(events), max_state_events))
        facts.resolved.update(await renderdoc_api._offload(
            _read_state, rd, controller, facts, open_accesses[event_id]))
    if len(events) <= max_state_events:
        _extend_sampled_depth(facts, depth)
    return len(facts.unresolved(wanted))


def _extend_sampled_depth(facts: FrameFacts, questions: Mapping[int, Sequence[Access]]) -> None:
    """A pass whose every sampled draw leaves depth alone is taken to only read it. Its samples must all have been read."""
    for index, accesses in questions.items():
        events = {action.event_id for action in facts.passes[index].actions}
        written = [writes for (event_id, _, usage), (_, writes, _) in facts.resolved.items()
                   if event_id in events and usage == "DepthStencilTarget"]
        if written and not any(written):
            for access in accesses:
                facts.resolved.setdefault((access.event_id, access.resource_id, access.usage), (True, False, INFERRED))


def _descriptor_range(descriptor: Any) -> Subresource:
    return Subresource(int(descriptor.firstMip), max(1, int(descriptor.numMips)),
                       int(descriptor.firstSlice), max(1, int(descriptor.numSlices)))


def _bound_ranges(rd: Any, controller: Any, resource_id: str, event_id: int) -> Dict[str, List[Subresource]]:
    """Mips and slices of ``resource_id`` in the views bound at an event: by stage and access, "color" and "depth"."""
    controller.SetFrameEvent(event_id, True)
    pipe = controller.GetPipelineState()
    result: Dict[str, List[Subresource]] = {}

    def add(use: str, descriptors: Iterable[Any]) -> None:
        found = [_descriptor_range(item) for item in descriptors if str(item.resource) == resource_id]
        if found:
            result[use] = found

    add("color", pipe.GetOutputTargets())
    add("depth", [pipe.GetDepthTarget()])
    for prefix, native_name in _STAGES.items():
        stage = getattr(rd.ShaderStage, native_name)
        if pipe.GetShaderReflection(stage) is not None:
            add(f"{prefix}_Resource", [item.descriptor for item in pipe.GetReadOnlyResources(stage)])
            add(f"{prefix}_RWResource", [item.descriptor for item in pipe.GetReadWriteResources(stage)])
    return result


def _transfer_ranges(controller: Any, resource_id: str, events: Set[int]) -> Dict[Tuple[int, bool], List[Subresource]]:
    """``(event, is destination) -> subresource`` of transfers whose action names one other than the first.

    RenderDoc leaves the first subresource there for a copy of the whole resource too, so that one says nothing.
    """
    result: Dict[Tuple[int, bool], List[Subresource]] = {}
    pending = list(controller.GetRootActions())
    while pending:
        action = pending.pop()
        pending.extend(action.children)
        if int(action.eventId) in events:
            for resource, item, destination in ((action.copySource, action.copySourceSubresource, False),
                                                (action.copyDestination, action.copyDestinationSubresource, True)):
                if str(resource) == resource_id and (int(item.mip) or int(item.slice)):
                    result[(int(action.eventId), destination)] = [Subresource(int(item.mip), 1, int(item.slice), 1)]
    return result


async def subresource_ranges(session_id: str, facts: FrameFacts, resource_id: str, *, max_state_events: int,
                             ) -> Tuple[Dict[Tuple[int, str], List[Subresource]], int]:
    """``(event, usage) -> ranges`` for a texture's accesses, and how many were taken to cover all of it. Moves the replay."""
    controller = await replay_access._get_controller(session_id)
    rd = renderdoc_api._get_rd()
    accesses = [access for access in facts.recorded.accesses if access.resource_id == resource_id]
    bound = sorted({access.event_id for access in accesses if access.role in ("attachment", "shader")})
    views: Dict[int, Dict[str, List[Subresource]]] = {}
    for event_id in bound[:max_state_events]:
        views[event_id] = await renderdoc_api._offload(_bound_ranges, rd, controller, resource_id, event_id)
    transfers = await renderdoc_api._offload(
        _transfer_ranges, controller, resource_id, {access.event_id for access in accesses if access.role in ("transfer", "clear")})
    owner = {action.event_id: item for item in facts.passes for action in item.actions}
    resource = facts.recorded.resources[resource_id]
    everything = [Subresource(0, resource.mips, 0, resource.slices)]
    result: Dict[Tuple[int, str], List[Subresource]] = {}
    unknown = 0
    for access in accesses:
        found: List[Subresource] | None
        if access.role == "attachment":
            found = views.get(access.event_id, {}).get("color" if access.usage == "ColorTarget" else "depth")
        elif access.role == "shader":
            found = views.get(access.event_id, {}).get(access.usage)
        elif access.role == "transfer" and access.usage in ("CopySrc", "ResolveSrc", "CopyDst", "ResolveDst"):
            found = transfers.get((access.event_id, access.usage.endswith("Dst")))
        elif access.role in ("clear", "discard"):
            # A load or store op covers what the draws of its pass have attached.
            drawn = (action.event_id for action in owner[access.event_id].actions) if access.event_id in owner else ()
            found = transfers.get((access.event_id, True)) or next(
                (use for event_id in drawn for name in ("color", "depth") if (use := views.get(event_id, {}).get(name))), None)
        else:
            found = None
        if found is None:
            unknown += resource.subresources > 1
            if access.role == "discard":
                continue  # Taking it to cover everything would claim content is gone that may not be.
            found = everything
        result[(access.event_id, access.usage)] = found
    return result, unknown


async def pixel_writers(session_id: str, resource_id: str, pixel: Dict[str, Any], event_id: int | None) -> List[int]:
    """Events up to ``event_id`` whose write to one pixel passed every test. Moves the replay."""
    controller = await replay_access._get_controller(session_id)
    rd = renderdoc_api._get_rd()
    facts = await load(session_id)
    native_id, texture = await replay_access._get_texture_descriptor(session_id, resource_id)
    x, y, mip = int(pixel["x"]), int(pixel["y"]), int(pixel.get("mip", 0))
    if texture is None or not (0 <= mip < int(texture.mips) and 0 <= x < max(1, int(texture.width) >> mip)
                               and 0 <= y < max(1, int(texture.height) >> mip)):
        raise CoreError(code="validation_error", category="validation", message="pixel is outside the resource",
                        details={"resource_id": resource_id, "pixel": dict(pixel)})
    await renderdoc_api._offload(controller.SetFrameEvent, event_id or facts.recorded.actions[-1].event_id, True)
    subresource = rd.Subresource(mip, int(pixel.get("slice", 0)), int(pixel.get("sample", 0)))
    history = await pixel_trace._checked_pixel_history_raw(controller, native_id, x, y, subresource)
    return sorted({int(item.eventId) for item in history if item.Passed()})


def _bound_shaders(rd: Any, controller: Any, stages: Sequence[str],
                   cache: Dict[Tuple[str, str], Dict[str, Any]]) -> Dict[str, Dict[str, Any]]:
    pipe = controller.GetPipelineState()
    result: Dict[str, Dict[str, Any]] = {}
    for name in stages:
        stage = renderdoc_api._rd_stage(name)
        reflection = pipe.GetShaderReflection(stage)
        if reflection is None:
            continue
        key = (str(reflection.resourceId), str(reflection.entryPoint))
        if key not in cache:
            cache[key] = {"shader_id": key[0], "entry_point": key[1], "encoding": native_value(reflection.encoding),
                          **shader_fingerprint.fingerprint(*shader_code(rd, controller, pipe, stage, reflection))}
        result[name] = cache[key]
    return result


async def bound_shaders(session_id: str, event_id: int) -> Dict[str, Dict[str, Any]]:
    """``stage -> fingerprint`` of the shaders the action at ``event_id`` runs. The replay must be there already.

    An API keeps pipelines bound: a dispatch still has the last vertex shader, a draw the last compute shader, a copy both.
    """
    facts = await load(session_id)
    controller = await replay_access._get_controller(session_id)
    action = facts.recorded.actions_by_event.get(event_id)
    kind = action.kind if action is not None else ""
    stages = [name for name in renderdoc_api._stage_candidates()
              if kind == ("dispatch" if name == "cs" else "draw")]
    return await renderdoc_api._offload(_bound_shaders, renderdoc_api._get_rd(), controller, stages, facts.fingerprints)
