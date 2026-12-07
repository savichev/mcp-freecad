"""Native TechDraw section-view and BOM checks against real FreeCAD (headless).

The section cutting-plane normal is kept perpendicular to both the base view's
Direction and XDirection, the configuration TechDraw projects cleanly.
"""

import glob
import os
import sys
import tempfile

import FreeCAD as App
import Part

sys.path.insert(0, ADDON_PATH)
from rpc_server.drawings import (
    create_page, add_section_view, add_bom, export_page,
)

template_dir = os.path.join(App.getResourceDir(), "Mod", "TechDraw", "Templates")
if not glob.glob(os.path.join(template_dir, "*.svg")):
    print("NATIVE_SECTION_BOM_TEMPLATES_MISSING", flush=True)
    raise SystemExit(0)

doc = App.newDocument("native_section_bom")
box = doc.addObject("Part::Box", "Box")
box.Length = 40; box.Width = 20; box.Height = 10
doc.recompute()

page_result = create_page(doc, "Page", None, [
    {"object_name": "Box",
     "direction": {"x": 0, "y": 0, "z": 1},
     "x_direction": {"x": 1, "y": 0, "z": 0}},
])
assert page_result["success"], page_result
page_name = page_result["page_name"]
view_name = page_result["views"][0]

# --- section view cut from the base view ---
section = add_section_view(
    doc, page_name, view_name,
    direction={"x": 0, "y": 1, "z": 0},
    origin={"x": 20, "y": 10, "z": 5},
    symbol="A",
)
assert section["success"], section
sec_obj = doc.getObject(section["section_name"])
assert sec_obj.TypeId == "TechDraw::DrawViewSection", sec_obj.TypeId
assert sec_obj.BaseView.Name == view_name, sec_obj.BaseView.Name

# --- BOM auto-collected from the document's solids ---
bom = add_bom(doc, page_name)
assert bom["success"], bom
assert bom["rows"] >= 1, bom
sheet = doc.getObject(bom["sheet_name"])
assert sheet.TypeId == "Spreadsheet::Sheet", sheet.TypeId
assert sheet.get("A1") == "Pos", sheet.get("A1")
assert sheet.get("B1") == "Name", sheet.get("B1")

# --- BOM from explicit items ---
bom2 = add_bom(doc, page_name, items=[
    {"position": 1, "name": "Plate", "quantity": 2, "volume": 8000.0},
    {"position": 2, "name": "Pin", "quantity": 4},
])
assert bom2["success"], bom2
assert bom2["rows"] == 2, bom2
sheet2 = doc.getObject(bom2["sheet_name"])
assert sheet2.get("B2") == "Plate", sheet2.get("B2")
# Numeric cells are parsed back as numbers by the spreadsheet engine.
assert sheet2.get("C2") == 2, sheet2.get("C2")

# --- the page still exports with the section and BOM on it ---
with tempfile.TemporaryDirectory() as folder:
    target = os.path.join(folder, "section_bom.dxf")
    exported = export_page(doc.getObject(page_name), "dxf", target, doc)
    assert exported["success"] is True and exported["size"] > 100, exported

print("NATIVE_SECTION_BOM_OK", flush=True)