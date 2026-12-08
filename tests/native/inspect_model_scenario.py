"""Native model inspection check against real FreeCAD (headless)."""

import sys

import FreeCAD as App

sys.path.insert(0, ADDON_PATH)
from rpc_server.measurements import inspect_model

doc = App.newDocument("native_inspect_model")
a = doc.addObject("Part::Box", "BoxA")
b = doc.addObject("Part::Box", "BoxB")
b.Placement.Base = App.Vector(5, 0, 0)  # overlaps BoxA
doc.recompute()

res = inspect_model(doc)
assert res.get("success"), res
assert res["document"] == "native_inspect_model", res
assert res["object_count"] == 2, res
by_name = {entry["name"]: entry for entry in res["objects"]}
assert by_name["BoxA"]["volume_mm3"] == 1000.0, by_name["BoxA"]
assert "bounding_box" in by_name["BoxA"], by_name["BoxA"]
assert by_name["BoxA"]["valid"] is True, by_name["BoxA"]
assert res["interference"], res
assert res["drawing_pages"] == [], res
assert res["fem_analyses"] == [], res
print("NATIVE_INSPECT_MODEL_OK", flush=True)