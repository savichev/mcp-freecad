"""Native drawing-package check against real FreeCAD (headless).

A box gets a drawing package: standard views, a title-block override, a BOM
and a DXF export (PDF/SVG need the GUI; DXF works headless).
"""

import os
import sys
import tempfile

import FreeCAD as App

sys.path.insert(0, ADDON_PATH)
from rpc_server.drawings import create_drawing_package

doc = App.newDocument("native_drawing_package")
box = doc.addObject("Part::Box", "Box")
box.Length = 40.0
box.Width = 20.0
box.Height = 10.0
doc.recompute()

export_dir = tempfile.mkdtemp(prefix="native_drawing_package_")
res = create_drawing_package(
    doc, "Box", page_name="Package", views=["front", "top", "isometric"],
    title_block={"title": "Native Bracket", "part_material": "Al 6061"},
    export_formats=["dxf"], export_dir=export_dir,
)
assert res.get("success"), res
assert res["page_name"] == "Package", res
assert len(res["view_names"]) == 3, res
# title_block is filtered to the template's editable-text keys, which differ
# between FreeCAD versions; applied keys must reach the template and the
# rest must be reported as ignored instead of failing the package.
applied = res.get("title_block") or {}
ignored = res.get("ignored_title_keys")
assert isinstance(ignored, list), res
assert set(applied) | set(ignored) == {"title", "part_material"}, res
assert res.get("bom") and res["bom"].get("rows") == 1, res
exports = res.get("exports") or []
assert len(exports) == 1 and exports[0]["format"] == "dxf", exports
assert os.path.getsize(exports[0]["path"]) > 0, exports

page = doc.getObject("Package")
tmpl = page.Template
for key, value in applied.items():
    assert tmpl.EditableTexts.get(key) == value, (key, value)
# Three projected views plus the BOM spreadsheet view.
assert len(page.Views) == 4, [v.Name for v in page.Views]

print("NATIVE_DRAWING_PACKAGE_OK", flush=True)