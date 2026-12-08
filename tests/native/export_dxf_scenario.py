"""Native DXF export check against real FreeCAD (headless)."""

import os
import sys
import tempfile

import FreeCAD as App
import Part

sys.path.insert(0, ADDON_PATH)
from rpc_server.file_transfer import export_dxf

doc = App.newDocument("native_export_dxf")
wire = Part.makePolygon([
    App.Vector(0, 0, 0), App.Vector(40, 0, 0), App.Vector(40, 20, 0),
    App.Vector(0, 20, 0), App.Vector(0, 0, 0),
])
obj = doc.addObject("Part::Feature", "Rect")
obj.Shape = wire
doc.recompute()

target = os.path.join(tempfile.gettempdir(), "native_export_dxf.dxf")
res = export_dxf(doc, ["Rect"], target)
assert res.get("success"), res
assert res["objects"] == ["Rect"], res
assert os.path.getsize(target) > 0, res
with open(target, encoding="utf-8", errors="replace") as handle:
    content = handle.read()
assert "ENTITIES" in content, content[:200]
assert "LINE" in content or "LWPOLYLINE" in content, content[:200]
os.remove(target)
print("NATIVE_EXPORT_DXF_OK", flush=True)