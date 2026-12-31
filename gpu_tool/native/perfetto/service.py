"""The tracing service on an Android device: which GPU data it offers, and recording it. Works without root."""

from __future__ import annotations

import uuid
from contextlib import closing
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, Sequence

from gpu_tool.errors import CoreError
from gpu_tool.host import program
from gpu_tool.native.android.adb import Device
from gpu_tool.native.perfetto import protobuf as pb
from gpu_tool.native.perfetto.gpu_trace import CounterSpec, counter_specs

# The only directory both adb's shell user and the tracing service may use.
_DEVICE_DIRECTORY = "/data/misc/perfetto-traces"
COUNTERS, RENDER_STAGES = "gpu.counters", "gpu.renderstages"
# Room for what the GPU driver emits between two writes into the file; the service overwrites the oldest beyond that.
_BUFFER_KB = 64 * 1024
# How long the service may take to write the file after the recording ended.
FINISH_GRACE_S = 60.0


@dataclass(frozen=True)
class GpuDataSources:
    """GPU data sources by the name the driver registered them under; drivers append their GPU's name, as in gpu.counters.adreno."""

    counters: Dict[str, Dict[int, CounterSpec]] = field(default_factory=dict)
    render_stages: Sequence[str] = ()
    others: Sequence[str] = ()

    def counter_specs(self) -> Dict[int, CounterSpec]:
        return {counter_id: spec for specs in self.counters.values() for counter_id, spec in specs.items()}


def _is(name: str, source: str) -> bool:
    return name == source or name.startswith(source + ".")


def gpu_data_sources(device: Device) -> GpuDataSources:
    """TracingServiceState: what the driver registered. An empty result means that this driver offers nothing to trace."""
    state = pb.parse(memoryview(device.shell("perfetto", "--query-raw", timeout=30.0)))
    counters: Dict[str, Dict[int, CounterSpec]] = {}
    stages, others = [], []
    for source in pb.messages(state, 2):
        descriptor = pb.messages(source, 1)[-1] if 1 in source else {}
        name = pb.text(descriptor, 1)
        if _is(name, COUNTERS):
            specs = counters.setdefault(name, {})
            for described in pb.messages(descriptor, 5):
                specs.update(counter_specs(described))
        elif _is(name, RENDER_STAGES):
            stages.append(name)
        elif name.startswith(("gpu.", "vulkan.")):
            others.append(name)
    return GpuDataSources(counters, sorted(set(stages)), sorted(set(others)))


def gpu_config(sources: GpuDataSources, counter_ids: Sequence[int], *, duration_s: float, period_us: int, per_draw: bool) -> str:
    """A trace config in protobuf text format, as ``perfetto --txt`` reads it."""
    lines = [f"buffers {{ size_kb: {_BUFFER_KB} fill_policy: RING_BUFFER }}", f"duration_ms: {round(duration_s * 1000)}",
             # Long recordings go to the file as they come instead of filling the buffer.
             "write_into_file: true", "file_write_period_ms: 500", "flush_period_ms: 500"]
    if counter_ids:
        chosen = " ".join(f"counter_ids: {counter_id}" for counter_id in counter_ids)
        for name in sources.counters:
            lines.append(f'data_sources {{ config {{ name: "{name}" gpu_counter_config {{ counter_period_ns: {period_us * 1000} {chosen} }} }} }}')
    # A device whose perfetto predates the option rejects the config, so it is named only when it is wanted.
    options = " gpu_renderstages_config { drawcall_stages: true }" if per_draw else ""
    lines += [f'data_sources {{ config {{ name: "{name}"{options} }} }}' for name in sources.render_stages]
    return "\n".join(lines) + "\n"


class Recording:
    """One recording on the device. It ends by itself once the duration in its config has passed.

    ``close`` removes the file on the device, and ends the recording when it is
    still going.
    """

    def __init__(self, device: Device, config: str, *, output_dir: Path, timeout_s: float) -> None:
        self._device = device
        self._remote = f"{_DEVICE_DIRECTORY}/gpu-tool-{uuid.uuid4().hex[:12]}.pftrace"
        self.config_path = output_dir / "config.pbtx"
        self.config_path.write_text(config, encoding="utf-8", newline="\n")
        self._program = program.Program(
            device.shell_command("perfetto", "--txt", "-c", "-", "-o", self._remote), name="perfetto", output_dir=output_dir,
            timeout_s=timeout_s, stdin_path=self.config_path)

    def close(self) -> None:
        self._program.stop()
        self._device.shell("rm", "-f", self._remote)

    def running(self) -> bool:
        return self._program.running()

    def finish(self, local: Path) -> Path:
        """Wait for the end and fetch the trace."""
        result = self._program.wait()
        if result.exit_code != 0:
            raise CoreError(code="perfetto_failed", category="runtime", details=self._program.output_details(),
                            message=f"perfetto on {self._device.serial} exited with status {result.exit_code}; "
                                    "its messages are in details.stderr_tail")
        self._device.pull(self._remote, local)
        return local


def record(device: Device, config: str, *, output_dir: Path, timeout_s: float) -> Path:
    """Record whatever the config asks for."""
    with closing(Recording(device, config, output_dir=output_dir, timeout_s=timeout_s)) as recording:
        return recording.finish(output_dir / "trace.pftrace")

