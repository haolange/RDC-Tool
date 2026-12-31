#!/usr/bin/env python3
"""Release gate: source, repository runtime and public CLI checks for this host's package."""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
import zipfile
from pathlib import Path

SCRIPT_ROOT = Path(__file__).resolve().parents[1]
if str(SCRIPT_ROOT) not in sys.path:
    sys.path.insert(0, str(SCRIPT_ROOT))

from gpu_tool.core.catalog import catalog_payload
from gpu_tool.native.renderdoc.runtime_identity import native_manifest_status
from gpu_tool.platform import host as platform_host, process
from gpu_tool.python_runtime import bundled_python_executable, validate_bundled_python_layout
from scripts import package_release as release_packager
from scripts._shared import run_subprocess, write_text
from scripts.generate_tool_reference import generate_tool_reference
from scripts.release_runtime import isolated_release_runtime
from gpu_tool.io_utils import sha256_file
from gpu_tool.runtime_paths import binaries_root, host_layout, renderdoc_unsupported_reason, tools_root


REQUIRED_DIRS = [
    "gpu_tool",
    "bin",
    "cli",
    "spec",
    "docs",
    "tests",
]

REQUIRED_FILES = [
    "pyproject.toml",
    "CHANGELOG.md",
    "THIRD_PARTY_NOTICES.md",
    "docs/gpu-tool-native-agent-playbook.md",
    "docs/tool-reference.md",
]

BASH_SMOKE_LOG = "intermediate/logs/smoke_cli.log"
PUBLIC_COMMAND = "gpu-tool"
BUILD_ONLY_SUFFIXES = {".pdb", ".lib", ".exp", ".ilk", ".h"}
USER_DOCS = [
    "README.md",
    "docs/install.md",
    "docs/quickstart.md",
    "docs/agent-integration.md",
    "docs/configuration.md",
    "docs/troubleshooting.md",
    "docs/public-contract.md",
    "docs/stability.md",
    "docs/release-notes.md",
]
USER_PATH_FORBIDDEN_RULES = (
    re.compile(r"\buv\.lock\b", re.IGNORECASE),
    re.compile(r"\buv\s+sync\b", re.IGNORECASE),
    re.compile(r"python\s+-m\s+venv", re.IGNORECASE),
    re.compile(r"pip\s+install", re.IGNORECASE),
)


def _launcher_env(root: Path | None = None) -> dict[str, str]:
    env = os.environ.copy()
    if root is not None:
        env["PATH"] = str(root / "bin") + os.pathsep + str(env.get("PATH") or "")
        pathext = str(env.get("PATHEXT") or "")
        if ".CMD" not in pathext.upper().split(";"):
            env["PATHEXT"] = pathext + (";" if pathext else "") + ".CMD"
    return env


def _run(cmd: list[str], cwd: Path, *, env: dict[str, str] | None = None) -> tuple[bool, str]:
    code, out, err = run_subprocess(cmd, cwd=cwd, env=env)
    ok = code == 0
    detail = (out or "") + (err or "")
    return ok, detail.strip()


def _run_public_command(args: list[str], cwd: Path) -> tuple[bool, str]:
    return _run([*process.launcher_argv(PUBLIC_COMMAND), *args], cwd, env=_launcher_env(cwd))


def _run_public_command_expect_error(args: list[str], cwd: Path, *, expected_codes: set[str]) -> tuple[bool, str]:
    code, out, err = run_subprocess([*process.launcher_argv(PUBLIC_COMMAND), *args], cwd=cwd, env=_launcher_env(cwd))
    detail = ((out or "") + (err or "")).strip()
    try:
        from scripts._shared import extract_json_payload

        payload = extract_json_payload(detail)
    except Exception:
        payload = {}
    actual_code = str(((payload or {}).get("error") or {}).get("code") or "")
    if code != 0 and actual_code in expected_codes:
        return True, detail
    expected = ", ".join(sorted(expected_codes))
    return False, f"expected non-zero one of `{expected}`, got exit={code} code={actual_code}\n{detail}"


def _run_launcher_file(args: list[str], cwd: Path) -> tuple[bool, str]:
    return _run([*process.launcher_argv(str(cwd / host_layout().launcher)), *args], cwd, env=_launcher_env())


def _check_manifest(root: Path) -> tuple[bool, str]:
    bin_root = root / host_layout().runtime_dir
    manifest_path = bin_root / "manifest.runtime.json"
    if not manifest_path.is_file():
        return False, f"missing manifest: {manifest_path}"
    try:
        payload = json.loads(manifest_path.read_text(encoding="utf-8"))
    except Exception as exc:
        return False, f"invalid manifest json: {exc}"
    files = payload.get("files")
    if not isinstance(files, list):
        return False, "manifest files field is missing or invalid"
    for entry in files:
        if not isinstance(entry, dict):
            return False, "manifest entry is not an object"
        rel = str(entry.get("path") or "").strip()
        size = entry.get("size")
        sha = str(entry.get("sha256") or "").strip().lower()
        if not rel:
            return False, "manifest entry has empty path"
        p = bin_root / rel
        if not rel.startswith("python/") and p.suffix.lower() in BUILD_ONLY_SUFFIXES:
            return False, f"build-only file in runtime manifest: {rel}"
        if not p.is_file():
            return False, f"missing runtime file: {rel}"
        if int(p.stat().st_size) != int(size):
            return False, f"size mismatch for {rel}"
        if sha256_file(p) != sha:
            return False, f"sha256 mismatch for {rel}"
    return True, f"validated {len(files)} runtime files"


def _check_bundled_host_tools() -> tuple[bool, str]:
    from gpu_tool.host_tools import validate_bundled_host_tools
    ok, failures = validate_bundled_host_tools()
    return ok, "; ".join(failures) if failures else "bundled host tools verified"


def _check_paired_native(root: Path) -> tuple[bool, str]:
    unsupported = renderdoc_unsupported_reason()
    if unsupported:
        return True, f"not applicable: {unsupported}"
    status = native_manifest_status(root)
    return status["status"] == "verified", json.dumps(status, ensure_ascii=False)


def _check_bundled_python() -> tuple[bool, str]:
    ok, failures, details = validate_bundled_python_layout()
    if ok:
        bundled = details.get("bundled_python") if isinstance(details.get("bundled_python"), dict) else {}
        return True, f"bundled python ready: {bundled.get('python_version', '')}"
    return False, "; ".join(failures)


def _check_user_docs_no_python_bootstrap(root: Path) -> tuple[bool, str]:
    for rel in USER_DOCS:
        path = root / rel
        if not path.is_file():
            return False, f"missing user doc: {path}"
        text = path.read_text(encoding="utf-8")
        for rule in USER_PATH_FORBIDDEN_RULES:
            match = rule.search(text)
            if match:
                line_no = text[: match.start()].count("\n") + 1
                return False, f"{rel}:{line_no}: matched forbidden user-path text: {match.group(0)}"
    return True, "user docs do not require venv or package-manager bootstrap"


def _check_help_uses_public_command(help_text: str) -> tuple[bool, str]:
    if "usage: gpu-tool" not in help_text:
        return False, "help output does not advertise usage: gpu-tool"
    return True, "help output advertises gpu-tool"


def _check_catalog_public_surface(root: Path) -> tuple[bool, str]:
    catalog_path = root / "spec" / "tool_catalog.json"
    if not catalog_path.is_file():
        return False, f"missing catalog: {catalog_path}"
    try:
        payload = json.loads(catalog_path.read_text(encoding="utf-8"))
    except Exception as exc:
        return False, f"invalid catalog json: {exc}"
    tools = payload.get("tools")
    if not isinstance(tools, list):
        return False, "catalog tools field is missing or invalid"
    names = {str(item.get("name") or "").strip() for item in tools if isinstance(item, dict)}
    declared_count = int(payload.get("tool_count") or len(tools))
    if declared_count != len(tools):
        return False, f"catalog tool_count mismatch: declared={declared_count} actual={len(tools)}"
    expected = catalog_payload()
    expected_names = {str(item.get("name") or "").strip() for item in expected["tools"]}
    if names != expected_names:
        missing = sorted(expected_names - names)
        extra = sorted(names - expected_names)
        return False, f"catalog differs from code-owned definitions: missing={missing[:5]} extra={extra[:5]}"
    if str(payload.get("fingerprint") or "") != str(expected.get("fingerprint") or ""):
        return False, "catalog fingerprint differs from code-owned definitions"
    return True, f"active catalog matches {len(expected_names)} code-owned definitions"


def _check_tool_reference_fresh(root: Path) -> tuple[bool, str]:
    catalog_path = root / "spec" / "tool_catalog.json"
    doc_path = root / "docs" / "tool-reference.md"
    if not catalog_path.is_file():
        return False, f"missing catalog: {catalog_path}"
    if not doc_path.is_file():
        return False, f"missing tool reference: {doc_path}"
    try:
        expected = generate_tool_reference()
        current = doc_path.read_text(encoding="utf-8-sig")
    except Exception as exc:
        return False, f"tool reference freshness check failed: {exc}"
    if current != expected:
        return False, "docs/tool-reference.md is stale; run python scripts/generate_tool_reference.py"
    return True, "docs/tool-reference.md matches code-owned operation definitions"


def _check_reports(root: Path, *, require_smoke_reports: bool) -> tuple[bool, str]:
    log_path = root / BASH_SMOKE_LOG
    if log_path.is_file():
        text = log_path.read_text(encoding="utf-8", errors="replace")
        if "[smoke] PASS" in text:
            return True, "bash CLI smoke log is present and passed"
        if require_smoke_reports:
            return False, f"bash CLI smoke log did not contain [smoke] PASS: {BASH_SMOKE_LOG}"
        return True, "bash CLI smoke log present but not marked passed; smoke evidence is optional unless required"

    if require_smoke_reports:
        return False, f"missing bash CLI smoke log: {BASH_SMOKE_LOG}"

    return True, "bash CLI smoke optional; run bash scripts/smoke_cli.sh before requiring smoke reports"


def _find_release_package(root: Path, raw_package: str) -> Path | None:
    if raw_package:
        candidate = Path(raw_package)
        if not candidate.is_absolute():
            candidate = root / candidate
        return candidate.resolve()
    dist = root / "dist"
    if not dist.is_dir():
        return None
    packages = sorted(dist.glob(f"gpu-tool-*-{platform_host.host_target()}.zip"), key=lambda p: p.stat().st_mtime, reverse=True)
    return packages[0].resolve() if packages else None


def _check_release_package(root: Path, *, raw_package: str, required: bool) -> tuple[bool, str]:
    if not raw_package and not required:
        return (
            True,
            "release package check skipped in source-only gate; pass --release-package or "
            "--require-release-package for GA",
        )
    package_path = _find_release_package(root, raw_package)
    if package_path is None:
        if required:
            return False, f"missing release package under dist/gpu-tool-*-{platform_host.host_target()}.zip"
        return True, "release package check skipped; pass --require-release-package for GA"
    if not package_path.is_file():
        return False, f"release package not found: {package_path}"
    checksums = package_path.parent / "SHA256SUMS"
    if not checksums.is_file():
        return False, f"missing SHA256SUMS next to package: {checksums}"
    checksum_text = checksums.read_text(encoding="utf-8", errors="replace")
    if package_path.name not in checksum_text:
        return False, f"SHA256SUMS does not list {package_path.name}"
    verify_cmd = [
        sys.executable,
        "scripts/verify_release_package.py",
        "--zip",
        str(package_path),
    ]
    ok, detail = _run(verify_cmd, cwd=root)
    if not ok:
        return False, detail
    ok_match, match_detail = _check_package_matches_source(root, package_path)
    if not ok_match:
        return False, match_detail
    return True, f"verified release package: {package_path.name}; {match_detail}"


def _release_source_manifest(root: Path) -> list[dict[str, object]]:
    return [{"path": rel.as_posix(), "size": int(path.stat().st_size), "sha256": sha256_file(path)}
            for path, rel in release_packager.release_inputs(root)]


def _check_package_matches_source(root: Path, package_path: Path) -> tuple[bool, str]:
    try:
        with zipfile.ZipFile(package_path, "r") as archive:
            payload = json.loads(archive.read("gpu-tool/RELEASE_MANIFEST.json").decode("utf-8"))
    except Exception as exc:
        return False, f"release package manifest unreadable: {exc}"

    if payload.get('source_revision') != release_packager._source_revision(root):
        return False, 'release package source_revision does not match clean source HEAD'
    files = payload.get("files")
    if not isinstance(files, list):
        return False, "release package manifest files field is missing or invalid"

    expected = {str(item["path"]): item for item in _release_source_manifest(root)}
    actual: dict[str, dict[str, object]] = {}
    for item in files:
        if not isinstance(item, dict):
            return False, "release package manifest contains a non-object file entry"
        rel = str(item.get("path") or "")
        if not rel:
            return False, "release package manifest contains an empty file path"
        actual[rel] = item

    missing = sorted(set(expected) - set(actual))
    extra = sorted(set(actual) - set(expected))
    if missing or extra:
        return False, (
            "release package is stale relative to source tree; "
            f"missing={missing[:5]} extra={extra[:5]}"
        )

    for rel, exp in expected.items():
        got = actual[rel]
        got_size = got.get("size")
        if got_size is None or int(got_size) != int(exp["size"]) or str(got.get("sha256") or "").lower() != str(exp["sha256"]):
            return False, f"release package is stale relative to source tree: {rel}"

    return True, f"source manifest matched {len(expected)} files"


def _run_gate(argv: list[str] | None = None) -> tuple[list[tuple[str, bool, str]], Path]:
    parser = argparse.ArgumentParser(description="Run release gate checks")
    parser.add_argument("--report", default="intermediate/logs/release_gate_report.md")
    parser.add_argument(
        "--require-smoke-reports",
        action="store_true",
        help="Fail unless the bash CLI smoke log is present and marked passed.",
    )
    parser.add_argument(
        "--require-release-package",
        action="store_true",
        help="Fail unless a verified gpu-tool release package for this host exists.",
    )
    parser.add_argument(
        "--release-package",
        default="",
        help="Explicit release zip path to verify.",
    )
    args = parser.parse_args(argv)

    root = tools_root()
    results: list[tuple[str, bool, str]] = []
    changelog = (root / 'CHANGELOG.md').read_text(encoding='utf-8-sig')
    has_release = f'## {release_packager.TOOL_VERSION}' in changelog
    results.append(('docs:release-changelog', has_release, '' if has_release else 'CHANGELOG missing current version'))

    layout = host_layout()
    binding_dirs = [f"{layout.runtime_dir}/pymodules"] if layout.has_renderdoc else []
    for rel in (*REQUIRED_DIRS, f"{layout.runtime_dir}/python", *binding_dirs):
        p = root / rel
        results.append((f"structure:{rel}", p.is_dir(), "" if p.is_dir() else f"missing {p}"))
    for rel in REQUIRED_FILES:
        p = root / rel
        results.append((f"structure:{rel}", p.is_file(), "" if p.is_file() else f"missing {p}"))

    ok_user_docs, user_docs_detail = _check_user_docs_no_python_bootstrap(root)
    results.append(("docs:no_user_python_bootstrap", ok_user_docs, user_docs_detail))
    ok_catalog_surface, catalog_surface_detail = _check_catalog_public_surface(root)
    results.append(("catalog:public-surface", ok_catalog_surface, catalog_surface_detail))
    ok_tool_ref, tool_ref_detail = _check_tool_reference_fresh(root)
    results.append(("docs:tool-reference-fresh", ok_tool_ref, tool_ref_detail))

    ok_manifest, msg_manifest = _check_manifest(root)
    results.append(("manifest:integrity", ok_manifest, msg_manifest))
    results.append(("manifest:paired-native", *_check_paired_native(root)))
    results.append(("manifest:bundled-host-tools", *_check_bundled_host_tools()))
    ok_bundled_python, bundled_python_detail = _check_bundled_python()
    results.append(("manifest:bundled-python", ok_bundled_python, bundled_python_detail))

    ok_public_help, public_help = _run_public_command(["--help"], cwd=root)
    results.append(("entry:gpu-tool --help", ok_public_help, public_help))
    ok_help_contract, help_contract = _check_help_uses_public_command(public_help)
    results.append(("help:public-command", ok_public_help and ok_help_contract, help_contract))
    ok_public_doctor, public_doctor = _run_public_command(["--json", "doctor"], cwd=root)
    results.append(("entry:gpu-tool --json doctor", ok_public_doctor, public_doctor))
    ok_public_version, public_version = _run_public_command(["--version"], cwd=root)
    results.append(("entry:gpu-tool --version", ok_public_version, public_version))
    ok_public_version_json, public_version_json = _run_public_command(["version", "--json"], cwd=root)
    results.append(("entry:gpu-tool version --json", ok_public_version_json, public_version_json))
    ok_public_tools, public_tools = _run_public_command(["tools", "list", "--json"], cwd=root)
    results.append(("entry:gpu-tool tools list --json", ok_public_tools, public_tools))
    ok_context_status, context_status = _run_public_command(["context", "status", "--json"], cwd=root)
    results.append(("entry:gpu-tool context status --json", ok_context_status, context_status))
    ok_context_list, context_list = _run_public_command(["context", "list", "--json"], cwd=root)
    results.append(("entry:gpu-tool context list --json", ok_context_list, context_list))
    ok_context_update, context_update = _run_public_command(
        ["--daemon-context", "release-gate-context", "context", "update", "--key", "notes", "--value", "release-gate", "--json"],
        cwd=root,
    )
    results.append(("entry:gpu-tool context update --json", ok_context_update, context_update))
    ok_context_clear, context_clear = _run_public_command(
        ["--daemon-context", "release-gate-context", "context", "clear", "--json"],
        cwd=root,
    )
    results.append(("entry:gpu-tool context clear --json", ok_context_clear, context_clear))
    vfs_args = ["vfs", "ls", "--path", "/", "--format", "tsv"]
    ok_vfs_tsv, vfs_tsv = (_run_public_command(vfs_args, cwd=root) if layout.has_renderdoc
                           else _run_public_command_expect_error(vfs_args, cwd=root, expected_codes={"backend_unavailable"}))
    results.append(("entry:gpu-tool vfs ls --format tsv", ok_vfs_tsv, vfs_tsv))
    ok_physical_launcher, physical_launcher = _run_launcher_file(["--json", "doctor"], cwd=root)
    results.append((f"launcher-file:{layout.launcher} --json doctor", ok_physical_launcher, physical_launcher))
    ok_vfs_bad_tsv, vfs_bad_tsv = _run_public_command_expect_error(
        ["vfs", "tree", "--path", "/", "--format", "tsv"],
        cwd=root,
        expected_codes={"projection_not_supported"},
    )
    results.append(("negative:vfs tree tsv projection", ok_vfs_bad_tsv, vfs_bad_tsv))
    ok_call_bad_tsv, call_bad_tsv = _run_public_command_expect_error(
        ["call", "session.get_context", "--format", "tsv"],
        cwd=root,
        expected_codes={"tabular_projection_missing"},
    )
    results.append(("negative:call context tsv projection", ok_call_bad_tsv, call_bad_tsv))
    ok_diff_no_session, diff_no_session = _run_public_command_expect_error(
        ["--daemon-context", "release-gate-empty", "diff", "pipeline", "--event-a", "1", "--event-b", "2"],
        cwd=root,
        expected_codes={"session_required"},
    )
    results.append(("negative:diff pipeline no session", ok_diff_no_session, diff_no_session))
    ok_assert_no_session, assert_no_session = _run_public_command_expect_error(
        ["--daemon-context", "release-gate-empty", "assert", "pipeline", "--event-a", "1", "--event-b", "2"],
        cwd=root,
        expected_codes={"session_required"},
    )
    results.append(("negative:assert pipeline no session", ok_assert_no_session, assert_no_session))
    ok_cli_help, cli_help = _run([sys.executable, "cli/run_cli.py", "--help"], cwd=root)
    results.append(("entry:dev-python cli/run_cli.py --help", ok_cli_help, cli_help))
    bundled_python = bundled_python_executable()
    if bundled_python is None:
        ok_cli_doctor, cli_doctor = False, f"bundled interpreter missing under {binaries_root()}"
    else:
        ok_cli_doctor, cli_doctor = _run([str(bundled_python), "-s", "cli/run_cli.py", "--json", "doctor"], cwd=root)
    results.append(("entry:bundled-python cli/run_cli.py --json doctor", ok_cli_doctor, cli_doctor))
    ok_catalog, catalog_detail = _run([sys.executable, "spec/validate_catalog.py"], cwd=root)
    results.append(("spec:catalog-validation", ok_catalog, catalog_detail))
    ok_md_health, md_health = _run([sys.executable, "scripts/check_markdown_health.py"], cwd=root)
    results.append(("docs:markdown-health", ok_md_health, md_health))

    ok_reports, report_detail = _check_reports(root, require_smoke_reports=bool(args.require_smoke_reports))
    results.append(("reports:smoke-suite", ok_reports, report_detail))
    ok_package, package_detail = _check_release_package(
        root,
        raw_package=str(args.release_package or ""),
        required=bool(args.require_release_package),
    )
    results.append(("release:package", ok_package, package_detail))

    report_path = (root / args.report).resolve()
    return results, report_path


def _write_report(results: list[tuple[str, bool, str]], report_path: Path) -> int:
    ok_all = all(item[1] for item in results)
    lines = ["# Release Gate Report", ""]
    for name, ok, detail in results:
        lines.append(f"- {'PASS' if ok else 'FAIL'} `{name}`")
        if detail:
            lines.append(f"  - {detail.strip()[:5000]}")
    lines.append("")
    lines.append(f"Overall: {'PASS' if ok_all else 'FAIL'}")
    write_text(report_path, "\n".join(lines) + "\n")

    print(f"[gate] report: {report_path}")
    print(f"[gate] overall: {'PASS' if ok_all else 'FAIL'}")
    return 0 if ok_all else 1


def main(argv: list[str] | None = None) -> int:
    checked = None
    try:
        with isolated_release_runtime(tools_root()):
            checked = _run_gate(argv)
    except Exception as exc:
        if checked is None:
            raise
        results, report_path = checked
        results.append(("runtime:cleanup", False, str(exc)))
        return _write_report(results, report_path)
    results, report_path = checked
    results.append(("runtime:cleanup", True, "owned contexts cleared, daemons stopped, temporary state removed"))
    return _write_report(results, report_path)


if __name__ == "__main__":
    raise SystemExit(main())
