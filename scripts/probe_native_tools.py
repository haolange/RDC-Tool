"""Record what the vendors' tools on this machine really say, with private names removed.

Run it with the installation under test, on the machine that has the hardware:

    bin/gpu-tool run scripts/probe_native_tools.py --output probe [--capture frame.rdc] [--package com.game] [--gputrace a.gputrace]

``probe/report.json`` holds every answer, including failures; the folders beside it hold each tool's
help and the head of every table or text it wrote, small enough to become test fixtures.
"""

from __future__ import annotations

import argparse
import getpass
import json
import re
import socket
import sys
import time
from pathlib import Path
from typing import Any

from gpu_tool import sdk
from gpu_tool.core import exported_tables
from gpu_tool.platform import host
from gpu_tool.runtime_paths import tools_root

# What each program is asked about itself. Only options its vendor documents, or a plain --help.
HELP = {
    "ngfx": (["--help"], ["--help-all"], ["--activity=GPU Trace Profiler", "--help"]),
    "ngfx-capture": (["--help"],), "ngfx-replay": (["--help"],),
    "gpucapture": (["--help"],), "gpudebug": (["--help"],), "metalperftrace": (["--help"], ["collect", "--help"], ["overview", "--help"]),
    "streamline-cli": (["-version"], ["-report", "-h"]), "adb": (["version"],),
}
TABLE_ROWS = 20
TEXT_LIMIT = 256 * 1024
_ALWAYS_PRIVATE = (
    (re.compile(r"\b[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}\b"), "<uuid>"),
    (re.compile(r"\b(?:[0-9a-fA-F]{2}[:-]){5}[0-9a-fA-F]{2}\b"), "<mac>"),
    (re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.-]+\b"), "<email>"),
)


class Redactor:
    """Replaces this machine's and its devices' names; short names only where they stand alone."""

    def __init__(self, names: dict[str, str]) -> None:
        found = {}
        for text, label in names.items():
            # A path is written with either separator, and doubled where a tool prints it as JSON.
            for spelling in {text, text.replace("\\", "/"), text.replace("\\", "\\\\")}:
                if len(spelling) > 2:
                    found[spelling] = label
        self._names = sorted(found.items(), key=lambda item: -len(item[0]))  # A directory before what it contains.

    def text(self, value: str) -> str:
        for pattern, label in _ALWAYS_PRIVATE:  # First: an address must go whole, not only its user name.
            value = pattern.sub(label, value)
        for name, label in self._names:
            value = re.sub(rf"(?<!\w){re.escape(name)}(?!\w)", lambda _, label=label: label, value, flags=re.IGNORECASE)
        return value

    def value(self, value: Any) -> Any:
        if isinstance(value, str):
            return self.text(value)
        if isinstance(value, dict):
            return {self.text(str(key)): self.value(item) for key, item in value.items()}
        if isinstance(value, (list, tuple)):
            return [self.value(item) for item in value]
        return value


class Probe:
    def __init__(self, gpu: sdk.GpuTool, output: Path, redactor: Redactor) -> None:
        self.gpu, self.output, self.redactor = gpu, output, redactor
        self.answers: list[dict[str, Any]] = []

    def ask(self, operation: str, **arguments: Any) -> dict[str, Any] | None:
        """One operation's answer; a failure is an answer too."""
        started = time.monotonic()
        entry: dict[str, Any] = {"operation": operation, "arguments": arguments}
        try:
            entry["data"] = data = self.gpu.call(operation, **arguments)
        except sdk.OperationError as exc:
            entry["error"] = {"code": exc.code, "category": exc.category, "message": exc.message, "details": exc.details}
            data = None
        entry["seconds"] = round(time.monotonic() - started, 2)
        self.answers.append(entry)
        print(f"{'ok  ' if data is not None else 'fail'} {operation} {json.dumps(arguments, ensure_ascii=False)[:120]}", file=sys.stderr)
        return data

    def keep(self, name: str, text: str) -> None:
        path = self.output / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(self.redactor.text(text[:TEXT_LIMIT]), encoding="utf-8")

    def keep_tables(self, folder: str, data: dict[str, Any] | None) -> None:
        """The first rows of every table the tool exported, in the encoding-independent form GPU Tool read."""
        for listed in (data or {}).get("tables", []):
            table = exported_tables.read(Path(listed["path"]))
            if table is not None:
                rows = [table.columns, *table.rows[:TABLE_ROWS]]
                self.keep(f"{folder}/{listed['table']}.tsv", "\n".join("\t".join(row) for row in rows) + "\n")

    def keep_help(self, tool: str) -> None:
        for index, arguments in enumerate(HELP.get(tool, ())):
            answer = self.ask("native.run", tool=tool, arguments=arguments, timeout_s=60)
            shown = answer or self.answers[-1]["error"]["details"]
            self.keep(f"{tool}/help-{index}.txt", "\n".join(str(shown.get(stream, "")) for stream in ("stdout", "stderr")))

    def nvidia(self, capture: str) -> None:
        opened = self.ask("capture.open_file", file_path=capture)
        replay = opened and self.ask("capture.open_replay", capture_file_id=opened["capture_file_id"])
        if not replay:
            return
        session = {"session_id": replay["session_id"]}
        try:
            self.ask("device.get_capabilities", **session)
            self.ask("metric.list", **session)
            self.keep_tables("nsight", self.ask("nvidia.collect_gpu_trace", **session))
            trace = self.ask("trace.collect", source="nsight", **session)
            if trace:
                for group in trace["groupings"]:
                    self.ask("trace.query", trace_id=trace["trace_id"], group_by=group, limit=TABLE_ROWS)
        finally:
            self.ask("capture.close_replay", **session)
            self.ask("capture.close_file", capture_file_id=opened["capture_file_id"])

    def android(self, device_id: str, args: argparse.Namespace) -> None:
        self.ask("device.get_capabilities", device_id=device_id)
        self.ask("android.list_gpu_data_sources", device_id=device_id)
        self.ask("metric.list", device_id=device_id)
        trace = self.ask("trace.collect", device_id=device_id, duration_s=2)
        if trace:
            for group in trace["groupings"]:
                self.ask("trace.query", trace_id=trace["trace_id"], group_by=group, limit=TABLE_ROWS)
        if args.package and args.streamline_configuration:
            capture = self.ask("arm.collect_streamline", device_id=device_id, package=args.package,
                               configuration_path=args.streamline_configuration)
            if capture:
                self.keep_tables("streamline", self.ask("arm.report_streamline", capture_path=capture["capture_path"]))

    def apple(self, gputrace: str | None) -> None:
        self.ask("apple.collect_performance", last="5m")
        if gputrace:
            answer = self.ask("apple.inspect_gputrace", trace_path=gputrace, commands=["help", "info", "list"])
            self.keep("gpudebug/session.txt", (answer or {}).get("output", ""))


def private_names(args: argparse.Namespace, android: list[str]) -> dict[str, str]:
    names = {str(tools_root()): "<gpu-tool>", str(Path.home()): "<home>", getpass.getuser(): "<user>",
             socket.gethostname(): "<host>", socket.gethostname().split(".")[0]: "<host>", args.package or "": "<package>"}
    for given, label in ((args.capture, "capture"), (args.gputrace, "gputrace"), (args.streamline_configuration, "configuration"),
                         (args.output, "output")):
        if given:
            path = Path(given).resolve()
            names |= {str(path): f"<{label}>", str(path.parent): f"<{label}-dir>", path.stem: f"<{label}>"}
    return names | {device.removeprefix("android:"): f"<device-{index}>" for index, device in enumerate(android)}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--output", required=True, type=Path, help="a new or empty directory")
    parser.add_argument("--capture", help="a .rdc this machine can replay, for the NVIDIA and counter probes")
    parser.add_argument("--package", help="an installed Android package Streamline may profile")
    parser.add_argument("--streamline-configuration", help="the configuration.xml Streamline should use")
    parser.add_argument("--gputrace", help="a .gputrace recorded on this Mac")
    args = parser.parse_args()
    output = args.output.resolve()
    if output.exists() and any(output.iterdir()):
        parser.error(f"--output must be new or empty: {output}")
    output.mkdir(parents=True, exist_ok=True)

    with sdk.connect() as gpu:
        probe = Probe(gpu, output, Redactor({}))
        devices = probe.ask("device.list") or {"devices": []}
        android = [item["device_id"] for item in devices["devices"] if item["device_id"].startswith("android:")]
        probe.redactor = Redactor(private_names(args, android))
        for tool in (probe.ask("native.list_tools") or {"tools": []})["tools"]:
            if tool["available"]:
                probe.keep_help(tool["tool"])
        if args.capture:
            probe.nvidia(str(Path(args.capture).resolve()))
        for device_id in android:
            probe.android(device_id, args)
        if host.host_target().startswith("darwin"):
            probe.apple(args.gputrace and str(Path(args.gputrace).resolve()))
        report = {"host": {"target": host.host_target(), "system_version": host.system_version()}, "answers": probe.answers}
        (output / "report.json").write_text(json.dumps(probe.redactor.value(report), ensure_ascii=False, indent=1), encoding="utf-8")
    failed = sum("error" in item for item in probe.answers)
    print(json.dumps({"output": str(output), "answers": len(probe.answers), "failed": failed}))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
