"""The probe's report may be handed on, so nothing in it may name this machine, its user or the project."""
from __future__ import annotations

import argparse
import getpass
import importlib.util
import socket
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("probe_native_tools", ROOT / "scripts" / "probe_native_tools.py")
probe = importlib.util.module_from_spec(spec)
spec.loader.exec_module(probe)


def test_names_of_the_machine_the_user_and_the_project_are_replaced(monkeypatch, tmp_path):
    monkeypatch.setattr(getpass, "getuser", lambda: "alice")
    monkeypatch.setattr(socket, "gethostname", lambda: "ALICE-PC.lan")
    capture = tmp_path / "SecretGame" / "boss_fight.rdc"
    args = argparse.Namespace(package="com.studio.secret", capture=str(capture), gputrace=None, streamline_configuration=None, output=tmp_path / "probe")
    redactor = probe.Redactor(probe.private_names(args, ["android:R5CT1"]))
    said = {"path": str(capture), "log": f"alice@studio.com ran {capture.parent}/other.txt on alice-pc for com.studio.secret:remote via R5CT1",
            f"{capture}": ["boss_fight 12", 3.5, None], "id": "9f86d081-884c-7d65-9a2f-eaa0c55ad015", "mac": "00:1A:2b:3c:4D:5e", "tool": "malice"}
    shown = redactor.value(said)
    assert shown == {"path": "<capture>", "log": "<email> ran <capture-dir>/other.txt on <host> for <package>:remote via <device-0>",
                     "<capture>": ["<capture> 12", 3.5, None], "id": "<uuid>", "mac": "<mac>", "tool": "malice"}


def test_a_windows_path_is_found_however_it_is_written():
    redactor = probe.Redactor({"C:\\Users\\alice": "<home>"})
    assert redactor.text(r'C:\Users\alice\a.txt "c:\\users\\alice\\a.txt" C:/Users/alice/b') == r'<home>\a.txt "<home>\\a.txt" <home>/b'
