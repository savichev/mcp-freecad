"""Unit tests for the protocol-20 design table helpers (FreeCAD stubbed)."""

import sys
from pathlib import Path
from typing import Any

import pytest

ADDON_DIR = Path(__file__).resolve().parents[1] / "addon" / "FreeCADMCP"
if str(ADDON_DIR) not in sys.path:
    sys.path.insert(0, str(ADDON_DIR))

from rpc_server import design_table  # noqa: E402


class FakeSheet:
    """Spreadsheet::Sheet stand-in: contents, aliases and a recompute hook."""

    TypeId = "Spreadsheet::Sheet"

    def __init__(self, name: str) -> None:
        self.Name = name
        self.TypeId = "Spreadsheet::Sheet"
        self._contents: dict[str, str] = {}
        self._aliases: dict[str, str] = {}

    def set(self, address: str, value: Any) -> None:
        self._contents[address] = str(value)

    def getContents(self, address: str) -> str:
        return self._contents.get(address, "")

    def setAlias(self, address: str, alias: str) -> None:
        self._aliases[alias] = address

    def getCellFromAlias(self, alias: str):
        return self._aliases.get(alias)

    def recompute(self) -> None:
        pass


class FakeBoundBox:
    def __init__(self, dx: float, dy: float, dz: float) -> None:
        self.XMin = self.YMin = self.ZMin = 0.0
        self.XMax, self.YMax, self.ZMax = dx, dy, dz


class FakeShape:
    def __init__(self, volume: float, dx: float, dy: float, dz: float) -> None:
        self.Volume = volume
        self.BoundBox = FakeBoundBox(dx, dy, dz)

    def isValid(self) -> bool:
        return True


class FakeVector:
    def __init__(self, x: float, y: float, z: float) -> None:
        self.x, self.y, self.z = x, y, z


class FakeRotation:
    Q = (0.0, 0.0, 0.0, 1.0)


class FakePlacement:
    def __init__(self) -> None:
        self.Base = FakeVector(0.0, 0.0, 0.0)
        self.Rotation = FakeRotation()


class FakeBox:
    """A solid whose geometry the test recomputes from sheet contents."""

    TypeId = "Part::Feature"

    def __init__(self, name: str, length: float, width: float, height: float) -> None:
        self.Name = name
        self.TypeId = "Part::Feature"
        self.Length = length
        self.Width = width
        self.Height = height
        self.Shape = FakeShape(length * width * height, length, width, height)
        self.Placement = FakePlacement()
        self.expressions: dict[str, str] = {}
        self.fail_properties: set[str] = set()

    def setExpression(self, prop: str, expr: str) -> None:
        if prop in self.fail_properties:
            raise RuntimeError(f"Property '{prop}' not found")
        self.expressions[prop] = expr

    def clearExpression(self, prop: str) -> None:
        self.expressions.pop(prop, None)


class FakeDoc:
    """Document stand-in: objects, transactions and a recompute hook."""

    def __init__(self, name: str = "Doc") -> None:
        self.Name = name
        self.Objects: list[Any] = []
        self.UndoMode = 1
        self.opened: list[str] = []
        self.commits = 0
        self.aborts = 0
        self.recompute_calls = 0
        self.on_recompute = None

    def getObject(self, name: str):
        return next((obj for obj in self.Objects if obj.Name == name), None)

    def addObject(self, type_id: str, name: str):
        if type_id != "Spreadsheet::Sheet":
            raise AssertionError(f"unexpected addObject {type_id}")
        sheet = FakeSheet(name)
        self.Objects.append(sheet)
        return sheet

    def removeObject(self, name: str) -> None:
        self.Objects = [obj for obj in self.Objects if obj.Name != name]

    def openTransaction(self, label: str) -> None:
        self.opened.append(label)

    def commitTransaction(self) -> None:
        self.commits += 1

    def abortTransaction(self) -> None:
        self.aborts += 1

    def recompute(self):
        self.recompute_calls += 1
        if self.on_recompute is not None:
            return self.on_recompute()
        return 0


def make_doc_with_box(length: float = 10.0, width: float = 5.0,
                      height: float = 2.0):
    doc = FakeDoc()
    box = FakeBox("Box", length, width, height)
    doc.Objects.append(box)
    return doc, box


def make_experiment_doc(length: float = 10.0):
    """A doc whose box geometry follows the sheet's length cell on recompute."""
    doc, box = make_doc_with_box(length, 5.0, 2.0)
    sheet = FakeSheet("DesignTable")
    doc.Objects.append(sheet)
    sheet.set("A1", "length")
    sheet.set("B1", str(length))
    sheet.setAlias("B1", "length")

    def apply_length():
        value = float(sheet.getContents("B1"))
        box.Shape = FakeShape(value * 5.0 * 2.0, value, 5.0, 2.0)
        return 1

    doc.on_recompute = apply_length
    return doc, box, sheet


# --- create_design_table ---

def test_create_design_table_lays_out_names_and_aliased_values() -> None:
    doc = FakeDoc()
    result = design_table.create_design_table(
        doc, "DesignTable", {"length": 10, "width": 2.5})
    assert result["success"] is True
    assert result["sheet"] == "DesignTable"
    assert result["expression_prefix"] == "DesignTable."
    assert result["mutation_outcome"] == "completed"
    sheet = doc.getObject("DesignTable")
    assert sheet.getContents("A1") == "length" and sheet.getContents("B1") == "10"
    assert sheet.getContents("A2") == "width" and sheet.getContents("B2") == "2.5"
    assert sheet.getCellFromAlias("length") == "B1"
    assert sheet.getCellFromAlias("width") == "B2"
    assert result["parameters"]["length"] == {"cell": "B1", "value": "10"}
    assert doc.opened == ["Create design table DesignTable"]
    assert doc.commits == 1 and doc.aborts == 0


@pytest.mark.parametrize("name", ["2tables", "de-sign", "", None, 42, "a b"])
def test_create_design_table_rejects_bad_table_names(name: Any) -> None:
    doc = FakeDoc()
    with pytest.raises(ValueError, match="plain identifier"):
        design_table.create_design_table(doc, name, {"length": 1})


@pytest.mark.parametrize("alias", ["a b", "1x", "ok-ok", "", 3])
def test_create_design_table_rejects_bad_aliases(alias: Any) -> None:
    doc = FakeDoc()
    with pytest.raises(ValueError, match="plain identifier"):
        design_table.create_design_table(doc, "DesignTable", {alias: 1})


def test_create_design_table_rejects_a_name_collision() -> None:
    doc = FakeDoc()
    doc.Objects.append(FakeSheet("DesignTable"))
    with pytest.raises(ValueError, match="already exists"):
        design_table.create_design_table(doc, "DesignTable", {"length": 1})


@pytest.mark.parametrize("parameters", [{}, None, [], "length=1"])
def test_create_design_table_rejects_empty_parameters(parameters: Any) -> None:
    doc = FakeDoc()
    with pytest.raises(ValueError, match="non-empty"):
        design_table.create_design_table(doc, "DesignTable", parameters)


def test_create_design_table_failure_leaves_no_partial_sheet() -> None:
    doc = FakeDoc()
    original = FakeSheet.setAlias
    calls = {"n": 0}

    def failing_set_alias(self: FakeSheet, address: str, alias: str) -> None:
        calls["n"] += 1
        if calls["n"] == 2:
            raise RuntimeError("alias exploded")
        original(self, address, alias)

    FakeSheet.setAlias = failing_set_alias  # type: ignore[method-assign]
    try:
        with pytest.raises(RuntimeError, match="alias exploded"):
            design_table.create_design_table(
                doc, "DesignTable", {"length": 1, "width": 2})
    finally:
        FakeSheet.setAlias = original  # type: ignore[method-assign]
    assert doc.aborts == 1 and doc.commits == 0
    assert doc.getObject("DesignTable") is None, "the partial sheet must be removed"


# --- bind_expressions ---

def test_bind_expressions_applies_every_binding() -> None:
    doc, box = make_doc_with_box()
    result = design_table.bind_expressions(doc, [
        {"object": "Box", "property": "Length", "expression": "DesignTable.length"},
        {"object": "Box", "property": "Width", "expression": "DesignTable.width"},
    ])
    assert result["success"] is True
    assert result["count"] == 2
    assert result["mutation_outcome"] == "completed"
    assert box.expressions == {"Length": "DesignTable.length",
                               "Width": "DesignTable.width"}
    assert doc.commits == 1 and doc.aborts == 0


@pytest.mark.parametrize("bindings,match", [
    ([], "non-empty"),
    ("nope", "non-empty"),
    ([{"object": "Box", "property": "Length"}], "expression"),
    ([{"object": "Missing", "property": "Length", "expression": "x"}], "not found"),
    ([{"object": "Box", "property": "", "expression": "x"}], "property"),
    ([42], "must be an object"),
])
def test_bind_expressions_validates_before_opening_a_transaction(
    bindings: Any, match: str,
) -> None:
    doc, box = make_doc_with_box()
    with pytest.raises(ValueError, match=match):
        design_table.bind_expressions(doc, bindings)
    assert doc.opened == []
    assert box.expressions == {}


def test_bind_expressions_failure_rolls_the_whole_batch_back() -> None:
    doc, box = make_doc_with_box()
    box.fail_properties.add("Width")
    result = design_table.bind_expressions(doc, [
        {"object": "Box", "property": "Length", "expression": "DesignTable.length"},
        {"object": "Box", "property": "Width", "expression": "DesignTable.width"},
    ])
    assert result["success"] is False
    assert result["code"] == "BIND_FAILED"
    assert result["failed_index"] == 1
    assert "not found" in result["error"]
    assert result["mutation_outcome"] == "rolled_back"
    assert doc.aborts == 1 and doc.commits == 0


def test_an_empty_expression_clears_the_binding() -> None:
    doc, box = make_doc_with_box()
    box.expressions["Length"] = "DesignTable.length"
    result = design_table.bind_expressions(
        doc, [{"object": "Box", "property": "Length", "expression": "  "}]
    )
    assert result["success"] is True
    assert box.expressions == {}


# --- regenerate ---

def test_regenerate_reports_the_recomputed_count() -> None:
    doc, _box = make_doc_with_box()
    doc.on_recompute = lambda: 3
    result = design_table.regenerate(doc)
    assert result == {"success": True, "document": "Doc", "recomputed": 3}


def test_regenerate_normalizes_a_none_recompute() -> None:
    doc, _box = make_doc_with_box()
    doc.on_recompute = lambda: None
    assert design_table.regenerate(doc)["recomputed"] == 0


def test_regenerate_reports_a_failed_recompute() -> None:
    doc, _box = make_doc_with_box()

    def failing():
        raise RuntimeError("recompute failed")

    doc.on_recompute = failing
    result = design_table.regenerate(doc)
    assert result["success"] is False
    assert result["code"] == "RECOMPUTE_FAILED"
    assert "recompute failed" in result["error"]


# --- diff_design ---

def test_diff_design_measures_the_change_and_restores() -> None:
    doc, box, sheet = make_experiment_doc()
    result = design_table.diff_design(doc, {"length": 20})
    assert result["success"] is True
    assert result["restored"] is True
    assert result["restore_mismatches"] == []
    assert result["mutation_outcome"] == "completed"
    assert result["changes"] == {"length": "20"}
    entry = result["objects"][0]
    assert entry["name"] == "Box"
    assert entry["changed"] is True
    assert entry["volume_before"] == 100.0
    assert entry["volume_after"] == 200.0
    assert abs(entry["volume_delta"] - 100.0) < 1e-9
    assert sheet.getContents("B1") == "10.0", "the original contents must be back"
    assert box.Shape.Volume == 100.0


def test_diff_design_rejects_an_unknown_alias() -> None:
    doc, _box, _sheet = make_experiment_doc()
    with pytest.raises(ValueError, match="not a parameter"):
        design_table.diff_design(doc, {"nope": 1})


def test_diff_design_rejects_empty_changes() -> None:
    doc, _box, _sheet = make_experiment_doc()
    with pytest.raises(ValueError, match="non-empty"):
        design_table.diff_design(doc, {})


def test_diff_design_can_limit_the_measurement() -> None:
    doc, _box, _sheet = make_experiment_doc()
    other = FakeBox("Other", 4.0, 4.0, 4.0)
    doc.Objects.append(other)
    result = design_table.diff_design(doc, {"length": 20}, objects=["Box"])
    assert [entry["name"] for entry in result["objects"]] == ["Box"]
    assert result["objects"][0]["volume_after"] == 200.0


def test_diff_design_rejects_a_missing_object() -> None:
    doc, _box, _sheet = make_experiment_doc()
    with pytest.raises(ValueError, match="not found"):
        design_table.diff_design(doc, {"length": 20}, objects=["Ghost"])


def test_diff_design_needs_a_sheet() -> None:
    doc, _box = make_doc_with_box()
    with pytest.raises(ValueError, match="no spreadsheet"):
        design_table.diff_design(doc, {"length": 20})

    doc.Objects.append(FakeSheet("Other"))
    doc.Objects.append(FakeSheet("Second"))
    with pytest.raises(ValueError, match="name one"):
        design_table.diff_design(doc, {"length": 20})


def test_diff_design_rejects_a_non_sheet_by_name() -> None:
    doc, _box = make_doc_with_box()
    with pytest.raises(ValueError, match="not found"):
        design_table.diff_design(doc, {"length": 20}, table="Box")


def test_diff_design_resolves_the_sheet_by_name() -> None:
    doc, _box = make_doc_with_box()
    sheet = FakeSheet("DesignTable")
    doc.Objects.append(sheet)
    sheet.set("B1", "10")
    sheet.setAlias("B1", "length")
    result = design_table.diff_design(doc, {"length": 20}, table="DesignTable")
    assert result["success"] is True
    assert result["table"] == "DesignTable"


def test_diff_design_needs_a_target_object() -> None:
    doc = FakeDoc()
    sheet = FakeSheet("DesignTable")
    doc.Objects.append(sheet)
    sheet.set("B1", "10")
    sheet.setAlias("B1", "length")
    with pytest.raises(ValueError, match="no objects with a shape"):
        design_table.diff_design(doc, {"length": 20})


def test_diff_design_reports_an_imperfect_restore() -> None:
    doc, box, _sheet = make_experiment_doc()
    calls = {"n": 0}

    def imperfect():
        calls["n"] += 1
        if calls["n"] == 1:
            box.Shape = FakeShape(200.0, 20.0, 5.0, 2.0)
        else:
            # The restore recompute does not settle back to the baseline.
            box.Shape = FakeShape(100.5, 10.0, 5.0, 2.0)
        return 1

    doc.on_recompute = imperfect
    result = design_table.diff_design(doc, {"length": 20})
    assert result["success"] is True
    assert result["restored"] is False
    assert any("differs from the baseline" in note
               for note in result["restore_mismatches"])
    assert result["mutation_outcome"] == "cleanup_incomplete"


def test_diff_design_survives_a_failing_experiment_recompute() -> None:
    doc, box, _sheet = make_experiment_doc()
    calls = {"n": 0}

    def flaky():
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("solver exploded")
        box.Shape = FakeShape(100.0, 10.0, 5.0, 2.0)
        return 1

    doc.on_recompute = flaky
    result = design_table.diff_design(doc, {"length": 20})
    assert result["success"] is True
    assert any("experiment recompute" in note
               for note in result["recompute_errors"])
    assert result["restored"] is True