"""Native TechDraw page creation and DXF export through the addon module."""

import glob
import os
import sys
import tempfile

import FreeCAD as App
import Part

sys.path.insert(0, ADDON_PATH)
from rpc_server.drawings import create_page, export_page, list_templates

template_dir = os.path.join(App.getResourceDir(), "Mod", "TechDraw", "Templates")
if not glob.glob(os.path.join(template_dir, "*.svg")):
    print("NATIVE_DXF_TEMPLATES_MISSING", flush=True)
    raise SystemExit(0)

doc = App.newDocument("native_drawings")
box = doc.addObject("Part::Feature", "Box")
box.Shape = Part.makeBox(40, 20, 10)
doc.recompute()

result = create_page(doc, "Page", None, [
    {"object_name": "Box", "direction": {"x": 0, "y": 0, "z": 1}},
    {"object_name": "Box", "direction": {"x": 0, "y": -1, "z": 0}, "scale": 0.5},
])
assert result["success"] is True, result
page = doc.getObject(result["page_name"])
assert page is not None and page.TypeId == "TechDraw::DrawPage"
assert len(result["views"]) == 2
doc.recompute()

with tempfile.TemporaryDirectory() as folder:
    target = os.path.join(folder, "page.dxf")
    exported = export_page(page, "dxf", target, doc)
    assert exported["success"] is True and exported["size"] > 100, exported
    with open(target, "rb") as stream:
        content = stream.read()
    assert b"SECTION" in content or b"ENTITIES" in content

print("NATIVE_DRAWINGS_OK", flush=True)