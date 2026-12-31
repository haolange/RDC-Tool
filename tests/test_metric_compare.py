import asyncio
import copy

import pytest

from gpu_tool.backends.operations import metric
from gpu_tool.computation.measurement import student_t

DURATION = {"metric_id": "renderdoc:1", "name": "GPU Duration", "unit": "seconds", "source": "gpu_timestamp"}


def measured(events=None, *, frame=None, capture="aa", **conditions):
    base = {"backend": "renderdoc", "device": {"vendor": "nvidia", "name": "RTX", "pci_device_id": "2b85", "driver": "1"}, "api": "Vulkan",
            "workload": {"kind": "renderdoc_replay", "remote": False, "capture_sha256": capture, "replacement_ids": []},
            "warmup": 1, "clock_state": "unknown", **conditions}
    if frame is not None:
        records = [{"metric": DURATION, "scope": "frame", "method": "whole_replay_timestamps", "passes": 1, "samples": frame}]
    else:
        records = [{"metric": DURATION, "scope": "event", "method": "per_event_replay", "passes": 1,
                    "events": [{"event_id": event_id, "samples": samples} for event_id, samples in events.items()]}]
    return {"conditions": base, "measurements": records}


def compare(baseline, candidate, **options):
    return asyncio.run(metric.dispatch("compare", {"baseline": baseline, "candidate": candidate, **options}))


def data(outcome):
    assert outcome.ok, outcome
    return outcome.data


@pytest.mark.parametrize("degrees, expected", [(1, 12.706), (4, 2.776), (30, 2.042)])
def test_interval_width_follows_students_t(degrees, expected):
    assert student_t(degrees) == pytest.approx(expected, abs=5e-4)


@pytest.mark.parametrize("candidate, verdict", [
    ([0.80, 0.81, 0.79], "lower"), ([1.20, 1.21, 1.19], "higher"), ([1.00, 1.02, 0.99], "within_noise"), ([0.80], "undetermined")])
def test_a_change_counts_only_when_its_interval_leaves_zero(candidate, verdict):
    comparison = data(compare(measured(frame=[1.00, 1.01, 0.99]), measured(frame=candidate)))["comparisons"][0]
    assert comparison["verdict"] == verdict


def test_a_gain_smaller_than_the_drift_of_the_restored_baseline_is_noise():
    before, after = measured(frame=[1.00, 1.01, 0.99]), measured(frame=[0.90, 0.91, 0.89])
    assert data(compare(before, after))["comparisons"][0]["verdict"] == "lower"
    comparison = data(compare(before, after, restored=measured(frame=[0.88, 0.89, 0.87])))["comparisons"][0]
    assert (comparison["verdict"], round(comparison["drift"], 6)) == ("within_noise", -0.12)


def test_different_conditions_are_refused_and_unread_ones_are_named():
    other = measured(frame=[1.0, 1.0], device={"vendor": "nvidia", "name": "RTX", "pci_device_id": "2b85", "driver": "2"}, warmup=0)
    refused = compare(measured(frame=[1.0, 1.0]), other)
    assert (refused.code, refused.category) == ("measurement_conditions_differ", "validation")
    assert {item["condition"] for item in refused.details["differences"]} == {"device.driver", "warmup"}
    assert data(compare(measured(frame=[1.0, 1.1]), measured(frame=[1.0, 1.1])))["unverified_conditions"] == ["clock_state"]


def test_replaced_shaders_are_the_tested_change_and_do_not_block_the_comparison():
    changed = measured(frame=[0.50, 0.51, 0.49])
    changed["conditions"]["workload"]["replacement_ids"] = ["patch"]
    result = data(compare(measured(frame=[1.00, 1.01, 0.99]), changed))
    assert result["comparisons"][0]["verdict"] == "lower"
    assert result["workloads"]["candidate"]["replacement_ids"] == ["patch"]


def test_events_are_ranked_by_change_and_their_total_is_compared():
    before = measured({10: [1.0, 1.1], 20: [5.0, 5.0], 30: [2.0, 2.0]})
    after = measured({10: [1.0, 1.1], 20: [3.0, 3.0], 40: [9.0, 9.0]})
    comparison = data(compare(before, after))["comparisons"][0]
    assert [row["event_id"] for row in comparison["events"]] == [20, 10]
    assert comparison["unmatched_events"] == {"baseline": 1, "candidate": 1}
    assert comparison["total"]["difference"] == pytest.approx(-2.0)


def test_a_list_cut_to_its_most_expensive_events_is_not_compared():
    before, after = measured({10: [5.0, 5.0], 20: [4.0, 4.0]}), measured({10: [5.0, 5.0], 30: [4.5, 4.5]})
    for side in (before, after):
        side["measurements"][0]["summary"] = {"measured_events": 3}
    refused = compare(before, after)
    assert (refused.code, refused.category) == ("validation_error", "validation") and "at least 3" in refused.message


def test_events_of_two_captures_need_an_explicit_pairing():
    before, after = measured({10: [1.0, 1.0]}), measured({19: [2.0, 2.0]}, capture="bb")
    refused = compare(before, after)
    assert (refused.code, refused.category) == ("event_pairs_required", "validation")
    row = data(compare(before, after, event_pairs=[{"baseline_event_id": 10, "candidate_event_id": 19}]))["comparisons"][0]["events"][0]
    assert (row["event_id"], row["candidate_event_id"], row["difference"]) == (10, 19, 1.0)


def test_metrics_only_one_side_measured_are_listed():
    before = measured(frame=[1.0, 1.1])
    extra = copy.deepcopy(before["measurements"][0])
    extra["metric"] = {**DURATION, "name": "Samples Passed", "source": "occlusion_query", "unit": "absolute"}
    before["measurements"].append(extra)
    assert data(compare(before, measured(frame=[1.0, 1.1])))["metrics_not_in_every_set"] == ["Samples Passed"]
