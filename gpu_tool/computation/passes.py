"""Grouping a frame's actions into passes.

Where the API marks a pass, that is the pass. Elsewhere a pass is, in order of
precedence, a run of draws to one set of outputs, or a run of dispatches or
transfers. Such a run ends where a later member reads what an earlier one
wrote, so a pass never depends on itself, and where the application's marker
region changes. Markers never split or join a pass the API or its outputs
define; they only name it.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Dict, List, Sequence, Set, Tuple

from gpu_tool.computation.frame import Action, Frame

API_PASS, OUTPUT_TARGETS = "api_render_pass", "output_targets"
DISPATCH_RUN, TRANSFER_RUN, PRESENT = "dispatch_run", "transfer_run", "present"
_TRANSFERS = frozenset({"copy", "resolve", "clear", "mips"})
_COUNTED = ("draw", "dispatch", "acceleration_structure", "copy", "resolve", "clear", "mips", "present")


@dataclass(slots=True)
class Attachment:
    resource_id: str
    role: str  # color or depth
    load: str  # clear, discard, load, unknown, or none where the API has no load op
    store: str  # store, discard, unknown, or none where the API has no store op


@dataclass(slots=True)
class Pass:
    index: int
    basis: str
    actions: List[Action]
    attachments: List[Attachment] = field(default_factory=list)
    name: str = ""
    name_source: str = ""  # marker or generated
    markers: Tuple[str, ...] = ()

    @property
    def begin(self) -> int:
        return self.actions[0].event_id

    @property
    def end(self) -> int:
        return self.actions[-1].event_id

    @property
    def kind(self) -> str:
        return {DISPATCH_RUN: "compute", TRANSFER_RUN: "transfer", PRESENT: "present"}.get(self.basis, "graphics")

    @property
    def counts(self) -> Dict[str, int]:
        counts = {kind: sum(action.kind == kind for action in self.actions) for kind in _COUNTED}
        return {kind: count for kind, count in counts.items() if count}


def _outputs(action: Action) -> Tuple[Tuple[str, ...], str]:
    return action.color_outputs, action.depth_output


class _Segmenter:
    def __init__(self, frame: Frame) -> None:
        self._frame = frame
        self.runs: List[Tuple[str, List[Action]]] = []
        self._basis = ""
        self._run: List[Action] = []
        self._written: Set[str] = set()

    def close(self) -> None:
        # A pass without a draw still counts when its load op clears something or it resolves an attachment.
        if any(action.kind in _COUNTED for action in self._run) or self._basis == API_PASS and (
                self._written or "clear" in self._run[0].pass_ops.values()):
            self.runs.append((self._basis, self._run))
        self._basis, self._run, self._written = "", [], set()

    def _open(self, basis: str, actions: Sequence[Action] = ()) -> None:
        self.close()
        self._basis, self._run = basis, []
        for action in actions:
            self._append(action)

    def _append(self, action: Action) -> None:
        self._run.append(action)
        self._written.update(access.resource_id for access in self._frame.accesses_by_event.get(action.event_id, ())
                             if access.writes and access.resource_id != action.depth_output)

    def _reads_own_output(self, action: Action) -> bool:
        return any(access.reads and not access.writes and access.resource_id in self._written
                   for access in self._frame.accesses_by_event.get(action.event_id, ()))

    def add(self, action: Action) -> None:
        kind = action.kind
        if kind in ("pass_begin", "pass_next"):
            self._open(API_PASS, [action])
        elif kind == "pass_end":
            if self._basis == API_PASS:
                self._append(action)
            self.close()
        elif self._basis == API_PASS:
            self._append(action)
        elif kind == "draw":
            self._add_draw(action)
        elif kind in ("dispatch", "acceleration_structure"):
            self._extend(DISPATCH_RUN, action)
        elif kind in _TRANSFERS:
            self._extend(TRANSFER_RUN, action)
        elif kind == "present":
            self.close()
            if action.destination:
                self._open(PRESENT, [action])
                self.close()
        elif kind == "boundary" and self._basis != OUTPUT_TARGETS:
            self.close()  # Draws to the same outputs may be recorded across several command buffers.

    def _extend(self, basis: str, action: Action) -> None:
        if (self._basis != basis or self._run[-1].markers != action.markers or self._reads_own_output(action)):
            self._open(basis, [action])
        else:
            self._append(action)

    def _add_draw(self, action: Action) -> None:
        if self._basis == OUTPUT_TARGETS and _outputs(self._run[-1]) == _outputs(action) and not self._reads_own_output(action):
            self._append(action)
            return
        # Clears of the new outputs right before the first draw start its pass.
        targets = {*action.color_outputs, action.depth_output}
        clears: List[Action] = []
        if self._basis == TRANSFER_RUN:
            while self._run and self._run[-1].kind == "clear" and self._run[-1].destination in targets:
                clears.insert(0, self._run.pop())
        self._open(OUTPUT_TARGETS, [*clears, action])


def _attachments(frame: Frame, basis: str, actions: Sequence[Action]) -> List[Attachment]:
    if basis not in (API_PASS, OUTPUT_TARGETS):
        return []
    roles: Dict[str, str] = {}
    for action in actions:
        for resource_id in action.color_outputs:
            roles.setdefault(resource_id, "color")
        if action.depth_output:
            roles[action.depth_output] = "depth"
    first, last = actions[0], actions[-1]
    first_draw = next((index for index, action in enumerate(actions) if action.kind == "draw"), 0)
    before_drawing = {(access.resource_id, access.role) for action in actions[:first_draw or 1]
                      for access in frame.accesses_by_event.get(action.event_id, ())}
    at_the_end = {(access.resource_id, access.role) for access in frame.accesses_by_event.get(last.event_id, ())}
    result = []
    for resource_id, role in roles.items():
        load, store = "none", "none"
        if basis == API_PASS:
            load = first.pass_ops.get(role, "load") if first.kind == "pass_begin" else "load"
            store = last.pass_ops.get(role, "store") if last.kind == "pass_end" else "store"
            if last.kind == "pass_end" and (resource_id, "discard") in at_the_end:
                store = "discard"
        load = next((reset for reset in ("clear", "discard") if (resource_id, reset) in before_drawing), load)
        result.append(Attachment(resource_id, role, load, store))
    return result


def _common_markers(actions: Sequence[Action]) -> Tuple[str, ...]:
    paths = [action.markers for action in actions if action.kind in _COUNTED] or [action.markers for action in actions]
    common = paths[0]
    for path in paths[1:]:
        length = next((i for i, (a, b) in enumerate(zip(common, path)) if a != b), min(len(common), len(path)))
        common = common[:length]
    return common


def build_passes(frame: Frame) -> List[Pass]:
    segmenter = _Segmenter(frame)
    for action in frame.actions:
        segmenter.add(action)
    segmenter.close()
    passes = []
    for index, (basis, actions) in enumerate(segmenter.runs):
        item = Pass(index, basis, actions, _attachments(frame, basis, actions), markers=_common_markers(actions))
        item.name, item.name_source = ((item.markers[-1], "marker") if item.markers
                                       else (f"{item.kind} {index}", "generated"))
        passes.append(item)
    return passes
