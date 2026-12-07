"""Native search and Draft array checks against real FreeCAD (headless)."""

import sys

import FreeCAD as App
import Part

sys.path.insert(0, ADDON_PATH)
from rpc_server.search import filter_objects
from rpc_server.arrays import create_array

doc = App.newDocument("native_search_array")
box = doc.addObject("Part::Box", "Box")
box.Length = 40
box.Width = 20
box.Height = 10
cyl = doc.addObject("Part::Cylinder", "Cyl")
cyl.Radius = 5
cyl.Height = 10
doc.recompute()

# --- find_objects ---
result = filter_objects(doc)
assert result["count"] == 2, result
assert {m["name"] for m in result["matches"]} == {"Box", "Cyl"}

boxes = filter_objects(doc, type_id="Part::Box")
assert [m["name"] for m in boxes["matches"]] == ["Box"]
assert boxes["matches"][0]["volume"] > 0

assert [m["name"] for m in filter_objects(doc, name_contains="Cy")["matches"]] == ["Cyl"]
assert filter_objects(doc, has_shape=True)["count"] == 2
assert [m["name"] for m in filter_objects(doc, volume_min=1000.0)["matches"]] == ["Box"]

# --- create_array: linear grid ---
linear = create_array(doc, "Box", array_type="linear", count_x=3, count_y=2,
                      spacing_x=[15, 0, 0], spacing_y=[0, 25, 0])
assert linear["success"] is True, linear
assert linear["array_type"] == "linear" and linear["elements"] == 6, linear
linear_obj = doc.getObject(linear["array_name"])
assert linear_obj is not None and linear_obj.TypeId == "Part::FeaturePython"
assert len(linear_obj.Shape.Solids) == 6, len(linear_obj.Shape.Solids)

# --- create_array: polar ring ---
polar = create_array(doc, "Cyl", array_type="polar", count=6, angle=360.0)
assert polar["success"] is True, polar
assert polar["elements"] == 6, polar
polar_obj = doc.getObject(polar["array_name"])
assert len(polar_obj.Shape.Solids) == 6, len(polar_obj.Shape.Solids)

# --- find_objects now sees both arrays ---
assert filter_objects(doc, type_id="Part::FeaturePython")["count"] == 2

# --- Fuse merges the copies into a single solid ---
fused = create_array(doc, "Box", array_type="linear", count_x=2, count_y=1,
                     spacing_x=[20, 0, 0], fuse=True)
assert fused["success"] is True, fused
fused_obj = doc.getObject(fused["array_name"])
assert len(fused_obj.Shape.Solids) == 1, len(fused_obj.Shape.Solids)

print("NATIVE_SEARCH_ARRAY_OK", flush=True)