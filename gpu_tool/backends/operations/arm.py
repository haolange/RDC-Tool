"""arm.* operations: Streamline captures and their reports."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict

from gpu_tool.backends.operations.android import android_device
from gpu_tool.core import envelope, exported_tables
from gpu_tool.core.output_directory import OutputDirectory
from gpu_tool.errors import ValidationError
from gpu_tool.native import streamline
from gpu_tool.native_calls import offload

_DEFAULT_TIMEOUT_S = 300.0


async def dispatch(action: str, args: Dict[str, Any]) -> envelope.Outcome:
    timeout_s = float(args.get("timeout_s", _DEFAULT_TIMEOUT_S))
    if action == "collect_streamline":
        configuration = _existing(args["configuration_path"], "configuration_path")
        output = OutputDirectory.open(args.get("output_dir"), "arm/streamline")
        capture = await offload(
            streamline.capture_android, android_device(args["device_id"]), args["package"], configuration, output.path,
            activity=args.get("activity"), activity_arguments=args.get("activity_arguments"), timeout_s=timeout_s)
        return envelope.success(device_id=args["device_id"], capture_path=str(capture), **output.written())
    if action == "report_streamline":
        capture = _existing(args["capture_path"], "capture_path")
        output = OutputDirectory.open(args.get("output_dir"), "arm/streamline-report")
        await offload(streamline.report, capture, args.get("reports", ["timeline"]), output.path, timeout_s=timeout_s)
        tables = await offload(exported_tables.read_files, output.path, [path for path in output.changed() if exported_tables.is_table(path)])
        return envelope.success(capture_path=str(capture), tables=[table.summary(name) for name, table in tables.items()], **output.written())
    return envelope.failure(f"Unsupported arm action: {action}", code="runtime_error")


def _existing(value: str, name: str) -> Path:
    path = Path(value)
    if not path.is_absolute() or not path.exists():
        raise ValidationError(f"{name} must be the absolute path of something that exists", {name: value})
    return path
