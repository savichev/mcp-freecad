"""Unit tests for the addon spreadsheet module (sheet object stubbed)."""

from pathlib import Path
import importlib.util
import types

import pytest


SHEETS_PATH = (
    Path(__file__).resolve().parents[1]
    / "addon" / "FreeCADMCP" / "rpc_server" / "sheets.py"
)


def load_sheets() -> types.ModuleType:
    spec = importlib.util.spec_from_file_location("_sheets_test", SHEETS_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class FakeSheet:
    Name = "Sheet"

    def __init__(self):
        self.content: dict[str, str] = {}
        self.aliases: dict[str, str] = {}
        self.recomputed = 0

    def getUsedCells(self):  # noqa: N802 - FreeCAD API name
        return list(self.content)

    def getUsedRange(self):  # noqa: N802 - FreeCAD API name
        return "A1:B1"

    def get(self, address):
        if address not in self.content:
            raise ValueError(f"Invalid cell address or property: {address}")
        value = self.content[address]
        if value.startswith("="):
            if "broken" in value:
                raise RuntimeError("formula evaluation failed")
            # Evaluate the only formula form used by these tests.
            return f"<evaluated {value}>"
        try:
            return int(value)
        except ValueError:
            try:
                return float(value)
            except ValueError:
                return value

    def getContents(self, address):  # noqa: N802 - FreeCAD API name
        return self.content.get(address, "")

    def getAlias(self, address):  # noqa: N802 - FreeCAD API name
        for alias, target in self.aliases.items():
            if target == address:
                return alias
        return ""

    def getCellFromAlias(self, alias):  # noqa: N802 - FreeCAD API name
        return self.aliases.get(alias, "")

    def set(self, address, value):
        self.content[address] = value

    def recompute(self):
        self.recomputed += 1


def test_read_sheet_reports_values_formulas_and_aliases() -> None:
    sheets = load_sheets()
    sheet = FakeSheet()
    sheet.set("A1", "width")
    sheet.set("B1", "40")
    sheet.set("A2", "=B1 * 2")
    sheet.aliases["width"] = "B1"
    result = sheets.read_sheet(sheet)
    assert result["success"] is True and result["sheet"] == "Sheet"
    assert result["used_range"] == "A1:B1"
    cells = result["cells"]
    assert cells["A1"] == {"value": "width"}
    assert cells["B1"] == {"value": 40, "alias": "width"}
    assert cells["A2"] == {"value": "<evaluated =B1 * 2>", "formula": "=B1 * 2"}


def test_read_sheet_records_value_errors() -> None:
    sheets = load_sheets()
    sheet = FakeSheet()
    sheet.set("A1", "not-a-number")
    # Force get() to fail for this cell.
    sheet.content["A1"] = "=broken("
    result = sheets.read_sheet(sheet)
    assert "value_error" in result["cells"]["A1"]
    assert result["cells"]["A1"]["formula"] == "=broken("


def test_write_cells_accepts_addresses_aliases_and_formulas() -> None:
    sheets = load_sheets()
    sheet = FakeSheet()
    sheet.set("B1", "40")
    sheet.aliases["width"] = "B1"
    result = sheets.write_cells(sheet, {"C1": 2.5, "width": "mm", "D1": "=C1 * 2"})
    assert result["success"] is True
    assert sheet.content["C1"] == "2.5"
    # The alias key resolved to B1 and overwrote its previous value.
    assert sheet.content["B1"] == "mm"
    assert result["updated"]["width"] == "mm"
    assert sheet.recomputed == 1
    assert result["updated"]["C1"] == 2.5


def test_write_cells_rejects_bad_input_before_touching_the_sheet() -> None:
    sheets = load_sheets()
    sheet = FakeSheet()
    with pytest.raises(ValueError, match="non-empty"):
        sheets.write_cells(sheet, {})
    with pytest.raises(ValueError, match="neither a cell address"):
        sheets.write_cells(sheet, {"nope": 1})
    with pytest.raises(ValueError, match="Boolean values"):
        sheets.write_cells(sheet, {"A1": True})
    assert sheet.content == {}


def test_write_cells_rejects_duplicate_resolution() -> None:
    sheets = load_sheets()
    sheet = FakeSheet()
    sheet.set("B1", "40")
    sheet.aliases["width"] = "B1"
    with pytest.raises(ValueError, match="same cell B1"):
        sheets.write_cells(sheet, {"B1": 1, "width": 2})