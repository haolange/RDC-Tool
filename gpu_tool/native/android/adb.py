"""Android devices through adb: the server's own protocol, commands on a device and file transfer."""

from __future__ import annotations

import ipaddress
import os
import re
import shlex
import socket
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path

from gpu_tool.errors import CoreError
from gpu_tool.native import programs
from gpu_tool.platform import process


@dataclass
class AdbDevice:
    serial: str
    state: str
    detail: str = ""


def server_endpoint() -> tuple[str, int]:
    """The server an adb client without explicit -H/-P/-L talks to. Raises ValueError when it is not a TCP endpoint."""
    spec = os.environ.get("ADB_SERVER_SOCKET")
    if spec is None:
        address = os.environ.get("ANDROID_ADB_SERVER_ADDRESS")
        port = os.environ.get("ANDROID_ADB_SERVER_PORT") or "5037"
        if not re.fullmatch(r"[+]?[0-9]+", port) or not 1 <= int(port) <= 65535:
            raise ValueError("invalid ANDROID_ADB_SERVER_PORT")
        spec = f"tcp:{address}:{port}" if address is not None else f"tcp:{port}"
    if not spec.startswith("tcp:"):
        raise ValueError("only TCP ADB server endpoints are supported")
    address = spec[4:]
    if re.fullmatch(r"[+-]?\d+", address):
        host, port = "localhost", int(address)
    elif address.startswith("["):
        match = re.fullmatch(r"\[([^\[\]]+)\]:(\d+)", address)
        if match is None:
            raise ValueError("invalid bracketed TCP server endpoint")
        host, port = match[1], int(match[2])
        ipaddress.IPv6Address(host)
    elif address.count(":") >= 2:
        # ADB ParseNetAddress treats an unbracketed IPv6 address as a host
        # with the default local-transport port, not a host:port pair.
        ipaddress.IPv6Address(address)
        host, port = address, 5555
    elif ":" in address:
        host, value = address.split(":")
        if not value.isdecimal():
            raise ValueError("invalid TCP server port")
        port = int(value)
    else:
        host, port = address, 5555
    if not host or re.search(r"[\s/\x00\[\]]", host) or not 1 <= port <= 65535:
        raise ValueError("invalid TCP server endpoint")
    return host, port


def query_server(endpoint: tuple[str, int], service: str, timeout: float) -> str:
    """Read a single bounded host-service response, including its full framed payload."""
    deadline = time.monotonic() + timeout

    def remaining() -> float:
        value = deadline - time.monotonic()
        if value <= 0:
            raise TimeoutError("ADB server query deadline exceeded")
        return value

    request = service.encode("ascii")
    with socket.create_connection(endpoint, timeout=remaining()) as connection:
        def read_exact(length: int) -> bytes:
            data = bytearray()
            while len(data) < length:
                connection.settimeout(remaining())
                part = connection.recv(length - len(data))
                if not part:
                    raise OSError("ADB query ended before its complete frame")
                data.extend(part)
            remaining()
            return bytes(data)

        connection.settimeout(remaining())
        connection.sendall(f"{len(request):04x}".encode("ascii") + request)
        status = read_exact(4)
        if status not in (b"OKAY", b"FAIL"):
            raise ValueError("invalid ADB query status")
        header = read_exact(4)
        if re.fullmatch(rb"[0-9a-fA-F]{4}", header) is None:
            raise ValueError("invalid ADB payload length")
        payload = read_exact(int(header, 16)).decode("utf-8")
        if status == b"FAIL":
            raise OSError(f"ADB server rejected query: {payload}")
        return payload


def parse_devices(output: str) -> list[AdbDevice]:
    devices: list[AdbDevice] = []
    for raw_line in str(output or "").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("List of devices attached"):
            continue
        parts = line.split()
        if len(parts) < 2:
            continue
        serial = parts[0].strip()
        state = parts[1].strip()
        detail = " ".join(parts[2:]).strip()
        devices.append(AdbDevice(serial=serial, state=state, detail=detail))
    return devices


def connected_devices(timeout: float = 10.0) -> list[AdbDevice]:
    """What the running adb server knows. Raises OSError without one: looking for devices never starts a server."""
    return parse_devices(query_server(server_endpoint(), "host:devices-l", timeout))


class Device:
    """Commands on one device, as adb's unprivileged ``shell`` user."""

    def __init__(self, serial: str) -> None:
        self.serial = serial
        self._adb = str(programs.locate("adb").path)

    def shell_command(self, *arguments: str) -> list[str]:
        """The host command that runs these arguments, unsplit, on the device. ``-T`` keeps binary output intact."""
        return [self._adb, "-s", self.serial, "shell", "-T", shlex.join(arguments)]

    def shell(self, *arguments: str, timeout: float = 15.0) -> bytes:
        """The raw standard output of a command that has to succeed."""
        return self._run(self.shell_command(*arguments), timeout)

    def properties(self, *names: str) -> dict[str, str]:
        """System properties; one the device does not define is empty."""
        return {name: self.shell("getprop", name).decode("utf-8", "replace").strip() for name in names}

    def pull(self, remote: str, local: Path, *, timeout: float = 300.0) -> None:
        self._run([self._adb, "-s", self.serial, "pull", remote, str(local)], timeout)

    def _run(self, command: list[str], timeout: float) -> bytes:
        try:
            completed = process.run_tool(command, capture_output=True, timeout=timeout, check=False)
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise self._failed(command, str(exc)) from exc
        if completed.returncode != 0:
            raise self._failed(command, (completed.stderr or completed.stdout).decode("utf-8", "replace").strip()[-2000:])
        return completed.stdout

    def _failed(self, command: list[str], reason: str) -> CoreError:
        return CoreError(code="adb_command_failed", category="runtime", message=f"adb failed on {self.serial}: {reason}",
                         details={"device_serial": self.serial, "command": command})
