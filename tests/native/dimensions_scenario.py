"""Native TechDraw dimension/annotation checks against real FreeCAD (headless)."""

import glob
import os
import sys
import tempfile

import FreeCAD as App
import Part

sys.path.insert(0, ADDON_PATH)
from rpc_server.drawings import add_annotation, add_dimension, create_page, export_page

template_dir = os.path.join(App.getResourceDir(), "Mod", "TechDraw", "Templates")
if not glob.glob(os.path.join(template_dir, "*.svg")):
    print("NATIVE_DXF_TEMPLATES_MISSING", flush=True)
    raise SystemExit(0)

doc = App.newDocument("native_dimensions")
box = doc.addObject("Part::Feature", "Box")
box.Shape = Part.makeBox(40, 20, 10)
doc.recompute()

page_result = create_page(doc, "Page", None, [
    {"object_name": "Box", "direction": {"x": 0, "y": 0, "z": 1}},
])
assert page_result["success"], page_result
page_name = page_result["page_name"]
view_name = page_result["views"][0]

# A DistanceX dimension between two projected view vertices.
dim = add_dimension(doc, page_name, view_name, "DistanceX", ["Vertex0", "Vertex1"])
assert dim["success"], dim
assert dim["type"] == "DistanceX", dim
assert dim["references"] == ["Vertex0", "Vertex1"], dim
page = doc.getObject(page_name)
assert dim["dimension_name"] in [v.Name for v in page.Views], "dimension not on the page"

# A radius dimension on a view edge.
radius_dim = add_dimension(doc, page_name, view_name, "Radius", ["Edge0"])
assert radius_dim["success"], radius_dim
assert radius_dim["type"] == "Radius", radius_dim

# Multi-line text becomes one annotation per line (DXF keeps only the first).
note = add_annotation(doc, page_name, "Top view\nScale 1:1", x=10, y=10)
assert note["success"], note
assert len(note["annotation_names"]) == 2, note

# DXF export still succeeds with dimensions and annotations present.
with tempfile.TemporaryDirectory() as folder:
    target = os.path.join(folder, "dims.dxf")
    exported = export_page(page, "dxf", target, doc)
    assert exported["success"] and exported["size"] > 0, exported

print("NATIVE_DIMENSIONS_OK", flush=True)