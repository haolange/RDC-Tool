"""Comparing two recorded frames.

Passes, actions and resources are first aligned, strongest evidence first, and
every alignment names the evidence it rests on. Differences are then stated
between aligned items only; what has no counterpart is listed as such. The same
difference at many events is one difference with many events.
"""
from __future__ import annotations

from bisect import bisect_left
from collections import defaultdict
from dataclasses import dataclass, field
from difflib import SequenceMatcher
from typing import Any, Callable, Dict, Hashable, List, Mapping, Sequence, Set, Tuple, TypeVar

from gpu_tool.computation.frame import Action, Frame, Resource
from gpu_tool.computation.passes import Pass

Item = TypeVar("Item")
Key = Callable[[Item], Hashable]  # None means the item has no such key and matches nothing by it

_WORK = frozenset({"draw", "dispatch", "acceleration_structure", "copy", "resolve", "clear", "mips", "present"})


@dataclass(frozen=True, slots=True)
class Pair:
    left: int
    right: int
    basis: str


def align(left: Sequence[Item], right: Sequence[Item], keys: Sequence[Tuple[str, Key]]) -> List[Pair]:
    """Order-preserving alignment: by the first key, then by the next one inside each gap that leaves."""
    pairs: List[Pair] = []

    def visit(left_start: int, left_end: int, right_start: int, right_end: int, level: int) -> None:
        if level == len(keys) or left_start == left_end or right_start == right_end:
            return
        basis, key = keys[level]

        def values(items: Sequence[Item], start: int, end: int) -> List[Hashable]:
            return [value if (value := key(items[index])) is not None else object() for index in range(start, end)]

        matcher = SequenceMatcher(None, values(left, left_start, left_end), values(right, right_start, right_end), autojunk=False)
        gap_left, gap_right = left_start, right_start
        for block in matcher.get_matching_blocks():
            visit(gap_left, left_start + block.a, gap_right, right_start + block.b, level + 1)
            pairs.extend(Pair(left_start + block.a + offset, right_start + block.b + offset, basis)
                         for offset in range(block.size))
            gap_left, gap_right = left_start + block.a + block.size, right_start + block.b + block.size

    visit(0, len(left), 0, len(right), 0)
    return sorted(pairs, key=lambda pair: pair.left)


def _attachment_shape(frame: Frame) -> Key:
    def shape(item: Pass) -> Hashable:
        return item.kind, tuple(
            (attachment.role, frame.resources[attachment.resource_id].signature
             if attachment.resource_id in frame.resources else ()) for attachment in item.attachments)
    return shape


def align_passes(left: Frame, left_passes: Sequence[Pass], right: Frame, right_passes: Sequence[Pass]) -> List[Pair]:
    shapes = {id(item): _attachment_shape(frame)(item)
              for frame, passes in ((left, left_passes), (right, right_passes)) for item in passes}
    return align(left_passes, right_passes, (
        ("marker", lambda item: (item.kind, item.markers) if item.markers else None),
        ("structure", lambda item: (shapes[id(item)], tuple(sorted(item.counts.items())))),
        ("attachments", lambda item: shapes[id(item)] if item.attachments else None),
        ("order", lambda item: item.kind),
    ))


def align_resources(left: Frame, right: Frame, action_pairs: Sequence[Tuple[Action, Action]]) -> Dict[str, Tuple[str, str]]:
    """``left id -> (right id, basis)`` for resources the frames use."""
    result: Dict[str, Tuple[str, str]] = {}
    taken: set[str] = set()

    def match(left_id: str, right_id: str, basis: str) -> None:
        if left_id and right_id and left_id not in result and right_id not in taken:
            result[left_id] = (right_id, basis)
            taken.add(right_id)

    def unique(frame: Frame, key: Callable[[Any], Hashable]) -> Dict[Hashable, str]:
        groups: Dict[Hashable, List[str]] = defaultdict(list)
        for resource_id in sorted({access.resource_id for access in frame.accesses}):
            resource = frame.resources.get(resource_id)
            if resource is not None and (value := key(resource)) is not None:
                groups[value].append(resource_id)
        return {value: ids[0] for value, ids in groups.items() if len(ids) == 1}

    for basis, key in (("name", lambda item: (item.name, item.kind, item.signature) if item.named else None),
                       ("name_only", lambda item: (item.name, item.kind) if item.named else None)):
        left_ids, right_ids = unique(left, key), unique(right, key)
        for value, left_id in left_ids.items():
            if value in right_ids:
                match(left_id, right_ids[value], basis)
    # Resources without a name of their own: the same place in aligned actions, attachments before bindings.
    for left_action, right_action in action_pairs:
        for left_id, right_id in zip((*left_action.color_outputs, left_action.depth_output, left_action.destination),
                                     (*right_action.color_outputs, right_action.depth_output, right_action.destination)):
            if left_id and right_id and _alike(left, left_id, right, right_id):
                match(left_id, right_id, "output")
    for left_action, right_action in action_pairs:
        left_uses, right_uses = _uses(left, left_action, set(result)), _uses(right, right_action, taken)
        for key, left_ids in left_uses.items():
            right_ids = right_uses.get(key, [])
            if len(left_ids) == len(right_ids) == 1:
                match(left_ids[0], right_ids[0], "usage")
    return result


def _alike(left: Frame, left_id: str, right: Frame, right_id: str) -> bool:
    """Whether nothing says these are two different resources. Several resources of a frame may share one name."""
    first, second = left.resources.get(left_id), right.resources.get(right_id)
    return (first is not None and second is not None and not (first.named and second.named and first.name != second.name)
            and first.kind == second.kind and first.signature == second.signature)


def _look(resource: Resource) -> Hashable:
    return resource.name if resource.named else "", resource.kind, resource.signature


def _uses(frame: Frame, action: Action, known: set[str]) -> Dict[Hashable, List[str]]:
    """Unmatched resources of an action by usage and by what identifies them across captures."""
    result: Dict[Hashable, List[str]] = defaultdict(list)
    for access in frame.accesses_by_event.get(action.event_id, ()):
        resource = frame.resources.get(access.resource_id)
        if resource is not None and access.resource_id not in known:
            result[(access.usage, _look(resource))].append(access.resource_id)
    return result


@dataclass(slots=True)
class Difference:
    kind: str  # count, start, access, shader or state
    subject: str
    left: Any
    right: Any
    passes: Tuple[int, int]
    events: List[Tuple[int, int]] = field(default_factory=list)


@dataclass(slots=True)
class CaptureDiff:
    passes: List[Pair]
    actions: List[Tuple[Pair, Tuple[int, int]]]  # event ids aligned by a pair, with their pass indexes
    resources: Dict[str, Tuple[str, str]]
    unmatched_actions: Tuple[List[Tuple[int, int]], List[Tuple[int, int]]]  # (pass index, event id) per side
    differences: List[Difference]


def _work(item: Pass) -> List[Action]:
    return [action for action in item.actions if action.kind in _WORK]


def align_captures(left: Frame, left_passes: Sequence[Pass], right: Frame, right_passes: Sequence[Pass]) -> CaptureDiff:
    """Alignment only; ``find_differences`` fills in what differs once the caller has read the states it wants compared."""
    pass_pairs = align_passes(left, left_passes, right, right_passes)
    actions: List[Tuple[Pair, Tuple[int, int]]] = []
    for pair in pass_pairs:
        left_actions, right_actions = _work(left_passes[pair.left]), _work(right_passes[pair.right])
        actions += [(Pair(left_actions[item.left].event_id, right_actions[item.right].event_id, item.basis),
                     (pair.left, pair.right))
                    for item in align(left_actions, right_actions, (
                        ("call", lambda action: (action.kind, action.size)), ("order", lambda action: action.kind)))]
    # Work the two captures group into passes differently, for example because only one of them has markers.
    remaining = [_remaining(passes, [getattr(pair, side) for pair, _ in actions])
                 for side, passes in (("left", left_passes), ("right", right_passes))]
    for item in align(*remaining, (("regrouped", lambda entry: (entry[2], entry[1].kind, entry[1].size)),)):
        first, second = remaining[0][item.left], remaining[1][item.right]
        actions.append((Pair(first[1].event_id, second[1].event_id, item.basis), (first[0], second[0])))
    actions.sort(key=lambda entry: entry[0].left)
    unmatched = tuple([(index, action.event_id) for index, action, _ in _remaining(passes, [getattr(pair, side) for pair, _ in actions])]
                      for side, passes in (("left", left_passes), ("right", right_passes)))
    pairs = [(left.actions_by_event[pair.left], right.actions_by_event[pair.right]) for pair, _ in actions]
    return CaptureDiff(pass_pairs, actions, align_resources(left, right, pairs), unmatched, [])


def _remaining(passes: Sequence[Pass], matched: Sequence[int]) -> List[Tuple[int, Action, int]]:
    """Unmatched actions with their pass index and how many matched ones come before them."""
    events = sorted(matched)
    taken = set(events)
    return [(item.index, action, bisect_left(events, action.event_id)) for item in passes for action in _work(item)
            if action.event_id not in taken]


def state_order(diff: CaptureDiff, left: Frame) -> List[Pair]:
    """Aligned draws and dispatches in the order worth reading state for: the first of every pass, then the rest."""
    first: List[Pair] = []
    rest: List[Pair] = []
    seen: set[Tuple[int, int]] = set()
    for pair, owner in diff.actions:
        if left.actions_by_event[pair.left].kind in ("draw", "dispatch"):
            (rest if owner in seen else first).append(pair)
            seen.add(owner)
    return first + rest


States = Mapping[Tuple[int, int], Tuple[Mapping[str, Any], Mapping[str, Any]]]


def find_differences(diff: CaptureDiff, left: Frame, right: Frame, states: States) -> None:
    """Fill ``diff.differences``, ordered by where the left capture first shows them.

    A state is ``{"shaders": {stage: fingerprint}, "bindings": {slot: {"resource": id, ...}}, <section>: ...}``.
    """
    _align_by_binding(diff, left, right, states)
    _align_by_first_use(diff, left, right)
    found: Dict[Hashable, Difference] = {}
    mapping = {left_id: right_id for left_id, (right_id, _) in diff.resources.items()}

    def add(kind: str, subject: str, before: Any, after: Any, owner: Tuple[int, int], pair: Pair) -> None:
        key = (kind, subject, repr(before), repr(after), owner)
        found.setdefault(key, Difference(kind, subject, before, after, owner)).events.append((pair.left, pair.right))

    for pair, owner in diff.actions:
        before, after = left.actions_by_event[pair.left], right.actions_by_event[pair.right]
        if before.size != after.size:
            add("count", "groups" if before.kind == "dispatch" else "vertices_and_instances",
                list(before.size), list(after.size), owner, pair)
        if before.starts != after.starts:
            add("start", "index_vertex_instance", list(before.starts), list(after.starts), owner, pair)
        state = states.get((pair.left, pair.right))
        _compare_accesses(left, right, mapping, pair, bool(state), lambda *entry: add("access", *entry, owner, pair))
        if state is None:
            continue
        _compare_shaders(state[0].get("shaders", {}), state[1].get("shaders", {}),
                         lambda *entry: add("shader", *entry, owner, pair))
        _compare_bindings(left, right, mapping, state[0].get("bindings", {}), state[1].get("bindings", {}),
                          lambda *entry: add("state", *entry, owner, pair))
        for section in sorted((state[0].keys() | state[1].keys()) - {"shaders", "bindings"}):
            _compare_values(section, state[0].get(section), state[1].get(section),
                            lambda *entry: add("state", *entry, owner, pair))
    diff.differences = sorted(found.values(), key=lambda item: item.events[0])


def _align_by_binding(diff: CaptureDiff, left: Frame, right: Frame, states: States) -> None:
    """Match look-alike resources that aligned actions bind to the same slot."""
    taken = {right_id for right_id, _ in diff.resources.values()}
    for pair, _ in diff.actions:
        before, after = states.get((pair.left, pair.right), ({}, {}))
        for slot, first in before.get("bindings", {}).items():
            left_id, right_id = first["resource"], after.get("bindings", {}).get(slot, {}).get("resource", "")
            if left_id not in diff.resources and right_id not in taken and _alike(left, left_id, right, right_id):
                diff.resources[left_id] = (right_id, "binding")
                taken.add(right_id)


def _align_by_first_use(diff: CaptureDiff, left: Frame, right: Frame) -> None:
    """Pair what is left where both frames have the same number of look-alikes: in the order the frames first use them."""
    def groups(frame: Frame, known: Set[str]) -> Dict[Hashable, List[str]]:
        result: Dict[Hashable, List[str]] = defaultdict(list)
        for resource_id in dict.fromkeys(access.resource_id for access in frame.accesses):
            if resource_id not in known and resource_id in frame.resources:
                result[_look(frame.resources[resource_id])].append(resource_id)
        return result

    left_groups = groups(left, set(diff.resources))
    right_groups = groups(right, {right_id for right_id, _ in diff.resources.values()})
    for look, left_ids in left_groups.items():
        right_ids = right_groups.get(look, [])
        if len(left_ids) == len(right_ids):
            diff.resources.update((left_id, (right_id, "first_use")) for left_id, right_id in zip(left_ids, right_ids))


Add = Callable[[str, Any, Any], None]


def _compare_accesses(left: Frame, right: Frame, mapping: Mapping[str, str], pair: Pair, bindings_known: bool, add: Add) -> None:
    def uses(frame: Frame, event_id: int) -> Dict[Tuple[str, str], str]:
        return {(access.usage, access.resource_id): access.resource_id
                for access in frame.accesses_by_event.get(event_id, ())
                if access.role != "discard" and not (bindings_known and access.role == "shader")}

    before, after = uses(left, pair.left), uses(right, pair.right)
    expected = {(usage, mapping.get(resource_id, "")) for usage, resource_id in before}
    gone = sorted((usage, resource_id) for usage, resource_id in before if (usage, mapping.get(resource_id, "")) not in after)
    new = sorted(key for key in after if key not in expected)
    for usage in sorted({usage for usage, _ in (*gone, *new)}):
        add(usage, [left.name_of(resource_id) for name, resource_id in gone if name == usage],
            [right.name_of(resource_id) for name, resource_id in new if name == usage])


def _compare_shaders(before: Mapping[str, Mapping[str, Any]], after: Mapping[str, Mapping[str, Any]], add: Add) -> None:
    for stage in sorted(before.keys() | after.keys()):
        first, second = before.get(stage), after.get(stage)
        if first is None or second is None:
            add(stage, first and first["shader_id"], second and second["shader_id"])
            continue
        # A level that is missing on either side cannot testify to equality.
        equal = next((level for level in ("l0", "l1", "l2") if first[level] is not None and first[level] == second[level]), "none")
        if equal == "l0" and first["entry_point"] == second["entry_point"]:
            continue
        add(stage, {"shader_id": first["shader_id"], "entry_point": first["entry_point"], "equal_at": equal},
            {"shader_id": second["shader_id"], "entry_point": second["entry_point"], "equal_at": equal})


def _compare_bindings(left: Frame, right: Frame, mapping: Mapping[str, str], before: Mapping[str, Mapping[str, Any]],
                      after: Mapping[str, Mapping[str, Any]], add: Add) -> None:
    for slot in sorted(before.keys() | after.keys()):
        first, second = before.get(slot), after.get(slot)
        if first is None or second is None:
            add(f"bindings.{slot}", first and left.name_of(first["resource"]), second and right.name_of(second["resource"]))
            continue
        if (first["resource"] or second["resource"]) and mapping.get(first["resource"], "") != second["resource"]:
            add(f"bindings.{slot}.resource", left.name_of(first["resource"]), right.name_of(second["resource"]))
        for name in sorted((first.keys() | second.keys()) - {"resource"}):
            _compare_values(f"bindings.{slot}.{name}", first.get(name), second.get(name), add)


def _compare_values(path: str, before: Any, after: Any, add: Add) -> None:
    if isinstance(before, Mapping) and isinstance(after, Mapping):
        for name in sorted(before.keys() | after.keys()):
            _compare_values(f"{path}.{name}", before.get(name), after.get(name), add)
    elif isinstance(before, (list, tuple)) and isinstance(after, (list, tuple)):
        for index in range(max(len(before), len(after))):
            _compare_values(f"{path}[{index}]", before[index] if index < len(before) else None,
                            after[index] if index < len(after) else None, add)
    elif before != after:
        add(path, before, after)
