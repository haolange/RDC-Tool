"""Replay a capture in a loop, in a process of its own, as the application an external profiler observes.

Run as ``python -m gpu_tool.native.renderdoc.replay_workload <capture>``. Each
iteration replays the whole frame and presents once, so a profiler sees frames.
When the RenderDoc build supports it, every event is wrapped in an ``EID:<n>``
debug label, which ties what the profiler records back to the capture.

Under a profiler neither stdout nor the exit status reaches whoever started the
workload, so its state is written to ``--status-file``.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Iterator, List, Sequence

from gpu_tool.io_utils import atomic_write_json
from gpu_tool.native.renderdoc.gpus import Gpu, read_gpus, replay_options
from gpu_tool.native.renderdoc.library import bootstrap_renderdoc_runtime
from gpu_tool.native.renderdoc.native_values import native_value
from gpu_tool.platform.present_window import PresentWindow, PresentWindowUnavailable, open_present_window
from gpu_tool.runtime_paths import child_python_argv

_WHOLE_FRAME = 10_000_000  # RenderDoc's own replay loop asks for this event to replay everything.
_WINDOW_SIZE = (1280, 720)
_STATUS_INTERVAL_S = 1.0
_EVENT_LABELS = "Replay_EventIDLabels"


@dataclass
class WorkloadStatus:
    state: str = "starting"  # starting | replaying | finished | failed
    frames: int = 0
    replaying_s: float = 0.0
    presents: bool = False
    event_labels: bool = False
    api: str = ""
    vendor: str = ""
    error: str = ""


def read_status(status_file: Path) -> WorkloadStatus:
    """What the workload last wrote; without a file it never got to run."""
    if not status_file.exists():
        return WorkloadStatus(state="failed", error="the replay process never started")
    return WorkloadStatus(**json.loads(status_file.read_text(encoding="utf-8")))


def workload_argv(capture: Path, status_file: Path, *, duration_s: float, gpu: Gpu | None = None) -> List[str]:
    """The command that runs this workload; start it with ``runtime_paths.child_python_env``."""
    selected = [] if gpu is None else ["--gpu", gpu.vendor, f"{gpu.pci_device_id:#x}", gpu.driver]
    return child_python_argv(__name__, str(capture), "--status-file", str(status_file), "--duration-s", f"{duration_s:g}", *selected)


def _enable_event_labels(rd: Any) -> bool:
    setting = rd.SetConfigSetting(_EVENT_LABELS)
    if setting is None:
        return False
    setting.data.basic.b = True
    return True


def _windowing(rd: Any) -> tuple[Any, PresentWindow | None]:
    """A real window where there is a desktop. Without one the replay still runs, but presents nothing."""
    try:
        window = open_present_window("GPU Tool replay", *_WINDOW_SIZE)
    except PresentWindowUnavailable:
        return rd.CreateHeadlessWindowingData(*_WINDOW_SIZE), None
    if window.system == "win32":
        return rd.CreateWin32WindowingData(window.window), window
    return rd.CreateXlibWindowingData(window.display, window.window), window


def _checked(result: Any, step: str) -> None:
    if not result.OK():
        raise RuntimeError(f"{step} failed: {result.Message()}")


def _last_actions(actions: Sequence[Any]) -> Iterator[Any]:
    for action in reversed(actions):
        yield from _last_actions(action.children)
        yield action


def _shown_texture(rd: Any, controller: Any) -> Any:
    """What the frame presented, or else the last output it drew to."""
    nothing = drawn = rd.ResourceId.Null()
    for action in _last_actions(controller.GetRootActions()):
        if action.flags & rd.ActionFlags.Present and action.copyDestination != nothing:
            return action.copyDestination
        if drawn == nothing:
            drawn = action.outputs[0]
    return drawn


def _choose_gpu(rd: Any, capture: Any, wanted: List[str] | None) -> Gpu | None:
    if wanted is None:
        return None
    vendor, pci_device_id, driver = wanted[0], int(wanted[1], 16), wanted[2]
    for gpu in read_gpus(rd, capture):
        if (gpu.vendor, gpu.pci_device_id, gpu.driver) == (vendor, pci_device_id, driver):
            return gpu
    raise RuntimeError(f"This host has no {vendor} GPU {pci_device_id:#x} with driver {driver!r}")


def _replay(rd: Any, controller: Any, duration_s: float, status: WorkloadStatus, status_file: Path) -> None:
    windowing, window = _windowing(rd)
    output = controller.CreateOutput(windowing, rd.ReplayOutputType.Texture)
    try:
        display = rd.TextureDisplay()
        display.resourceId = _shown_texture(rd, controller)
        output.SetTextureDisplay(display)
        status.state, status.presents = "replaying", window is not None
        started = reported = time.monotonic()
        atomic_write_json(status_file, asdict(status))
        while status.replaying_s < duration_s and (window is None or window.open()):
            controller.SetFrameEvent(_WHOLE_FRAME, True)
            output.Display()
            _checked(controller.GetFatalErrorStatus(), "Replay")
            status.frames += 1
            now = time.monotonic()
            status.replaying_s = now - started
            if now - reported >= _STATUS_INTERVAL_S:
                reported = now
                atomic_write_json(status_file, asdict(status))
    finally:
        output.Shutdown()
        if window is not None:
            window.close()


def run(rd: Any, args: argparse.Namespace, status: WorkloadStatus) -> None:
    rd.InitialiseReplay(rd.GlobalEnvironment(), [])
    try:
        status.event_labels = _enable_event_labels(rd)
        capture = rd.OpenCaptureFile()
        try:
            _checked(capture.OpenFile(str(args.capture), "", None), f"Opening {args.capture}")
            result, controller = capture.OpenCapture(replay_options(rd, _choose_gpu(rd, capture, args.gpu)), None)
            _checked(result, "Starting the replay")
            try:
                properties = controller.GetAPIProperties()
                status.api, status.vendor = str(native_value(properties.pipelineType)), str(native_value(properties.vendor)).lower()
                _replay(rd, controller, args.duration_s, status, args.status_file)
            finally:
                controller.Shutdown()
        finally:
            capture.Shutdown()
    finally:
        rd.ShutdownReplay()


def main(argv: List[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Replay a capture in a loop for an external profiler")
    parser.add_argument("capture", type=Path)
    parser.add_argument("--status-file", type=Path, required=True)
    parser.add_argument("--duration-s", type=float, required=True, help="How long to replay")
    parser.add_argument("--gpu", nargs=3, metavar=("VENDOR", "PCI_ID", "DRIVER"), help="Replay on this GPU instead of RenderDoc's choice")
    args = parser.parse_args(argv)
    status = WorkloadStatus()
    atomic_write_json(args.status_file, asdict(status))
    try:
        report = bootstrap_renderdoc_runtime(probe_import=True)
        if not report.import_ok:
            raise RuntimeError(f"RenderDoc could not be loaded: {report.import_error}")
        import renderdoc as rd  # type: ignore[import-not-found]

        run(rd, args, status)
        status.state = "finished"
    except Exception as exc:  # The status file is the only place a profiler lets this be seen.
        status.state, status.error = "failed", str(exc)
        print(f"replay workload failed: {exc}", file=sys.stderr)
    atomic_write_json(args.status_file, asdict(status))
    return 0 if status.state == "finished" else 1


if __name__ == "__main__":
    raise SystemExit(main())
