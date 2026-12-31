"""The GPU part of a Perfetto trace: counters and render stages on one clock.

Field numbers are those of perfetto's public trace protos; every name in a
comment is the proto's own.
"""

from __future__ import annotations

import zlib
from bisect import bisect_right
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterator, List, Mapping, Tuple

from gpu_tool.native.perfetto import protobuf as pb

_BOOTTIME = 6
_FIRST_SEQUENCE_CLOCK, _LAST_SEQUENCE_CLOCK = 64, 127
_INCREMENTAL_STATE_CLEARED = 1
GROUPS = {0: "UNCLASSIFIED", 1: "SYSTEM", 2: "VERTICES", 3: "FRAGMENTS", 4: "PRIMITIVES", 5: "MEMORY", 6: "COMPUTE", 7: "RAY_TRACING"}
UNITS = dict(enumerate((
    "NONE BIT KILOBIT MEGABIT GIGABIT TERABIT PETABIT BYTE KILOBYTE MEGABYTE GIGABYTE TERABYTE PETABYTE HERTZ KILOHERTZ MEGAHERTZ "
    "GIGAHERTZ TERAHERTZ PETAHERTZ NANOSECOND MICROSECOND MILLISECOND SECOND MINUTE HOUR VERTEX PIXEL TRIANGLE MILLIWATT WATT KILOWATT "
    "JOULE VOLT AMPERE CELSIUS FAHRENHEIT KELVIN PERCENT PRIMITIVE FRAGMENT INSTRUCTION CYCLE").split()))
# GpuCounterDescriptor.StandardCounter without its prefix: identities that mean the same on every vendor's GPU.
STANDARD_COUNTERS = dict(enumerate((
    "ACTIVE_CYCLES INPUT_PRIMITIVES SHADED_FRAGMENTS SHADER_ALU_UTILIZATION TEXTURE_UTILIZATION L2_CACHE_READ_HIT_RATIO "
    "MEMORY_READ_BANDWIDTH MEMORY_WRITE_BANDWIDTH").split(), start=1))
_FORWARDS_LOOKING, _INCREMENTAL_SUM = 2, 1
_STANDARD_STAGE_CUSTOM = 14


class NotPerfetto(ValueError):
    """The file is not a Perfetto trace."""


@dataclass(frozen=True)
class CounterSpec:
    counter_id: int
    name: str
    description: str
    groups: Tuple[str, ...]
    numerator_units: Tuple[str, ...]
    denominator_units: Tuple[str, ...]
    select_by_default: bool
    # A sample describes the time up to its timestamp, or for a forwards looking counter the time after it.
    forwards_looking: bool = False
    # Every sample is an amount that was counted since the last one, so samples add up. Only newer drivers say so.
    incremental_sum: bool = False
    standard: str = ""  # one of STANDARD_COUNTERS, or empty


@dataclass(frozen=True)
class CounterSample:
    timestamp_ns: int
    gpu_id: int
    counter_id: int
    value: float


@dataclass(frozen=True)
class RenderStage:
    start_ns: int
    duration_ns: int
    queue: str
    stage: str
    name: str
    gpu_id: int
    render_pass: int
    render_pass_instance: int
    submission_id: int
    process_id: int
    # Part of another stage, or a wrapper around some: its time is in theirs and must not be added to it.
    nested: bool
    extra: Mapping[str, str]


@dataclass
class GpuTrace:
    counters: Dict[int, CounterSpec] = field(default_factory=dict)
    samples: List[CounterSample] = field(default_factory=list)
    stages: List[RenderStage] = field(default_factory=list)
    messages: List[str] = field(default_factory=list)  # what the GPU driver itself logged
    undated: int = 0  # GPU packets on a clock the trace never relates to its own time line
    dropped: bool = False  # the service lost packets; what is present is incomplete


def counter_specs(descriptor: pb.Message) -> Dict[int, CounterSpec]:
    """GpuCounterDescriptor.specs"""
    specs = {}
    for spec in pb.messages(descriptor, 1):
        counter_id = pb.integer(spec, 1)
        specs[counter_id] = CounterSpec(
            counter_id, pb.text(spec, 2), pb.text(spec, 3), tuple(GROUPS.get(value, str(value)) for value in pb.integers(spec, 10)),
            tuple(UNITS.get(value, str(value)) for value in pb.integers(spec, 7)),
            tuple(UNITS.get(value, str(value)) for value in pb.integers(spec, 8)), bool(pb.integer(spec, 9)),
            pb.integer(spec, 11) == _FORWARDS_LOOKING, pb.integer(spec, 13) == _INCREMENTAL_SUM,
            STANDARD_COUNTERS.get(pb.integer(spec, 14), ""))
    return specs


class _Clocks:
    """ClockSnapshot: moments at which several clocks were read together."""

    def __init__(self) -> None:
        self.primary = _BOOTTIME
        # (from clock, to clock) -> snapshots as (from, to) nanoseconds, in the order recorded
        self._pairs: Dict[Tuple[Any, Any], List[Tuple[int, int]]] = {}
        self._incremental: Dict[Any, List[int]] = {}  # clock -> [unit, last value]
        self._units: Dict[Any, int] = {}

    def _key(self, clock_id: int, sequence: int) -> Any:
        return (sequence, clock_id) if _FIRST_SEQUENCE_CLOCK <= clock_id <= _LAST_SEQUENCE_CLOCK else clock_id

    def snapshot(self, message: pb.Message, sequence: int) -> None:
        self.primary = pb.integer(message, 2, self.primary)
        read = {}
        for clock in pb.messages(message, 1):
            key, unit = self._key(pb.integer(clock, 1), sequence), pb.integer(clock, 4, 1) or 1
            self._units[key] = unit
            if pb.integer(clock, 3):
                self._incremental[key] = [unit, pb.integer(clock, 2)]
            read[key] = pb.integer(clock, 2) * unit
        if self.primary in read:
            for key, value in read.items():
                self._pairs.setdefault((key, self.primary), []).append((value, read[self.primary]))

    def absolute(self, timestamp: int, clock_id: int, sequence: int) -> Tuple[Any, int]:
        """The clock and its full value in nanoseconds; an incremental clock stores only the step since the last packet."""
        key = self._key(clock_id, sequence)
        state = self._incremental.get(key)
        if state is not None:
            state[1] += timestamp
            return key, state[1] * state[0]
        return key, timestamp * self._units.get(key, 1)

    def to_primary(self, key: Any, value: int) -> int | None:
        if key == self.primary:
            return value
        pairs = self._pairs.get((key, self.primary))
        if not pairs:
            return None
        source, target = pairs[max(0, bisect_right(pairs, value, key=lambda pair: pair[0]) - 1)]
        return value - source + target


@dataclass
class _Sequence:
    """State one writer builds up in the trace: names it sent once and refers to by number afterwards."""

    default_clock: int | None = None
    names: Dict[int, str] = field(default_factory=dict)  # InternedData.event_names
    contexts: Dict[int, int] = field(default_factory=dict)  # graphics context -> process id
    specifications: Dict[int, str] = field(default_factory=dict)  # stage or queue name
    standard_stages: Dict[int, int] = field(default_factory=dict)  # stage -> StandardStage, from drivers that classify theirs
    descriptors: Dict[int, Dict[int, CounterSpec]] = field(default_factory=dict)
    queue_list: List[str] = field(default_factory=list)  # the older form: names in one list, referred to by index
    stage_list: List[str] = field(default_factory=list)

    def learn(self, interned: pb.Message) -> None:
        for number, names in ((2, self.names), (24, self.specifications)):
            names.update({pb.integer(item, 1): pb.text(item, 2) for item in pb.messages(interned, number)})
        self.standard_stages.update({pb.integer(item, 1): pb.integer(item, 6) for item in pb.messages(interned, 24) if 6 in item})
        self.contexts.update({pb.integer(item, 1): pb.integer(item, 2) for item in pb.messages(interned, 23)})
        for item in pb.messages(interned, 47):
            self.descriptors[pb.integer(item, 1)] = counter_specs(pb.messages(item, 2)[-1])


def _packets(data: memoryview) -> Iterator[pb.Message]:
    """Trace.packet, with compressed_packets unpacked in place."""
    for number, value in pb.fields(data):
        if number != 1 or isinstance(value, int):
            raise NotPerfetto("the file holds something other than trace packets")
        packet = pb.parse(value)
        if 50 in packet:
            yield from _packets(memoryview(zlib.decompress(pb._bytes(packet[50][-1]))))
        else:
            yield packet


def read(path: Path) -> GpuTrace:
    data = path.read_bytes()
    if not data:
        raise NotPerfetto(f"{path} is empty")
    try:
        return decode(data)
    except (pb.MalformedMessage, zlib.error) as exc:
        raise NotPerfetto(f"{path} is not a readable Perfetto trace: {exc}") from exc


def decode(data: bytes) -> GpuTrace:
    trace, clocks = GpuTrace(), _Clocks()
    sequences: Dict[int, _Sequence] = {}
    # Events wait until all clock snapshots are known: the one that dates an event may come after it.
    counters: List[Tuple[Any, int, pb.Message]] = []
    stages: List[Tuple[Any, int, Dict[str, Any]]] = []
    for packet in _packets(memoryview(data)):
        sequence_id = pb.integer(packet, 10)
        # previous_packet_dropped is also set on the first packet of every sequence, where it says nothing.
        if pb.integer(packet, 42) and sequence_id in sequences and (52 in packet or 53 in packet):
            trace.dropped = True
        if pb.integer(packet, 13) & _INCREMENTAL_STATE_CLEARED or sequence_id not in sequences:
            sequences[sequence_id] = _Sequence()
        sequence = sequences[sequence_id]
        if 59 in packet:
            sequence.default_clock = pb.integer(pb.messages(packet, 59)[-1], 58) or None
        if 12 in packet:
            for interned in pb.messages(packet, 12):
                sequence.learn(interned)
        if 6 in packet:
            clocks.snapshot(pb.messages(packet, 6)[-1], sequence_id)
        if 63 in packet:
            log = pb.messages(packet, 63)[-1]
            trace.messages.append(": ".join(part for part in (pb.text(log, 2), pb.text(log, 3)) if part))
        clock_id = pb.integer(packet, 58) or sequence.default_clock or clocks.primary
        when = clocks.absolute(pb.integer(packet, 8), clock_id, sequence_id) if 8 in packet else (None, 0)
        if 52 in packet:
            event = pb.messages(packet, 52)[-1]
            for descriptor in pb.messages(event, 1):
                trace.counters.update(counter_specs(descriptor))
            trace.counters.update(sequence.descriptors.get(pb.integer(event, 4), {}))
            if 2 in event:
                counters.append((*when, event))
        if 53 in packet:
            event = pb.messages(packet, 53)[-1]
            for specification in pb.messages(event, 7):
                _learn_specification(sequence, specification)
            if 2 in event:
                stages.append((*when, _stage(event, sequence)))
    for clock, value, event in counters:
        timestamp = clocks.to_primary(clock, value)
        if timestamp is None:
            trace.undated += 1
            continue
        for counter in pb.messages(event, 2):
            reading = pb.double(counter[3][-1]) if 3 in counter else float(pb.signed(pb.integer(counter, 2)))
            trace.samples.append(CounterSample(timestamp, pb.integer(event, 3), pb.integer(counter, 1), reading))
    for clock, value, stage in stages:
        timestamp = clocks.to_primary(clock, value)
        if timestamp is None:
            trace.undated += 1
        else:
            trace.stages.append(RenderStage(start_ns=timestamp, **stage))
    trace.samples.sort(key=lambda sample: sample.timestamp_ns)
    trace.stages.sort(key=lambda stage: stage.start_ns)
    return trace


def _learn_specification(sequence: _Sequence, specification: pb.Message) -> None:
    for number, names in ((2, sequence.queue_list), (3, sequence.stage_list)):
        listed = [pb.text(item, 1) for item in pb.messages(specification, number)]
        if listed:
            names[:] = listed
    for context in pb.messages(specification, 1):
        sequence.contexts[pb.integer(context, 1)] = pb.integer(context, 2)


def _named(event: pb.Message, interned: int, indexed: int, names: Mapping[int, str], listed: List[str]) -> str:
    if interned in event:
        return names.get(pb.integer(event, interned), "")
    index = pb.integer(event, indexed)
    return listed[index] if indexed in event and 0 <= index < len(listed) else ""


def _stage(event: pb.Message, sequence: _Sequence) -> Dict[str, Any]:
    """GpuRenderStageEvent, with every reference resolved while the writer's names are current."""
    context = pb.integer(event, 5)
    standard = sequence.standard_stages.get(pb.integer(event, 14))
    return {
        "duration_ns": pb.integer(event, 2), "queue": _named(event, 13, 3, sequence.specifications, sequence.queue_list),
        "stage": _named(event, 14, 4, sequence.specifications, sequence.stage_list),
        "name": pb.text(event, 17) or sequence.names.get(pb.integer(event, 20), ""), "gpu_id": pb.integer(event, 11),
        "render_pass": pb.integer(event, 9), "render_pass_instance": pb.integer(event, 16), "submission_id": pb.integer(event, 10),
        "process_id": sequence.contexts.get(context, 0),
        "nested": 23 in event if standard is None else standard == _STANDARD_STAGE_CUSTOM, "extra": {pb.text(item, 1): pb.text(item, 2) for item in pb.messages(event, 6)}}
