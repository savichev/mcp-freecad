"""Native design-table checks against real FreeCAD (headless).

The design-table helpers manage their own transactions; this script drives
them through the full workflow: create the table, bind expressions,
regenerate after a parameter change, and preview another change with
diff_design without committing it.
"""

import importlib.util
from pathlib import Path

import FreeCAD as App

spec = importlib.util.spec_from_file_location(
    "native_design_table", str(Path(ADDON_PATH) / "rpc_server/design_table.py"))
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


doc = App.newDocument("native_design_table")
try:
    doc.UndoMode = 1
    box = doc.addObject("Part::Box", "Box")
    box.Length = 10
    box.Width = 5
    box.Height = 2
    doc.recompute()

    # --- create_design_table: names in column A, aliased values in column B ---
    result = module.create_design_table(
        doc, "DesignTable", {"length": 10, "width": 5, "height": 2})
    assert result["success"] is True, result
    assert result["sheet"] == "DesignTable", result
    assert result["expression_prefix"] == "DesignTable.", result
    sheet = doc.getObject("DesignTable")
    assert sheet is not None
    # FreeCAD stores forced text with a leading apostrophe (a text marker the
    # GUI does not show), so the name cell reads back as "'length".
    assert sheet.getContents("A1") == "'length", sheet.getContents("A1")
    assert sheet.getCellFromAlias("length") == "B1", sheet.getCellFromAlias("length")
    assert sheet.getCellFromAlias("width") == "B2"
    assert sheet.getCellFromAlias("height") == "B3"

    # --- bind_expressions: every property follows the table ---
    result = module.bind_expressions(doc, [
        {"object": "Box", "property": "Length", "expression": "DesignTable.length"},
        {"object": "Box", "property": "Width", "expression": "DesignTable.width"},
        {"object": "Box", "property": "Height", "expression": "DesignTable.height"},
    ])
    assert result["success"] is True, result
    assert result["count"] == 3, result

    # --- a parameter change plus regenerate rebuilds the geometry ---
    sheet.set("B1", "20")
    result = module.regenerate(doc)
    assert result["success"] is True, result
    assert box.Length.Value == 20, box.Length
    assert abs(box.Shape.Volume - 200.0) < 1e-3, box.Shape.Volume

    # --- diff_design previews the next change and restores the document ---
    result = module.diff_design(doc, {"length": 30})
    assert result["success"] is True, result
    assert result["restored"] is True, result
    entry = result["objects"][0]
    assert entry["name"] == "Box", entry
    assert entry["changed"] is True, entry
    assert abs(entry["volume_after"] - 300.0) < 1e-3, entry
    assert abs(box.Shape.Volume - 200.0) < 1e-3, "the geometry must be back"
    assert sheet.getContents("B1") == "20", "the cell must be back"

    # --- an unknown alias is refused before anything is written ---
    try:
        module.diff_design(doc, {"nope": 1})
        raise AssertionError("an unknown alias must be refused")
    except ValueError as exc:
        assert "not a parameter" in str(exc), exc

    # --- a failing binding rolls the whole batch back ---
    result = module.bind_expressions(doc, [
        {"object": "Box", "property": "Length", "expression": "DesignTable.length"},
        {"object": "Box", "property": "NoSuchProperty",
         "expression": "DesignTable.length"},
    ])
    assert result["success"] is False, result
    assert result["code"] == "BIND_FAILED", result
    assert result["failed_index"] == 1, result
    assert result["mutation_outcome"] == "rolled_back", result

    # --- FreeCAD clamps what the geometry cannot take; diff_design reports
    # the geometry that actually resulted, and still restores ---
    result = module.diff_design(doc, {"length": -5})
    assert result["success"] is True, result
    assert result["restored"] is True, result
    assert abs(box.Shape.Volume - 200.0) < 1e-3, box.Shape.Volume

    # --- an up-to-date document recomputes nothing ---
    result = module.regenerate(doc)
    assert result["success"] is True, result
    assert result["recomputed"] == 0, result
finally:
    App.closeDocument(doc.Name)

print("NATIVE_DESIGN_TABLE_OK")