"""Argument preparation for internal operation composition."""

from __future__ import annotations

from typing import Any


def omit_none(args: dict[str, Any]) -> dict[str, Any]:
    """Omit absent optional arguments without changing explicit false values."""
    return {key: value for key, value in args.items() if value is not None}
