"""Native spreadsheet and expression checks (headless)."""

import sys

import FreeCAD as App
import Part

sys.path.insert(0, ADDON_PATH)
from rpc_server.sheets import read_sheet, write_cells

doc = App.newDocument("native_sheets")
sheet = doc.addObject("Spreadsheet::Sheet", "Sheet")
box = doc.addObject("Part::Box", "Box")
cyl = doc.addObject("Part::Cylinder", "Cylinder")
doc.recompute()

result = write_cells(sheet, {"A1": "width", "B1": 40, "A2": "=B1 * 2"})
assert result["success"] is True
sheet.setAlias("B1", "width")
doc.recompute()

read = read_sheet(sheet)
assert read["success"] is True
assert read["cells"]["A1"]["value"] == "width"
assert read["cells"]["B1"]["value"] == 40
assert read["cells"]["B1"]["alias"] == "width"
assert read["cells"]["A2"]["formula"] == "=B1 * 2"
assert read["cells"]["A2"]["value"] == 80

# Expressions driven by the spreadsheet alias recompute the cylinder radius.
cyl.setExpression("Radius", "Sheet.width / 2")
doc.recompute()
assert abs(cyl.Radius.Value - 20.0) < 1e-9, cyl.Radius
assert ("Radius", "Sheet.width / 2") in list(cyl.ExpressionEngine)

# Writing through the alias keeps formulas consistent.
write_cells(sheet, {"width": 30})
doc.recompute()
assert abs(cyl.Radius.Value - 15.0) < 1e-9, cyl.Radius
assert sheet.get("A2") == 60

# Clearing the binding restores manual control.
cyl.clearExpression("Radius")
doc.recompute()
assert list(cyl.ExpressionEngine) == []

print("NATIVE_SHEETS_OK", flush=True)