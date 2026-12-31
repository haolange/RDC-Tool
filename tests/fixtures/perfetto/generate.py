"""Writes the Perfetto fixtures with perfetto's own protobuf classes, so the reader is checked against the official schema.

    pip install --target <directory> perfetto==0.60.0 protobuf==7.37.1
    PYTHONPATH=<directory> python tests/fixtures/perfetto/generate.py

``labelled.pftrace`` has everything a driver can offer: three replays of one
frame, 10 ms each, whose work carries EID labels, next to another process's.

    0..2 ms EID:17    3..7 ms EID:39, with a draw of its own at 4..5 ms    8..9 ms Resolve    9..10 ms the other process

``indexed.pftrace`` is the older form without labels, with a lossy buffer and
an event on a clock that is never related to the others.
"""

from __future__ import annotations

import zlib
from pathlib import Path

from perfetto.protos.perfetto.trace import perfetto_trace_pb2 as pf

MS = 1_000_000
REPLAY, OTHER = 4242, 77
CLEARED, NEEDED = 1, 2
STAGES, COUNTERS = 2, 3  # trusted_packet_sequence_id of the two writers
GPU_CLOCK, COUNTER_CLOCK, UNRELATED_CLOCK = 64, 70, 99
BOOT_START, GPU_START, COUNTER_START_US = 1_000 * MS, 5 * MS, 40_000
D = pf.GpuCounterDescriptor


def extend(message, number: int, value: int) -> None:
    """Set an integer field that perfetto's schema has but the published Python package does not know yet."""
    message.MergeFromString(bytes([number << 3 & 0x7F | (0x80 if number > 15 else 0), *([number >> 4] if number > 15 else []), value]))


def spec(counter_id: int, name: str, group: int, *units: list[int], default: bool = True, forwards: bool = False, value_type: int = 0,
         standard: int = 0):
    item = D.GpuCounterSpec(counter_id=counter_id, name=name, description=f"{name} of the test GPU", groups=[group],
                            numerator_units=units[0], denominator_units=units[1] if len(units) > 1 else [], select_by_default=default)
    if forwards:
        item.value_direction = D.GpuCounterSpec.VALUE_DIRECTION_FORWARDS_LOOKING
    if value_type:
        extend(item, 13, value_type)
    if standard:
        extend(item, 14, standard)
    return item


SPECS = [spec(1, "Shader Busy", D.COMPUTE, [D.PERCENT]), spec(2, "Read Bytes", D.MEMORY, [D.BYTE], value_type=1),
         spec(3, "Read Bandwidth", D.MEMORY, [D.BYTE], [D.SECOND], forwards=True, standard=7), spec(4, "Temperature", D.SYSTEM, [D.CELSIUS], default=False)]


def labelled() -> bytes:
    trace = pf.Trace()
    first = trace.packet.add(trusted_packet_sequence_id=STAGES, sequence_flags=CLEARED)
    first.clock_snapshot.primary_trace_clock = 6
    first.clock_snapshot.clocks.add(clock_id=6, timestamp=BOOT_START)
    first.clock_snapshot.clocks.add(clock_id=GPU_CLOCK, timestamp=GPU_START, is_incremental=True)
    first.trace_packet_defaults.timestamp_clock_id = GPU_CLOCK
    first.interned_data.gpu_specifications.add(iid=1, name="Graphics Queue")
    extend(first.interned_data.gpu_specifications.add(iid=2, name="Render"), 6, 2)
    extend(first.interned_data.gpu_specifications.add(iid=3, name="Draw"), 6, 14)
    first.interned_data.graphics_contexts.add(iid=11, pid=REPLAY)
    first.interned_data.graphics_contexts.add(iid=12, pid=OTHER)
    first.interned_data.event_names.add(iid=5, name="EID:17")
    second = trace.packet.add(trusted_packet_sequence_id=COUNTERS, sequence_flags=CLEARED)
    second.clock_snapshot.primary_trace_clock = 6
    second.clock_snapshot.clocks.add(clock_id=6, timestamp=BOOT_START)
    second.clock_snapshot.clocks.add(clock_id=COUNTER_CLOCK, timestamp=COUNTER_START_US, unit_multiplier_ns=1000)
    second.interned_data.gpu_counter_descriptors.add(iid=9).counter_descriptor.specs.extend(SPECS)

    now = 0
    for frame in range(3):
        for start, length, name, context, stage in ((0, 2, "EID:17", 11, 2), (3, 4, "GBuffer EID:39", 11, 2), (4, 1, "GBuffer EID:39", 11, 3),
                                                    (8, 1, "Resolve", 11, 2), (9, 1, "Game", 12, 2)):
            begin = (frame * 10 + start) * MS
            packet = trace.packet.add(trusted_packet_sequence_id=STAGES, sequence_flags=NEEDED, timestamp=begin - now)
            now = begin
            event = packet.gpu_render_stage_event
            event.duration, event.hw_queue_iid, event.stage_iid, event.context, event.submission_id = length * MS, 1, stage, context, frame
            event.render_pass_handle = 0xABC0 + context
            if name == "EID:17":
                event.name_iid = 5
            else:
                event.name = name
    for millisecond in range(31):  # A sample describes the millisecond before it, the forwards looking counter the one after.
        packet = trace.packet.add(trusted_packet_sequence_id=COUNTERS, sequence_flags=NEEDED, timestamp_clock_id=COUNTER_CLOCK,
                                  timestamp=COUNTER_START_US + millisecond * 1000)
        event = packet.gpu_counter_event
        event.counter_descriptor_iid = 9
        before, after = (millisecond - 1) % 10, millisecond % 10
        event.counters.add(counter_id=1, double_value=80.0 if before < 2 else 40.0 if 3 <= before < 7 else 0.0)
        event.counters.add(counter_id=2, int_value=1000)
        event.counters.add(counter_id=3, double_value=5e9 if 3 <= after < 7 else 0.0)
    whole = trace.SerializeToString()
    return pf.Trace(packet=[pf.TracePacket(compressed_packets=zlib.compress(whole, 9))]).SerializeToString()


def indexed() -> bytes:
    trace = pf.Trace()
    first = trace.packet.add(trusted_packet_sequence_id=STAGES)
    first.clock_snapshot.primary_trace_clock = 6
    first.clock_snapshot.clocks.add(clock_id=6, timestamp=BOOT_START)
    first.clock_snapshot.clocks.add(clock_id=3, timestamp=BOOT_START - 5 * MS)
    named = trace.packet.add(trusted_packet_sequence_id=STAGES)
    listed = named.gpu_render_stage_event.specifications
    listed.context_spec.context, listed.context_spec.pid = 1, REPLAY
    listed.hw_queue.add(name="Vertex")
    listed.hw_queue.add(name="Fragment")
    listed.stage.add(name="Binning")
    listed.stage.add(name="Render")
    for start, clock in ((0, 3), (20, 3), (0, UNRELATED_CLOCK)):
        packet = trace.packet.add(trusted_packet_sequence_id=STAGES, timestamp=BOOT_START - 5 * MS + start * MS, timestamp_clock_id=clock)
        event = packet.gpu_render_stage_event
        event.duration, event.hw_queue_id, event.stage_id, event.context, event.render_pass_handle = 6 * MS, 1, 1, 1, 0x51
    for millisecond in range(2):  # The service marks the first packet of a writer as well as those after a loss.
        counters = trace.packet.add(trusted_packet_sequence_id=COUNTERS, timestamp=BOOT_START + millisecond * MS, previous_packet_dropped=1)
        counters.gpu_counter_event.counters.add(counter_id=1, int_value=-3)
        if millisecond == 0:
            counters.gpu_counter_event.counter_descriptor.specs.extend(SPECS[:1])
    log = trace.packet.add(trusted_packet_sequence_id=STAGES, timestamp=BOOT_START)
    log.gpu_log.tag, log.gpu_log.log_message = "driver", "counter group already in use"
    return trace.SerializeToString()


def service_state() -> bytes:
    """What ``perfetto --query-raw`` prints on a device whose driver appends its name to the data sources."""
    state = pf.TracingServiceState()
    for name in ("linux.ftrace", "gpu.counters.adreno", "gpu.renderstages.adreno", "gpu.counters_like", "vulkan.memory_tracker"):
        descriptor = state.data_sources.add(producer_id=1).ds_descriptor
        descriptor.name = name
        if name == "gpu.counters.adreno":
            descriptor.gpu_counter_descriptor.specs.extend(SPECS)
    return state.SerializeToString()


if __name__ == "__main__":
    here = Path(__file__).parent
    for name, content in (("labelled.pftrace", labelled()), ("indexed.pftrace", indexed()), ("service_state.pb", service_state())):
        (here / name).write_bytes(content)
