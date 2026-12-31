"""Delimited text tables that vendor tools export. Their columns are the vendor's; nothing here interprets them."""

from __future__ import annotations

import csv
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, List, Tuple

from gpu_tool.errors import CoreError

# Nsight writes tab separated text under the .xls suffix.
_SUFFIXES = frozenset({".xls", ".csv", ".tsv"})
# Tables go up to hundreds of megabytes; the ones worth reading whole are far smaller.
_READABLE_BYTES = 64 * 1024 * 1024
_UTF16 = (b"\xff\xfe", b"\xfe\xff")


@dataclass(frozen=True)
class Table:
    path: Path
    columns: Tuple[str, ...]
    rows: List[Tuple[str, ...]]

    def summary(self, name: str) -> Dict[str, Any]:
        return {"table": name, "path": str(self.path), "columns": list(self.columns), "row_count": len(self.rows)}


def is_table(path: Path) -> bool:
    return path.suffix.lower() in _SUFFIXES


def files(source: Path) -> List[Path]:
    """The tables below a directory, or the one file."""
    if source.is_file():
        return [source]
    return sorted(path for path in source.rglob("*") if is_table(path) and path.is_file())


def read(path: Path) -> Table | None:
    """The table, or None when the file is not delimited text or too large to be read whole. The first line names the columns."""
    if path.stat().st_size > _READABLE_BYTES:
        return None
    raw = path.read_bytes()
    if b"\0" in raw[:4096] and not raw.startswith(_UTF16):
        return None
    text = raw.decode("utf-16" if raw.startswith(_UTF16) else "utf-8-sig", errors="replace")
    delimiter = "\t" if "\t" in text.partition("\n")[0] else ","
    rows = [tuple(row) for row in csv.reader(text.splitlines(), delimiter=delimiter) if row]
    return Table(path, rows[0], rows[1:]) if rows else None


def read_all(source: Path) -> Dict[str, Table]:
    """Every readable table by its path below the directory."""
    return read_files(source, files(source))


def read_files(source: Path, found: List[Path]) -> Dict[str, Table]:
    """The readable tables among these files of a directory. Finding none is an error."""
    root = source if source.is_dir() else source.parent
    tables = {str(path.relative_to(root)): table for path in found if (table := read(path)) is not None}
    if not tables:
        raise CoreError(code="unrecognized_format", category="validation", message=f"{source} holds no readable table",
                        details={"path": str(source), "raw_files": [str(path) for path in found[:100]], "expected": sorted(_SUFFIXES)})
    return tables
