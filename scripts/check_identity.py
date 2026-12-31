"""Reject retired product identities outside the few places where the old spelling is a fact.

RDC survives only as the RenderDoc capture format (`.rdc` files and values that hold one) and in
records of past releases. Everything first-party is GPU Tool / GPU Agent, `gpu_tool`, `gpu-tool` and
`<namespace>.<action>`.
"""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# History keeps its original wording; the wiki is generated and refreshed by its owner; binaries are upstream bytes.
EXEMPT = ("CHANGELOG.md", "docs/release-notes.md", ".qoder/", "binaries/", "scripts/check_identity.py")

RETIRED = (
    re.compile(r"rdc[-_ ]?(tool|agent)", re.IGNORECASE),
    re.compile(r"(?<![\w.])rd\.[a-z_]+\.[a-z_]+"),  # `rd` is also `import renderdoc as rd`, whose members are CamelCase
    re.compile(r"rdx-tools|`rdx`|bin/rdx|rdx_install", re.IGNORECASE),
)


def _tracked_files() -> list[str]:
    listing = subprocess.run(["git", "-C", str(ROOT), "ls-files", "--cached", "--others", "--exclude-standard", "-z"],
                             capture_output=True, check=True)
    return [name for name in listing.stdout.decode("utf-8").split("\0") if name]


def find_retired_identities(root: Path, names: list[str]) -> list[str]:
    failures = []
    for name in names:
        if name.startswith(EXEMPT):
            continue
        if any(pattern.search(name) for pattern in RETIRED):
            failures.append(f"{name}: retired identity in path")
        path = root / name
        if not path.is_file():
            continue
        content = path.read_bytes()
        if b"\0" in content[:8192]:
            continue
        for number, line in enumerate(content.decode("utf-8", errors="replace").splitlines(), 1):
            if any(pattern.search(line) for pattern in RETIRED):
                failures.append(f"{name}:{number}: retired identity")
    return failures


def main() -> int:
    failures = find_retired_identities(ROOT, _tracked_files())
    for failure in failures:
        print(failure)
    print(f"[identity] {len(failures)} failures")
    return int(bool(failures))


if __name__ == "__main__":
    raise SystemExit(main())
