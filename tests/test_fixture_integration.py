"""Real replay of the committed captures through an installation's own launcher.

Opt in with --fixture-integration (and --fixture-root for another installation,
such as a local candidate). Once enabled, an installation that cannot replay
locally is a failure, never a skip.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import uuid
from pathlib import Path

import pytest

from conftest import TEST_ROOT
from gpu_tool.platform import host as platform_host
from gpu_tool.platform import process
from gpu_tool.runtime_paths import host_layout

pytestmark = pytest.mark.fixture_integration
FIXTURES = Path(__file__).resolve().parent / "fixtures"
# Each committed capture names the device class that can replay it (a capture replays only on a driver
# compatible with the one that recorded it); the host chooses which classes it has with --fixture-devices.
MANIFEST = json.loads((FIXTURES / "fixtures.json").read_text(encoding="utf-8"))["fixtures"]


class Installation:
    def __init__(self, root: Path, state: Path) -> None:
        self.root, self.state = root, state
        catalog = json.loads((root / "spec" / "tool_catalog.json").read_text(encoding="utf-8"))
        self.returns = {tool["name"]: tool["returns_raw"] for tool in catalog["tools"]}

    def run(self, *args: str, timeout: int = 600) -> dict:
        env = {**os.environ, "GPU_TOOL_INTERMEDIATE_ROOT": str(self.state)}
        completed = subprocess.run([*process.launcher_argv(str(self.root / host_layout().launcher)), *args],
                                   cwd=self.state, env=env, capture_output=True, text=True, encoding="utf-8",
                                   errors="replace", timeout=timeout, check=False)
        start, end = completed.stdout.find("{"), completed.stdout.rfind("}")
        assert start >= 0, f"no JSON from {args}: exit={completed.returncode}\n{completed.stdout}{completed.stderr}"
        return json.loads(completed.stdout[start:end + 1])

    def call(self, context: str, operation: str, **arguments: object) -> dict:
        payload = self.run("--daemon-context", context, "call", operation, "--args-json", json.dumps(arguments))
        if payload["ok"]:
            documented = set(re.findall(r"\w+", self.returns[operation], re.ASCII))
            assert not set(payload["data"]) - documented, f"{operation}: returns_raw leaves out fields of data"
        return payload


@pytest.fixture(scope="module")
def installation(request: pytest.FixtureRequest) -> Installation:
    if not request.config.getoption("--fixture-integration"):
        pytest.skip("fixture integration is opt-in: pass --fixture-integration [--fixture-root <installation>]")
    state = TEST_ROOT / "fixture-integration" / uuid.uuid4().hex[:12]
    state.mkdir(parents=True)
    found = Installation(Path(request.config.getoption("--fixture-root")).resolve(), state)
    doctor = found.run("--json", "doctor", timeout=180)
    details = doctor.get("data") or (doctor.get("error") or {}).get("details") or {}
    renderdoc = details.get("renderdoc") or {}
    target = platform_host.host_target()
    usable = ((details.get("python") or {}).get("bundled_python_ok") is True
              and renderdoc.get("layout_ok") is True
              and (renderdoc.get("native_build") or {}).get("targets", {}).get(target) == "verified"
              and (renderdoc.get("loaded_runtime") or {}).get("status") != "mismatch")
    if not usable:
        pytest.fail(f"{found.root} cannot replay locally on {target}: {json.dumps(details)[:4000]}")
    return found


def _capability_or_ok(payload: dict) -> None:
    """A software driver may lack a capability; that must surface as a declared capability error, never a crash."""
    assert payload["ok"] or (payload.get("error") or {}).get("category") == "capability", json.dumps(payload)[:2000]


@pytest.mark.parametrize("fixture", MANIFEST, ids=[entry["name"] for entry in MANIFEST])
def test_capture_replays_and_observes_through_the_launcher(
    installation: Installation, fixture: dict, request: pytest.FixtureRequest,
) -> None:
    devices = {item.strip() for item in request.config.getoption("--fixture-devices").split(",") if item.strip()}
    if fixture["device"] not in devices:
        pytest.skip(f"{fixture['name']} needs a {fixture['device']} device; this host replays {sorted(devices)}")
    capture = fixture["name"]
    context = f"fixture-{Path(capture).stem}-{uuid.uuid4().hex[:8]}"
    try:
        opened = installation.run("--daemon-context", context, "capture", "open", "--file", str(FIXTURES / capture),
                                  "--frame-index", "0")
        assert opened["ok"], json.dumps(opened)[:4000]
        session_id = opened["data"]["session_id"]
        tree = installation.call(context, "event.get_action_tree", session_id=session_id)
        assert tree["ok"] and tree["data"], json.dumps(tree)[:2000]
        _capability_or_ok(installation.call(context, "pipeline.get_state", session_id=session_id))
        image = installation.state / f"{context}.png"
        observed = installation.call(context, "session.observe", out_path=str(image))
        _capability_or_ok(observed)
        if observed["ok"]:
            assert image.read_bytes()[:8] == b"\x89PNG\r\n\x1a\n"
        closed = installation.call(context, "capture.close_replay", session_id=session_id)
        assert closed["ok"], json.dumps(closed)[:2000]
    finally:
        installation.run("--daemon-context", context, "context", "clear", timeout=120)
        installation.run("--daemon-context", context, "daemon", "stop", timeout=120)


def test_one_worker_opens_and_closes_its_last_replay_again_and_again(
    installation: Installation, request: pytest.FixtureRequest,
) -> None:
    if "software-vulkan" not in request.config.getoption("--fixture-devices"):
        pytest.skip("the multi-pass sample was recorded on a software Vulkan device")
    context = f"fixture-reopen-{uuid.uuid4().hex[:8]}"
    workers = set()
    try:
        for _ in range(3):
            opened = installation.run("--daemon-context", context, "capture", "open", "--file",
                                      str(FIXTURES / "multipass_good.rdc"), "--frame-index", "0")
            assert opened["ok"], json.dumps(opened)[:4000]
            closed = installation.call(context, "capture.close_replay", session_id=opened["data"]["session_id"])
            assert closed["ok"], json.dumps(closed)[:2000]
            workers.add(closed["meta"]["process_identity"]["worker"]["pid"])
        assert len(workers) == 1
    finally:
        installation.run("--daemon-context", context, "context", "clear", timeout=120)
        installation.run("--daemon-context", context, "daemon", "stop", timeout=120)


class Replays:
    """Captures of the multi-pass sample open side by side in one context."""

    def __init__(self, installation: Installation, context: str) -> None:
        self._installation, self._context = installation, context
        self._captures: dict[str, str] = {}
        self.expected = json.loads((FIXTURES / "multipass" / "expected.json").read_text(encoding="utf-8"))

    def call(self, operation: str, **arguments: object) -> dict:
        return self._installation.call(self._context, operation, **arguments)

    def ok(self, operation: str, **arguments: object) -> dict:
        payload = self.call(operation, **arguments)
        assert payload["ok"], json.dumps(payload)[:4000]
        return payload["data"]

    def open(self, variant: str) -> str:
        capture = self.ok("capture.open_file", file_path=str(FIXTURES / f"multipass_{variant}.rdc"))["capture_file_id"]
        session_id = self.ok("capture.open_replay", capture_file_id=capture)["session_id"]
        self._captures[session_id] = capture
        return session_id

    def close(self, session_id: str) -> None:
        self.ok("capture.close_replay", session_id=session_id)
        self.ok("capture.close_file", capture_file_id=self._captures.pop(session_id))

    def event(self, session_id: str) -> int:
        return self.ok("event.get_active", session_id=session_id)["active_event_id"]


@pytest.fixture(scope="module")
def replays(installation: Installation, request: pytest.FixtureRequest):
    if "software-vulkan" not in request.config.getoption("--fixture-devices"):
        pytest.skip("the multi-pass sample was recorded on a software Vulkan device")
    context = f"frame-analysis-{uuid.uuid4().hex[:8]}"
    try:
        yield Replays(installation, context)
    finally:
        installation.run("--daemon-context", context, "context", "clear", timeout=120)
        installation.run("--daemon-context", context, "daemon", "stop", timeout=120)


@pytest.fixture(scope="module")
def good(replays: Replays) -> str:
    return replays.open("good")


def test_passes_match_the_sample_source(replays: Replays, good: str) -> None:
    before = replays.event(good)
    passes = replays.ok("event.list_passes", session_id=good, limit=1000)["passes"]
    kinds = {"copy": "transfer"}  # the sample's own word for them
    assert [(item["name"], item["kind"], item["counts"].get("draw", 0), item["counts"].get("dispatch", 0)) for item in passes] == [
        (item["name"], kinds.get(item["kind"], item["kind"]), item["draws"], item["dispatches"]) for item in replays.expected["passes"]]
    assert replays.event(good) == before


def _dependencies(versions: list[dict]) -> list[tuple]:
    return [(item["version"], item["producer"] and item["producer"]["pass_name"],
             {consumer["pass_name"] for consumer in item["consumers"]}) for item in versions]


def test_resource_versions_match_the_sample_source(replays: Replays, good: str) -> None:
    before = replays.event(good)
    graph = replays.ok("graph.get_render_graph", session_id=good, limit=1000)
    assert graph["unresolved_accesses"] == 0
    ids = {item["name"]: item["resource_id"] for item in graph["resources"]}
    ids |= {item["name"]: item["resource_id"] for item in replays.ok("graph.get_resource_versions", session_id=good)["lifetimes"]}

    def expected(versions: list[dict]) -> list[tuple]:
        return [(item["version"], item["writer"] if item["version"] else None, set(item["readers"])) for item in versions]

    checked = 0
    for name, resource in replays.expected["resources"].items():
        if name not in ids:
            assert all(item["version"] == 0 for item in resource["versions"]), name
            continue
        if resource.get("mips"):
            found = replays.ok("graph.get_resource_versions", session_id=good, resource_id=ids[name], granularity="subresource")
            assert found["accesses_covering_all_subresources_by_default"] == 0
            assert [_dependencies(item["versions"]) for item in found["subresources"]] == [
                expected(item["versions"]) for item in resource["mips"]], name
        else:
            found = replays.ok("graph.get_resource_versions", session_id=good, resource_id=ids[name])
            assert _dependencies(found["versions"]) == expected(resource["versions"]), name
        checked += 1
    assert checked >= 11 and replays.event(good) == before


@pytest.mark.parametrize("variant", ["good", "wrong_texture", "nan", "wrong_blend", "redundant_pass", "overdraw", "no_labels"])
def test_a_comparison_points_at_the_injected_difference_and_nothing_else(replays: Replays, good: str, variant: str) -> None:
    other = replays.open(variant)
    try:
        before = replays.event(good), replays.event(other)
        diff = replays.ok("graph.diff_captures", session_id=good, other_session_id=other)
        assert (replays.event(good), replays.event(other)) == before
    finally:
        replays.close(other)
    found = {(item["pass"]["name"], item["kind"], item["subject"]) for item in diff["differences"]}
    assert diff["coverage"]["states_compared"] == diff["coverage"]["with_state"] == 17
    assert found == {
        "wrong_texture": {("GBuffer", "state", "bindings.ps.SRV.0.1[0].resource")},
        "nan": {("Lighting", "shader", "cs")},
        "wrong_blend": {("Transparent", "state", f"blend.targets[0].{name}") for name in ("src_color", "dst_color", "src_alpha", "dst_alpha")},
        "overdraw": {("LightCull", "shader", "cs"), ("Transparent", "count", "vertices_and_instances"), ("Transparent", "shader", "ps")},
    }.get(variant, set())
    assert [item["name"] for item in diff["passes"]["only_right"]] == (["DebugBlur"] if variant == "redundant_pass" else [])
    assert diff["identical"] is (variant == "good")
    if variant == "wrong_texture":
        assert (diff["differences"][0]["left"], diff["differences"][0]["right"]) == ("tex_cube_a", "tex_ground")
        assert [item["name"] for item in diff["resources"]["only_left"]] == ["tex_cube_a"]


def test_provenance_of_a_bad_pixel_reaches_the_pass_that_made_it(replays: Replays) -> None:
    session_id = replays.open("nan")
    before = replays.event(session_id)
    try:
        lifetimes = replays.ok("graph.get_resource_versions", session_id=session_id)["lifetimes"]
        output = next(item["resource_id"] for item in lifetimes if item["name"] == "ldr_output")
        trace = replays.ok("graph.trace_provenance", session_id=session_id, resource_id=output, pixel={"x": 200, "y": 174})
        assert replays.event(session_id) == before
        fingerprints = replays.ok("shader.get_fingerprint", session_id=session_id, event_id=46)["shaders"]
        copied = replays.ok("shader.get_fingerprint", session_id=session_id, event_id=133)["shaders"]
    finally:
        replays.close(session_id)
    producers = {node["node"]: node["producer"] and node["producer"]["pass_name"] for node in trace["nodes"]}
    assert trace["pixel_writer_events"] == [128] and producers[trace["root"]] == "Composite"
    assert "Lighting" in producers.values() and "Shadow" in producers.values()
    assert {item["reason"] for item in trace["frontier"]} == {"before_frame"}
    assert copied == {} and set(fingerprints) == {"cs"} and fingerprints["cs"]["language"] == "spirv" and not fingerprints["cs"]["unavailable"]


def test_the_replay_runs_on_the_requested_gpu_and_reports_what_it_offers(replays: Replays) -> None:
    listed = replays.ok("device.list")["devices"]
    software = next(item for item in listed if item["vendor"] == "software")
    capture = replays.ok("capture.open_file", file_path=str(FIXTURES / "multipass_good.rdc"))["capture_file_id"]
    session_id = replays.ok("capture.open_replay", capture_file_id=capture)["session_id"]
    try:
        reported = replays.ok("device.get_capabilities", session_id=session_id)
        same = replays.ok("capture.open_replay", capture_file_id=capture, options={"device_id": software["device_id"]})
        other = replays.call("capture.open_replay", capture_file_id=capture, options={"device_id": "host:nvidia:2b85"})
        both = replays.call("capture.open_replay", capture_file_id=capture, options={"device_id": software["device_id"], "remote_id": "r"})
    finally:
        replays.ok("capture.close_replay", session_id=session_id)
        replays.ok("capture.close_file", capture_file_id=capture)
    assert reported["device"]["name"] == software["name"]
    assert same["session_id"] == session_id and same["reused_session"]
    assert (other["error"]["code"], both["error"]["code"]) == ("replay_device_conflict", "validation_error")
    states = {item["name"]: item["state"] for item in reported["capabilities"]}
    assert states["event_timing"] == states["frame_timing"] == states["pipeline_statistics"] == "available"
    assert states["hardware_counters"] == "unsupported"


def test_a_shader_experiment_is_measured_and_undone(replays: Replays, good: str) -> None:
    lighting = {"session_id": good, "event_id": 46, "stage": "cs"}
    source = replays.call("shader.get_disassembly", **lighting, target="SPIR-V ASM")
    if not source["ok"] and source["error"]["code"] == "host_tool_unavailable":
        pytest.skip("this installation has no SPIR-V tools; set GPU_TOOL_SPIRV_TOOLS_PATH")
    text = source["data"]["disassembly"]
    size = re.search(r"OpDecorate (%\S+) BuiltIn WorkgroupSize", text)[1]
    narrow = re.sub(rf"({re.escape(size)} = OpConstantComposite \S+) \S+ (\S+) (\S+)", r"\1 \3 \2 \3", text)  # 8x8x1 -> 1x8x1

    def measure() -> dict:
        data = replays.ok("metric.sample", session_id=good, metric_ids=["compute_invocations", "gpu_duration"], samples=2,
                          event_range={"start_event_id": 46, "end_event_id": 46})
        return {"conditions": data["conditions"], "measurements": data["measurements"]}

    before = replays.event(good)
    baseline = measure()
    replacement = replays.ok("shader.edit_and_replace", **lighting, source_text=narrow, source_encoding="spirvasm")["replacement_id"]
    try:
        candidate = measure()
    finally:
        replays.ok("shader.revert_replacement", session_id=good, replacement_id=replacement)
    restored = measure()

    result = replays.ok("metric.compare", baseline=baseline, candidate=candidate, restored=restored)
    invocations = next(item for item in result["comparisons"] if item["metric"]["unified"] == "compute_invocations")["events"][0]
    assert (invocations["baseline"]["mean"], invocations["candidate"]["mean"], invocations["drift"]) == (65536, 8192, 0)
    assert invocations["verdict"] == "lower"
    assert result["workloads"]["candidate"]["replacement_ids"] == [replacement]
    assert replays.event(good) == before


def test_frame_timing_is_a_whole_replay_and_never_a_sum_of_events(replays: Replays, good: str) -> None:
    before = replays.event(good)
    frame = replays.ok("metric.get_frame_timing", session_id=good, samples=2)["measurements"]
    slowest = replays.ok("metric.get_event_durations", session_id=good, max_events=3)["measurements"][0]
    assert [(item["scope"], item["method"], len(item["samples"])) for item in frame] == [("frame", "whole_replay_timestamps", 2)]
    assert all(value > 0 for value in frame[0]["samples"])
    durations = [row["samples"][0] for row in slowest["events"]]
    assert durations == sorted(durations, reverse=True) and len(durations) == 3 < slowest["summary"]["measured_events"]
    assert replays.event(good) == before


_SDK_SCRIPT = """
import json, sys
from gpu_tool import sdk

GLSL = "#version 450\\nlayout(location = 0) out vec4 color;\\nvoid main() { color = vec4(1.0, 0.0, 0.0, 1.0); }\\n"
with sdk.connect() as gpu:
    capture = gpu.capture.open_file(file_path=sys.argv[1])["capture_file_id"]
    session = gpu.capture.open_replay(capture_file_id=capture)["session_id"]
    gpu.event.set_active(session_id=session, event_id=31)
    try:
        with gpu.experiment(session) as experiment:
            status = experiment.replace(stage="ps", event_id=56, source_text=GLSL, source_encoding="glsl",
                                        entry="main", target="ps_6_0")["status"]
            during = len(gpu.shader.list_replacements(session_id=session)["replacements"])
            raise ZeroDivisionError("a measurement that fails")
    except ZeroDivisionError:
        pass
    pixels = lambda: gpu.metric.sample(session_id=session, metric_ids=["pixel_invocations"], samples=2,
                                       event_range={"start_event_id": 56, "end_event_id": 56})
    with gpu.experiment(session, measure=pixels) as measured:
        measured.replace(stage="ps", event_id=56, source_text=GLSL, source_encoding="glsl", entry="main", target="ps_6_0")
        measured.measure()
    compared = measured.comparisons[0]["comparisons"][0]["events"][0]
    print(json.dumps({"status": status, "during": during, "verdict": compared["verdict"], "drift": compared["drift"],
                      "after": gpu.shader.list_replacements(session_id=session)["replacements"],
                      "event": gpu.event.get_active(session_id=session)["active_event_id"]}))
    gpu.capture.close_replay(session_id=session)
    gpu.capture.close_file(capture_file_id=capture)
"""


def test_a_script_run_by_the_launcher_experiments_and_leaves_the_replay_as_it_was(
    installation: Installation, request: pytest.FixtureRequest,
) -> None:
    if "software-vulkan" not in request.config.getoption("--fixture-devices"):
        pytest.skip("the multi-pass sample was recorded on a software Vulkan device")
    context = f"sdk-{uuid.uuid4().hex[:8]}"
    script = installation.state / f"{context}.py"
    script.write_text(_SDK_SCRIPT, encoding="utf-8")
    try:
        result = installation.run("--daemon-context", context, "run", str(script), str(FIXTURES / "multipass_good.rdc"))
        assert result == {"status": "applied", "during": 1, "verdict": "within_noise", "drift": 0.0, "after": [], "event": 31}
    finally:
        installation.run("--daemon-context", context, "context", "clear", timeout=120)
        installation.run("--daemon-context", context, "daemon", "stop", timeout=120)


def test_the_replay_workload_replays_with_event_labels_and_reports_itself(installation: Installation) -> None:
    status_file = installation.state / "workload.json"
    script = installation.state / "workload.py"
    script.write_text(
        "import subprocess, os, sys\nfrom pathlib import Path\n"
        "from gpu_tool.native.renderdoc.replay_workload import workload_argv\nfrom gpu_tool.runtime_paths import child_python_env\n"
        "argv = workload_argv(Path(sys.argv[1]), Path(sys.argv[2]), duration_s=2)\n"
        "print('{\"exit\": %d}' % subprocess.run(argv, env=child_python_env(os.environ), stdout=sys.stderr).returncode)\n", encoding="utf-8")
    finished = installation.run("run", str(script), str(FIXTURES / "multipass_good.rdc"), str(status_file))
    status = json.loads(status_file.read_text(encoding="utf-8"))
    assert finished == {"exit": 0} and status["state"] == "finished", status
    assert status["frames"] > 1 and status["event_labels"] and status["api"] == "Vulkan"


def test_every_trace_source_answers_a_query_in_the_same_shape(replays: Replays, good: str) -> None:
    before = replays.event(good)
    replayed = replays.ok("trace.collect", session_id=good, metric_ids=["pixel_invocations"])
    recorded = replays.ok("trace.load", session_id=good, path=str(FIXTURES / "perfetto" / "labelled.pftrace"))
    assert (replayed["source"], recorded["source"]) == ("renderdoc", "perfetto") and replayed["gaps"] == recorded["gaps"] == []
    answers = {(trace["source"], group): replays.ok("trace.query", trace_id=trace["trace_id"], group_by=group)
               for trace in (replayed, recorded) for group in ("event", "pass")}
    for group in ("event", "pass"):
        rows = {source: {str(row["group"]): row for row in answers[source, group]["rows"]} for source in ("renderdoc", "perfetto")}
        assert set(rows["perfetto"]) - set(rows["renderdoc"]) <= {str({"native_pass": name, "name": name}) for name in ("Resolve", "Game")}
        shared = set(rows["perfetto"]) & set(rows["renderdoc"])
        assert len(shared) == 2  # Events 17 and 39, in the passes Shadow and GBuffer.
        for key in shared:
            assert rows["perfetto"][key].keys() == rows["renderdoc"][key].keys()
            values = [next(iter(rows[source][key]["metrics"].values())) for source in rows]
            assert values[0].keys() == values[1].keys()
    slowest = replays.ok("trace.query", trace_id=replayed["trace_id"], group_by="pass", order_by="duration")["rows"]
    assert [row["duration_s"] for row in slowest] == sorted((row["duration_s"] for row in slowest), reverse=True)
    gbuffer = next(row for row in slowest if row["group"]["name"] == "GBuffer")
    assert next(iter(gbuffer["metrics"].values()))["samples"] == 3
    assert replays.event(good) == before


# What GPU Trace does with the application it is given: start it, wait for it to render, export, end it.
_NGFX = """#!{python}
import json, os, pathlib, shlex, subprocess, sys, time
options = dict(item[2:].partition("=")[::2] for item in sys.argv[1:] if item.startswith("--"))
environment = dict(item.strip().split("=", 1) for item in options["env"].split(";") if item.strip())
output = pathlib.Path(options["output-dir"])
child = subprocess.Popen([options["exe"], *shlex.split(options["args"])], cwd=options["dir"], env={{**os.environ, **environment}})
for _ in range(600):
    status = json.loads((output / "replay.json").read_text()) if (output / "replay.json").exists() else {{}}
    if status.get("frames", 0) > 1 or child.poll() is not None:
        break
    time.sleep(0.05)
(output / "D3DPERF_EVENTS.xls").write_text("Name\\tGPU Duration (us)\\nEID:46\\t250\\nEID:56\\t10\\n")
child.terminate()
child.wait()
"""


@pytest.mark.skipif(sys.platform != "linux", reason="the stand-in for ngfx is an executable script")
def test_nsight_is_given_a_replay_whose_events_it_can_name(installation: Installation, replays: Replays, monkeypatch) -> None:
    ngfx = installation.state / "ngfx"
    ngfx.write_text(_NGFX.format(python=sys.executable), encoding="utf-8")
    ngfx.chmod(0o755)
    monkeypatch.setenv("GPU_TOOL_NGFX_PATH", str(ngfx))
    context = f"nsight-{uuid.uuid4().hex[:8]}"  # Its own daemon, started with the override above.
    own = Replays(installation, context)
    try:
        session_id = own.open("good")
        trace = own.ok("trace.collect", session_id=session_id, source="nsight")
        assert trace["conditions"]["clock_state"] == "base" and trace["labelled_events"] == 2
        rows = own.ok("trace.query", trace_id=trace["trace_id"], group_by="pass", order_by="duration")["rows"]
        assert [(row["group"]["name"], round(row["duration_s"], 9)) for row in rows] == [("Lighting", 0.00025), ("Transparent", 0.00001)]
        native = own.ok("nvidia.collect_gpu_trace", session_id=session_id, frames=2)
        assert native["replay"]["event_labels"] and native["replay"]["frames"] > 1 and native["tables"][0]["row_count"] == 2
    finally:
        installation.run("--daemon-context", context, "context", "clear", timeout=120)
        installation.run("--daemon-context", context, "daemon", "stop", timeout=120)
