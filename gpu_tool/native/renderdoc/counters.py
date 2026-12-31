"""RenderDoc's GPU counters as the library reports them: which ones a replay offers and what they measured."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Any, Dict, List, Sequence, Tuple

from gpu_tool import native_calls
from gpu_tool.errors import CoreError

EVENT_DURATION = 1
FRAME_DURATION = 16
SAMPLES_PASSED = 7

# GPUCounter reserves an id range per provider; the ranges are part of RenderDoc's public API.
_PROVIDER_RANGES = (
    (1_000_000, "gpuperfapi"),
    (2_000_000, "intel_metrics"),
    (3_000_000, "nvperf"),
    (4_000_000, "vk_khr_performance_query"),
    (5_000_000, "arm_hwcpipe"),
)
# CounterUnit and CompType, by value: the binding prints them as names on some hosts and numbers on others.
_UNITS = ("absolute", "seconds", "percentage", "ratio", "bytes", "cycles", "hertz", "volt", "celsius")
_SECONDS = "seconds"
_TYPELESS, _FLOAT, _UINT = 0, 1, 4
_VALUE_MEMBERS = {(_FLOAT, 4): "f", (_FLOAT, 8): "d", (_UINT, 4): "u32", (_UINT, 8): "u64"}
# Undefined for a draw that did no matching work, for example a hit rate without accesses.
_UNDEFINED_ALLOWED = frozenset({"percentage", "ratio"})


@dataclass(frozen=True)
class Counter:
    """One counter of the open replay. `handle` is what the binding takes, `counter_id` its number."""

    handle: Any
    counter_id: int
    name: str
    category: str
    description: str
    unit: str
    value_type: Tuple[int, int]
    uuid: str

    @property
    def provider(self) -> str:
        """The driver interface the value comes from."""
        for first, name in reversed(_PROVIDER_RANGES):
            if self.counter_id >= first:
                return name
        if self.counter_id in (EVENT_DURATION, FRAME_DURATION):
            return "gpu_timestamp"
        return "occlusion_query" if self.counter_id == SAMPLES_PASSED else "pipeline_statistics"


@dataclass(frozen=True)
class CounterCatalog:
    """The counters of a replay, and why a provider that recognised the GPU could not offer its own."""

    counters: Tuple[Counter, ...]
    provider_errors: Dict[str, str]

    def by_id(self) -> Dict[int, Counter]:
        return {counter.counter_id: counter for counter in self.counters}


def _plain_text(markup: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", markup)).strip()


async def list_counters(controller: Any) -> CounterCatalog:
    counters: List[Counter] = []
    errors: Dict[str, str] = {}
    try:
        for handle in await native_calls.offload(controller.EnumerateCounters):
            description = await native_calls.offload(controller.DescribeCounter, handle)
            unit = int(description.unit)
            counter = Counter(
                handle=handle, counter_id=int(handle), name=str(description.name), category=str(description.category),
                description=_plain_text(str(description.description)), unit=_UNITS[unit] if unit < len(_UNITS) else f"unit_{unit}",
                value_type=(int(description.resultType), int(description.resultByteWidth)),
                uuid="-".join(f"{int(word):08x}" for word in description.uuid.words))
            if counter.value_type[0] == _TYPELESS:
                # RenderDoc reports an unusable vendor library as a counter that has a message for a name.
                errors[counter.provider] = counter.name.removeprefix("ERROR: ")
            else:
                counters.append(counter)
    except Exception as exc:
        raise CoreError(code="counter_enumeration_failed", message=f"RenderDoc could not list the GPU counters: {exc}",
                        category="runtime") from exc
    return CounterCatalog(tuple(counters), errors)


def _value(result: Any, counter: Counter) -> float | None:
    member = _VALUE_MEMBERS.get(counter.value_type)
    if member is None:
        raise ValueError(f"unsupported result type and width {counter.value_type}")
    value = float(getattr(result.value, member))
    if math.isfinite(value):
        return value
    if counter.unit in _UNDEFINED_ALLOWED:
        return None
    raise ValueError("the driver returned a non-finite value")


async def sample_events(controller: Any, counters: Sequence[Counter], *, samples: int, warmup: int,
                        ) -> Dict[int, Dict[int, List[float | None]]]:
    """Counter id -> event id -> one value per kept sample. Each sample replays the whole frame."""
    by_id = {counter.counter_id: counter for counter in counters}
    measured: Dict[int, Dict[int, List[float | None]]] = {counter_id: {} for counter_id in by_id}
    for index in range(warmup + samples):
        try:
            rows = await native_calls.offload(controller.FetchCounters, [counter.handle for counter in counters])
            values = {(int(row.counter), int(row.eventId)): _value(row, by_id[int(row.counter)]) for row in rows}
        except Exception as exc:
            raise CoreError(code="metric_sample_failed", message=f"GPU counter sample {index + 1} failed: {exc}",
                            category="runtime", details={"counter_ids": sorted(by_id), "sample": index + 1}) from exc
        if index < warmup:
            continue
        for (counter_id, event_id), value in values.items():
            measured[counter_id].setdefault(event_id, []).append(value)
    uneven = sorted({event_id for events in measured.values() for event_id, values in events.items() if len(values) != samples})
    if uneven:
        raise CoreError(code="metric_sample_failed", message="The driver measured different events in different samples",
                        category="runtime", details={"counter_ids": sorted(by_id), "event_ids": uneven[:16]})
    return measured


_FRAME_CAPABILITY = {"capability": "whole_replay_gpu_timestamp", "source": "renderdoc_runtime",
                     "counter": "FrameGPUDuration", "scope": "single_queue_complete_replay"}


def _frame_timing_unavailable(reason: str, message: str, hint: str) -> CoreError:
    return CoreError(code="frame_timing_unavailable", message=message, category="capability", details={
        **_FRAME_CAPABILITY, "reason": reason,
        "recovery_hint": f"{hint}; no event-duration or CPU-time fallback is available."})


def _frame_sample_failed(reason: str, message: str) -> CoreError:
    return CoreError(code="frame_timing_sample_failed", message=message, category="runtime", details={
        **_FRAME_CAPABILITY, "reason": reason,
        "recovery_hint": "Use a replay where the native whole-replay timestamp query returns a complete sample; "
                         "no timing fallback is available."})


async def measure_frame(controller: Any, rd: Any, *, samples: int, warmup: int) -> Tuple[Counter, List[float]]:
    """GPU time of whole replays, from RenderDoc's own frame counter; never the sum of event durations."""
    if getattr(rd.GPUCounter, "FrameGPUDuration", None) is None:
        raise _frame_timing_unavailable("counter_missing_from_runtime_enum",
                                        "Native runtime does not expose the FrameGPUDuration counter",
                                        "Use a matching RenderDoc runtime that exposes FrameGPUDuration")
    counter = (await list_counters(controller)).by_id().get(FRAME_DURATION)
    if counter is None:
        raise _frame_timing_unavailable("counter_not_enumerated",
                                        "FrameGPUDuration is not available for the current replay configuration",
                                        "Use a replay configuration that enumerates FrameGPUDuration")
    if counter.unit != _SECONDS or counter.value_type != (_FLOAT, 8):
        raise _frame_sample_failed("unexpected_counter_format", "FrameGPUDuration is not a duration in seconds")
    values = []
    for _ in range(warmup + samples):
        try:
            rows = list(await native_calls.offload(controller.FetchCounters, [counter.handle]))
        except Exception as exc:
            raise _frame_sample_failed("counter_fetch_failed", "Native FrameGPUDuration counter fetch failed") from exc
        if len(rows) != 1 or int(rows[0].counter) != FRAME_DURATION or int(rows[0].eventId) != 0:
            raise _frame_sample_failed("incomplete_counter_sample", "Native FrameGPUDuration query returned an incomplete sample")
        value = float(rows[0].value.d)
        if not math.isfinite(value) or value <= 0:
            raise _frame_sample_failed("invalid_timestamp", "FrameGPUDuration is not a positive finite duration")
        values.append(value)
    return counter, values[warmup:]
