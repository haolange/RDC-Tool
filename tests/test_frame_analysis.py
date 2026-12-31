"""Passes, resource versions, provenance and capture comparison on hand-written frames."""
from __future__ import annotations

from dataclasses import replace

import pytest

from gpu_tool.backends.renderdoc import frame_facts
from gpu_tool.backends.renderdoc.frame_facts import FrameFacts
from gpu_tool.computation import capture_diff, provenance
from gpu_tool.computation.frame import DERIVED, EXACT, INFERRED, Access, Action, Frame, Resource
from gpu_tool.computation.passes import build_passes
from gpu_tool.computation.versions import build_edges, build_versions

_ROLES = {"read": ("shader", True, False, DERIVED), "write": ("shader", False, True, DERIVED), "rw": ("shader", True, True, INFERRED),
          "target": ("attachment", False, True, DERIVED), "depth": ("attachment", True, True, DERIVED),
          "copy_src": ("transfer", True, False, EXACT), "copy_dst": ("transfer", False, True, EXACT),
          "clear": ("clear", False, True, EXACT), "discard": ("discard", False, False, EXACT), "cpu": ("cpu", False, True, EXACT)}


class Recording:
    """A frame written down command by command."""

    def __init__(self, **textures: tuple[int, int]) -> None:
        self.actions: list[Action] = []
        self.accesses: list[Access] = []
        self.shapes = textures

    def add(self, kind: str, *uses: str, markers: str = "", colors: str = "", depth: str = "", ops: dict | None = None,
            size: tuple[int, ...] = (3, 1), destination: str = "") -> int:
        event_id = 10 * (len(self.actions) + 1)
        self.actions.append(Action(event_id, kind, kind, tuple(markers.split("/")) if markers else (), tuple(colors.split()), depth,
                                   destination, size if kind in ("draw", "dispatch") else (), ops or {}))
        targets = [*(f"target:{name}" for name in colors.split()), *([f"depth:{depth}"] if depth else [])] if kind == "draw" else []
        for use in (*uses, *targets):
            how, name = use.split(":")
            role, reads, writes, certainty = _ROLES[how]
            self.accesses.append(Access(event_id, name, how, role, reads, writes, certainty))
        return event_id

    def frame(self) -> Frame:
        names = sorted({access.resource_id for access in self.accesses})
        return Frame(tuple(self.actions), tuple(self.accesses), {
            name: Resource(name, name, "texture", (self.shapes.get(name, (1, 1)),), *self.shapes.get(name, (1, 1))) for name in names})


def _analyse(recording: Recording):
    frame = recording.frame()
    passes = build_passes(frame)
    return frame, passes, build_versions(frame, passes)


def test_without_api_passes_the_outputs_split_draws_and_a_preceding_clear_belongs_to_its_pass() -> None:
    recording = Recording()
    recording.add("clear", "clear:gbuffer", destination="gbuffer")
    recording.add("clear", "clear:depth", destination="depth")
    recording.add("draw", colors="gbuffer", depth="depth")
    recording.add("boundary")
    recording.add("draw", colors="gbuffer", depth="depth")
    recording.add("draw", "read:gbuffer", colors="back")
    _, passes, versions = _analyse(recording)

    assert [(item.basis, item.begin, item.end) for item in passes] == [("output_targets", 10, 50), ("output_targets", 60, 60)]
    assert {item.resource_id: item.load for item in passes[0].attachments} == {"gbuffer": "clear", "depth": "clear"}
    assert [item.previous for item in versions["gbuffer"]] == ["", "replaced"]


def test_a_draw_that_samples_what_the_run_rendered_starts_a_new_pass_even_with_the_same_outputs() -> None:
    recording = Recording()
    recording.add("draw", "write:history", colors="back")
    recording.add("draw", "read:history", colors="back")
    _, passes, _ = _analyse(recording)
    assert len(passes) == 2


def test_dispatches_group_until_one_reads_what_an_earlier_one_wrote_or_the_marker_changes() -> None:
    recording = Recording()
    recording.add("dispatch", "write:a", markers="Cull")
    recording.add("dispatch", "write:b", markers="Cull")
    recording.add("dispatch", "read:a", "write:c", markers="Cull")
    recording.add("dispatch", "write:d", markers="Light")
    _, passes, _ = _analyse(recording)
    assert [(item.begin, item.end, item.name) for item in passes] == [(10, 20, "Cull"), (30, 30, "Cull"), (40, 40, "Light")]


def test_an_api_pass_keeps_its_bounds_whatever_the_markers_and_an_empty_one_counts_only_if_it_clears() -> None:
    recording = Recording()
    recording.add("pass_begin", markers="Scene", colors="hdr", ops={"color": "load"})
    recording.add("draw", colors="hdr", markers="Scene/Opaque")
    recording.add("draw", colors="hdr", markers="Scene/Sky")
    recording.add("pass_end", markers="Scene", colors="hdr", ops={"color": "discard"})
    recording.add("pass_begin", colors="hdr", ops={"color": "load"})
    recording.add("pass_end", colors="hdr")
    recording.add("pass_begin", colors="hdr", ops={"color": "clear"})
    recording.add("pass_end", colors="hdr")
    _, passes, versions = _analyse(recording)

    assert [(item.basis, item.name, item.name_source) for item in passes] == [
        ("api_render_pass", "Scene", "marker"), ("api_render_pass", "graphics 1", "generated")]
    assert (passes[0].attachments[0].load, passes[0].attachments[0].store) == ("load", "discard")
    first, second = versions["hdr"][1:]
    assert (first.previous, first.outcome) == ("loaded", "discarded")
    assert (second.previous, second.outcome, second.certainty) == ("replaced", "frame_end", EXACT)


def test_versions_say_what_became_of_every_write() -> None:
    recording = Recording()
    recording.add("dispatch", "write:t", markers="One")
    recording.add("dispatch", "write:t", markers="Two")
    recording.add("clear", "clear:t", destination="t")
    recording.add("dispatch", "read:t", "read:static", markers="Three")
    recording.add("dispatch", "write:t", markers="Four")
    recording.add("clear", "clear:t", destination="t")
    _, passes, versions = _analyse(recording)

    assert [(item.producer, item.previous, item.outcome) for item in versions["t"]] == [
        (None, "", "carried"), (0, "may_persist", "carried"), (1, "may_persist", "overwritten_unread"), (2, "replaced", "consumed"),
        (4, "may_persist", "overwritten_unread"), (5, "replaced", "frame_end")]
    edges = [(edge.producer, edge.consumer, edge.kind, edge.certainty) for edge in build_edges(versions)]
    assert edges == [(0, 1, "persist", INFERRED), (2, 3, "read", DERIVED), (2, 4, "persist", INFERRED)]
    assert len(passes) == 6 and len(versions["static"]) == 1


def test_a_discard_between_passes_makes_the_next_write_start_from_nothing() -> None:
    recording = Recording()
    recording.add("dispatch", "write:t", markers="One")
    recording.add("copy", "discard:t", "copy_src:a", "copy_dst:b")
    recording.add("dispatch", "write:t", markers="Two")
    _, _, versions = _analyse(recording)
    assert versions["t"][-1].previous == "replaced"


def test_a_clear_of_one_mip_does_not_replace_the_whole_texture_but_does_replace_that_mip() -> None:
    recording = Recording(chain=(4, 1))
    recording.add("dispatch", "write:chain", markers="One")
    recording.add("clear", "clear:chain", destination="chain")
    frame, passes, versions = _analyse(recording)
    assert versions["chain"][-1].previous == "may_persist"
    mip = build_versions(frame, passes, resource_ids=["chain"], select=lambda access: True, single_subresource=True)
    assert mip["chain"][-1].previous == "replaced"


def _bloom_frame() -> Recording:
    recording = Recording()
    recording.add("draw", "read:albedo_map", colors="hdr", markers="Scene")
    recording.add("draw", "read:sky_map", colors="hdr", markers="Scene")
    recording.add("draw", "read:hdr", colors="bloom", markers="Bloom")
    recording.add("draw", "read:hdr", "read:bloom", colors="back", markers="Composite")
    recording.add("draw", "read:font", colors="back", markers="Interface")
    return recording


def test_provenance_follows_the_events_that_wrote_the_content_not_the_whole_pass() -> None:
    frame, passes, versions = _analyse(_bloom_frame())
    result = provenance.trace(frame, passes, versions, "back", writer_events=[40])

    assert set(result.nodes) == {("back", 1), ("back", 0), ("hdr", 1), ("hdr", 0), ("bloom", 1), ("bloom", 0),
                                 ("albedo_map", 0), ("sky_map", 0)}
    assert {(link.source[0], tuple(link.event_ids), link.certainty) for link in result.links if link.target == ("hdr", 1)} == {
        ("albedo_map", (10,), DERIVED), ("sky_map", (20,), DERIVED), ("hdr", (), INFERRED)}
    assert all(node.frontier == ("before_frame" if key[1] == 0 else "") for key, node in result.nodes.items())
    # Without the narrowing the interface's font contributes too.
    assert ("font", 0) in provenance.trace(frame, passes, versions, "back").nodes


def test_provenance_at_an_event_sees_only_what_was_written_by_then() -> None:
    frame, passes, versions = _analyse(_bloom_frame())
    result = provenance.trace(frame, passes, versions, "hdr", event_id=10)
    assert result.nodes[("hdr", 1)].writers == [10] and ("sky_map", 0) not in result.nodes


def test_provenance_names_why_it_stops() -> None:
    recording = Recording()
    recording.add("copy", "cpu:upload")
    recording.add("acceleration_structure", "write:blas")
    recording.add("dispatch", "read:upload", "read:blas", "write:out")
    frame, passes, versions = _analyse(recording)
    result = provenance.trace(frame, passes, versions, "out")
    reasons = {key: node.frontier for key, node in result.nodes.items()}
    assert (reasons[("upload", 1)], reasons[("blas", 1)]) == ("cpu_write", "untracked_inputs")

    shallow = provenance.trace(frame, passes, versions, "out", max_depth=0)
    assert shallow.nodes[("out", 1)].frontier == "max_depth" and not shallow.links
    assert provenance.trace(frame, passes, versions, "out", max_nodes=1).nodes[("out", 1)].frontier == "max_nodes"


def _diff(left: Recording, right: Recording, states: dict | None = None):
    frames = [recording.frame() for recording in (left, right)]
    passes = [build_passes(frame) for frame in frames]
    diff = capture_diff.align_captures(frames[0], passes[0], frames[1], passes[1])
    capture_diff.find_differences(diff, *frames, states or {})
    return diff, frames, passes


def test_a_capture_does_not_differ_from_itself() -> None:
    diff, _, passes = _diff(_bloom_frame(), _bloom_frame())
    assert not diff.differences and diff.unmatched_actions == ([], [])
    # The last two draws share their output, so they are one pass that no single marker names.
    assert len(passes[0]) == 3 and [pair.basis for pair in diff.passes] == ["marker", "marker", "structure"]


def test_an_inserted_pass_is_reported_alone() -> None:
    right = _bloom_frame()
    extra = Recording()
    for action in right.actions[:3]:
        extra.actions.append(action)
    extra.accesses = [access for access in right.accesses if access.event_id <= 30]
    extra.add("draw", "read:hdr", colors="debug", markers="Debug")
    for action in right.actions[3:]:
        shifted = replace(action, event_id=action.event_id + 10)
        extra.actions.append(shifted)
        extra.accesses += [replace(access, event_id=shifted.event_id) for access in right.accesses if access.event_id == action.event_id]
    diff, _, passes = _diff(_bloom_frame(), extra)
    assert not diff.differences
    assert {item.name for item in passes[1]} - {passes[1][pair.right].name for pair in diff.passes} == {"Debug"}
    assert diff.unmatched_actions == ([], [(2, 40)])


def _anonymous(recording: Recording, prefix: str) -> Frame:
    frame = recording.frame()
    rename = {name: f"{prefix}{index}" for index, name in enumerate(sorted(frame.resources, reverse=prefix == "r"))}
    return Frame(
        tuple(replace(action, markers=(), color_outputs=tuple(rename[name] for name in action.color_outputs)) for action in frame.actions),
        tuple(replace(access, resource_id=rename[access.resource_id]) for access in frame.accesses),
        {rename[name]: replace(item, resource_id=rename[name], name=rename[name], named=False) for name, item in frame.resources.items()})


def test_unnamed_captures_align_by_structure_outputs_and_bindings() -> None:
    left, right = _anonymous(_bloom_frame(), "l"), _anonymous(_bloom_frame(), "r")
    diff = capture_diff.align_captures(left, build_passes(left), right, build_passes(right))
    states = {(event, event): tuple({"bindings": {"ps.0": {"resource": next(
        access.resource_id for access in frame.accesses_by_event[event] if access.role == "shader")}}} for frame in (left, right))
        for event in (10, 20)}
    capture_diff.find_differences(diff, left, right, states)
    assert {pair.basis for pair in diff.passes} == {"structure"}
    assert {basis for _, basis in diff.resources.values()} >= {"output"}
    assert not diff.differences


def _shared_name(recording: Recording, *names: str) -> Frame:
    frame = recording.frame()
    return replace(frame, resources={key: replace(item, name="ubo") if key in names else item for key, item in frame.resources.items()})


def test_resources_that_share_a_name_are_not_a_difference() -> None:
    frames = []
    for names in (("a", "b"), ("c", "d")):
        recording = Recording()
        recording.add("dispatch", *(f"read:{name}" for name in names), "write:out", markers="Cull")
        recording.add("dispatch", f"read:{names[1]}", "write:out", markers="Light")
        frames.append(_shared_name(recording, *names))
    passes = [build_passes(frame) for frame in frames]
    diff = capture_diff.align_captures(frames[0], passes[0], frames[1], passes[1])
    capture_diff.find_differences(diff, *frames, {})
    assert diff.resources == {"out": ("out", "name"), "b": ("d", "usage"), "a": ("c", "first_use")}
    assert not diff.differences


def test_draws_from_another_part_of_the_buffers_differ() -> None:
    left, right = _bloom_frame(), _bloom_frame()
    right.actions[1] = replace(right.actions[1], starts=(36, 0, 0, 0))
    diff, _, _ = _diff(left, right)
    assert [(item.kind, item.right, item.events) for item in diff.differences] == [("start", [36, 0, 0, 0], [(20, 20)])]


def test_depth_reads_are_extended_only_to_the_draws_that_were_sampled_for_them() -> None:
    recording = Recording()
    for _ in range(2):
        recording.add("draw", colors="back", markers="Scene")
    frame = recording.frame()
    depth = [Access(event_id, "z", "DepthStencilTarget", "attachment", True, True, INFERRED) for event_id in (10, 20)]
    facts = FrameFacts(replace(frame, accesses=(*frame.accesses, *depth)), build_passes(frame))
    events, questions = frame_facts._state_events(facts, None)
    assert events == [10, 20] and questions == {0: depth}
    facts.resolved[(10, "z", "DepthStencilTarget")] = (True, False, EXACT)
    # A later question about another resource reads no depth, so it says nothing about the second draw.
    assert frame_facts._state_events(facts, {"back"}) == ([], {})
    frame_facts._extend_sampled_depth(facts, {})
    assert [access.event_id for access in facts.unresolved()] == [20]
    frame_facts._extend_sampled_depth(facts, questions)
    assert not facts.unresolved()


def test_actions_grouped_into_other_passes_still_find_their_counterpart() -> None:
    left, right = Recording(), Recording()
    for recording, markers in ((left, ("History", "Readback")), (right, ("", ""))):
        recording.add("draw", colors="back")
        for name, marker in zip(("history", "readback"), markers):
            recording.add("copy", "copy_src:back", f"copy_dst:{name}", markers=marker)
    diff, _, passes = _diff(left, right)
    assert (len(passes[0]), len(passes[1])) == (3, 2)
    assert [pair.basis for pair, _ in diff.actions] == ["call", "call", "regrouped"]
    assert diff.unmatched_actions == ([], []) and not diff.differences


def _state(texture: str, l0: str, l1: str | None, blend: str = "add") -> dict:
    return {"shaders": {"ps": {"shader_id": "7", "entry_point": "main", "l0": l0, "l1": l1, "l2": None}},
            "bindings": {"ps.t0": {"resource": texture, "view": {"firstMip": 0}}}, "blend": {"targets": [{"op": blend}]}}


def test_differences_name_the_field_and_collect_the_events_that_show_it() -> None:
    left, right = _bloom_frame(), _bloom_frame()
    right.actions[1] = replace(right.actions[1], size=(3, 9))
    states = {(event, event): (_state("albedo_map", "a", "x"), _state("sky_map", "b", "x", "max")) for event in (10, 20)}
    diff, _, _ = _diff(left, right, states)
    assert [(item.kind, item.subject, item.left, item.right, len(item.events)) for item in diff.differences if item.kind != "shader"] == [
        ("state", "bindings.ps.t0.resource", "albedo_map", "sky_map", 2), ("state", "blend.targets[0].op", "add", "max", 2),
        ("count", "vertices_and_instances", [3, 1], [3, 9], 1)]
    shader = next(item for item in diff.differences if item.kind == "shader")
    assert shader.left["equal_at"] == "l1" and shader.passes == (0, 0)


def test_a_missing_fingerprint_level_is_not_equality() -> None:
    states = {(10, 10): (_state("albedo_map", "a", None), _state("albedo_map", "b", None))}
    diff, _, _ = _diff(_bloom_frame(), _bloom_frame(), states)
    assert diff.differences[0].left["equal_at"] == "none"


def test_without_state_the_recorded_bindings_are_compared() -> None:
    left, right = _bloom_frame(), _bloom_frame()
    right.accesses = [replace(access, resource_id="sky_map") if access.resource_id == "albedo_map" else access for access in right.accesses]
    diff, _, _ = _diff(left, right)
    assert [(item.kind, item.left, item.right) for item in diff.differences] == [("access", ["albedo_map"], ["sky_map"])]


def test_the_first_action_of_every_pass_is_worth_comparing_first() -> None:
    diff, frames, _ = _diff(_bloom_frame(), _bloom_frame())
    assert [pair.left for pair in capture_diff.state_order(diff, frames[0])] == [10, 30, 40, 20, 50]


@pytest.mark.parametrize(("left", "right", "expected"), [
    ("abc", "abc", [(0, 0), (1, 1), (2, 2)]), ("abc", "axbc", [(0, 0), (1, 2), (2, 3)]), ("ab", "ba", [(0, 1)]), ("", "a", [])])
def test_alignment_keeps_order(left: str, right: str, expected: list) -> None:
    assert [(pair.left, pair.right) for pair in capture_diff.align(left, right, (("same", lambda item: item),))] == expected
