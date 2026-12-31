from __future__ import annotations

import asyncio

import pytest

from gpu_tool import cli
from gpu_tool.runtime_catalog import validate_operation_arguments


@pytest.mark.parametrize("command", ["diff", "assert"])
@pytest.mark.parametrize("with_output", [False, True])
def test_image_facades_omit_only_missing_output_path(command, with_output, tmp_path, monkeypatch, capsys) -> None:
    output = tmp_path / "diff.png"
    arguments = [command, "image", "--image-a", str(tmp_path / "a.png"), "--image-b", str(tmp_path / "b.png")]
    if with_output:
        arguments.extend(["--out", str(output)])
    args = cli._build_parser().parse_args(arguments)
    calls = []

    def invoke(operation, params, **kwargs):
        validate_operation_arguments(operation, params)
        calls.append((operation, params))
        return {"ok": True, "data": {"metrics": {"mse": 0.1, "max_abs": 0.2, "psnr": 20}}}

    monkeypatch.setattr(cli, "_daemon_exec", invoke)
    handler = cli._cmd_diff_image if command == "diff" else cli._cmd_assert_image
    assert asyncio.run(handler(args)) == cli.EXIT_OK
    assert calls[0][0] == "artifact.diff_images"
    assert ("output_path" in calls[0][1]) is with_output
    if with_output:
        assert calls[0][1]["output_path"] == str(output.resolve())
    assert capsys.readouterr().out
