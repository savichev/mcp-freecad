"""Native BOM export check against real FreeCAD (headless)."""

import os
import sys
import tempfile

import FreeCAD as App

sys.path.insert(0, ADDON_PATH)
from rpc_server.drawings import export_bom

doc = App.newDocument("native_export_bom")
box = doc.addObject("Part::Box", "Box")
box.Length = 10.0
box.Width = 10.0
box.Height = 10.0
doc.recompute()

target = os.path.join(tempfile.gettempdir(), "native_export_bom.csv")
res = export_bom(doc, target)
assert res.get("success"), res
assert res["rows"] == 1, res
assert os.path.getsize(target) > 0, res
with open(target, encoding="utf-8") as handle:
    lines = handle.read().strip().splitlines()
assert lines[0] == "Pos,Name,Qty,Volume_mm3", lines[0]
assert len(lines) == 2, lines
assert "Box" in lines[1], lines[1]
assert "1000" in lines[1], lines[1]
os.remove(target)
print("NATIVE_EXPORT_BOM_OK", flush=True)