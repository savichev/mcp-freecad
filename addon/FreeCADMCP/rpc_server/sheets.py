"""Spreadsheet read/write helpers for the RPC server.

A ``Spreadsheet::Sheet`` is addressed by cell name (``B3``) or by the alias
set on a cell. ``get`` returns evaluated values (formula cells report their
result), ``getContents`` returns the stored formula text.
"""

from __future__ import annotations

import re
from typing import Any

_CELL_ADDRESS = re.compile(r"^[A-Z]{1,3}[0-9]{1,6}$")


def _coerce_value(value: Any) -> str:
    """Spreadsheet cells hold strings; numbers and formulas pass through."""
    if isinstance(value, bool):
        raise ValueError("Boolean values are not supported in spreadsheet cells")
    if isinstance(value, (int, float)):
        return repr(value)
    if isinstance(value, str):
        return value
    raise ValueError(f"Cell values must be numbers or strings, got {type(value).__name__}")


def _resolve_cell(sheet: Any, key: Any) -> str:
    """Accept a cell address or an alias and return a cell address."""
    if not isinstance(key, str) or not key:
        raise ValueError(f"Invalid cell key: {key!r}")
    if _CELL_ADDRESS.match(key):
        return key
    address = sheet.getCellFromAlias(key)
    if not address:
        raise ValueError(
            f"'{key}' is neither a cell address like B3 nor an existing cell alias"
        )
    return address


def read_sheet(sheet: Any) -> dict[str, Any]:
    """Return used cells with their evaluated values, formulas and aliases."""
    addresses = sheet.getUsedCells()
    cells: dict[str, Any] = {}
    for address in addresses:
        entry: dict[str, Any] = {}
        try:
            entry["value"] = sheet.get(address)
        except Exception as exc:
            entry["value_error"] = str(exc)
        try:
            contents = sheet.getContents(address)
            if contents.startswith("="):
                entry["formula"] = contents
        except Exception:
            pass
        try:
            alias = sheet.getAlias(address)
            if alias:
                entry["alias"] = alias
        except Exception:
            pass
        cells[address] = entry
    return {
        "success": True,
        "sheet": sheet.Name,
        "used_range": sheet.getUsedRange() if hasattr(sheet, "getUsedRange") else None,
        "cells": cells,
    }


def write_cells(sheet: Any, cells: dict[str, Any]) -> dict[str, Any]:
    """Set cells from a {address_or_alias: value} mapping and re-read results.

    Values starting with ``=`` are stored as formulas. Keys may be cell
    addresses or existing aliases; anything else is rejected before the sheet
    is touched, so a bad key cannot leave a half-written sheet.
    """
    if not isinstance(cells, dict) or not cells:
        raise ValueError("cells must be a non-empty {address_or_alias: value} object")
    prepared: list[tuple[str, str, str]] = []  # (key, address, value)
    seen_addresses: dict[str, str] = {}
    for key, value in cells.items():
        address = _resolve_cell(sheet, key)
        if address in seen_addresses:
            raise ValueError(
                f"Keys '{seen_addresses[address]}' and '{key}' resolve to the same cell {address}"
            )
        seen_addresses[address] = key
        prepared.append((key, address, _coerce_value(value)))
    for key, address, value in prepared:
        sheet.set(address, value)
    sheet.recompute()
    results = {}
    for key, address, _value in prepared:
        try:
            results[key] = sheet.get(address)
        except Exception as exc:
            results[key] = f"<error: {exc}>"
    return {
        "success": True,
        "sheet": sheet.Name,
        "updated": results,
        "mutation_outcome": "completed",
    }