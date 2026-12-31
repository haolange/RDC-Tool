import asyncio
from types import SimpleNamespace as NS

import pytest

from gpu_tool.errors import CoreError
from gpu_tool.native.renderdoc import counters

SECONDS, PERCENTAGE = 1, 2
FLOAT, UINT = 1, 4
RD = NS(GPUCounter=NS(FrameGPUDuration=16))


def describe(name, unit=SECONDS, kind=FLOAT, width=8, category="Built-in", description="<b>GPU</b> time"):
    return NS(name=name, unit=unit, resultType=kind, resultByteWidth=width, category=category, description=description,
              uuid=NS(words=(1, 2, 3, 4)))


def row(counter, event_id, **value):
    return NS(counter=counter, eventId=event_id, value=NS(**value))


class Controller:
    """Hands out one prepared list of rows per fetch."""

    def __init__(self, offered, fetches=()):
        self.offered, self.fetches = offered, iter(fetches)

    def EnumerateCounters(self):
        return list(self.offered)

    def DescribeCounter(self, counter):
        return self.offered[counter]

    def FetchCounters(self, requested):
        rows = next(self.fetches)
        if isinstance(rows, Exception):
            raise rows
        return rows


def listed(controller):
    return asyncio.run(counters.list_counters(controller))


def sampled(controller, **options):
    return asyncio.run(counters.sample_events(controller, listed(controller).counters, **{"samples": 1, "warmup": 0, **options}))


def framed(controller, rd=RD, **options):
    return asyncio.run(counters.measure_frame(controller, rd, **{"samples": 1, "warmup": 0, **options}))


def test_a_counter_names_its_provider_and_an_unusable_library_is_reported_beside_the_counters():
    catalog = listed(Controller({
        1: describe("GPU Duration"), 7: describe("Samples Passed", 0, UINT), 8: describe("VS Invocations", 0, UINT),
        1_000_001: describe("Wavefronts", 0), 3_000_000: describe("ERROR: Could not find Nsight Perf SDK library", kind=0),
        4_000_002: describe("EU Active", PERCENTAGE)}))

    assert {counter.counter_id: counter.provider for counter in catalog.counters} == {
        1: "gpu_timestamp", 7: "occlusion_query", 8: "pipeline_statistics", 1_000_001: "gpuperfapi",
        4_000_002: "vk_khr_performance_query"}
    assert catalog.provider_errors == {"nvperf": "Could not find Nsight Perf SDK library"}
    assert (catalog.by_id()[1].unit, catalog.by_id()[1].description) == ("seconds", "GPU time")


def test_samples_keep_native_values_per_event_and_drop_only_the_warmup():
    offered = {1: describe("GPU Duration"), 8: describe("VS Invocations", 0, UINT)}
    fetches = [[row(1, 11, d=value), row(8, 11, u64=36)] for value in (0.5, 0.002, 0.003)]
    assert sampled(Controller(offered, fetches), samples=2, warmup=1) == {1: {11: [0.002, 0.003]}, 8: {11: [36.0, 36.0]}}


def test_a_rate_without_accesses_is_undefined_but_a_duration_must_be_finite():
    nan = float("nan")
    assert sampled(Controller({9: describe("Hit rate", PERCENTAGE)}, [[row(9, 4, d=nan)]])) == {9: {4: [None]}}
    with pytest.raises(CoreError, match="non-finite"):
        sampled(Controller({1: describe("GPU Duration")}, [[row(1, 4, d=nan)]]))


@pytest.mark.parametrize("fetches", [
    [OSError("driver rejected the query")],
    [[row(1, 4, d=1.0)], [row(1, 5, d=1.0)]],
], ids=["fetch fails", "events differ between samples"])
def test_a_failed_or_uneven_measurement_is_an_error_not_an_empty_result(fetches):
    with pytest.raises(CoreError) as failed:
        sampled(Controller({1: describe("GPU Duration")}, fetches), samples=len(fetches))
    assert (failed.value.code, failed.value.category) == ("metric_sample_failed", "runtime")


def frame_controller(*values):
    return Controller({16: describe("Frame GPU Duration")}, [[row(16, 0, d=value)] for value in values])


def test_frame_samples_are_whole_replays_in_seconds():
    counter, values = framed(frame_controller(0.03, 0.002, 0.004), samples=2, warmup=1)
    assert (counter.counter_id, values) == (16, [0.002, 0.004])


@pytest.mark.parametrize("value", [0, -1, float("nan"), float("inf")])
def test_an_invalid_frame_timestamp_is_not_a_sample(value):
    with pytest.raises(CoreError) as failed:
        framed(frame_controller(value))
    assert (failed.value.code, failed.value.details["reason"]) == ("frame_timing_sample_failed", "invalid_timestamp")


@pytest.mark.parametrize("rd, offered, reason", [
    (NS(GPUCounter=NS()), {16: describe("Frame GPU Duration")}, "counter_missing_from_runtime_enum"),
    (RD, {1: describe("GPU Duration")}, "counter_not_enumerated"),
])
def test_missing_frame_timing_is_a_capability_error_without_a_substitute(rd, offered, reason):
    with pytest.raises(CoreError) as unavailable:
        framed(Controller(offered), rd)
    assert (unavailable.value.code, unavailable.value.category) == ("frame_timing_unavailable", "capability")
    assert unavailable.value.details["reason"] == reason
    assert "no event-duration or CPU-time fallback" in unavailable.value.details["recovery_hint"]


@pytest.mark.parametrize("fetched, reason", [
    (RuntimeError("driver private detail"), "counter_fetch_failed"), ([], "incomplete_counter_sample")])
def test_a_frame_sample_that_cannot_be_read_is_a_runtime_error(fetched, reason):
    with pytest.raises(CoreError) as failed:
        framed(Controller({16: describe("Frame GPU Duration")}, [fetched]))
    assert (failed.value.code, failed.value.category, failed.value.details["reason"]) == ("frame_timing_sample_failed", "runtime", reason)
    assert "driver private detail" not in f"{failed.value} {failed.value.details}"
