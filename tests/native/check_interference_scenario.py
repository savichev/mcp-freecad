"""Native interference check against real FreeCAD (headless)."""

import sys

import FreeCAD as App

sys.path.insert(0, ADDON_PATH)
from rpc_server.measurements import check_interference

doc = App.newDocument("native_check_interference")
a = doc.addObject("Part::Box", "BoxA")
b = doc.addObject("Part::Box", "BoxB")
b.Placement.Base = App.Vector(5, 0, 0)  # overlaps BoxA by 5x10x10
c = doc.addObject("Part::Box", "BoxC")
c.Placement.Base = App.Vector(100, 0, 0)  # separated
doc.recompute()

res = check_interference(doc, ["BoxA", "BoxB", "BoxC"])
assert res.get("success"), res
assert res["pairs_checked"] == 3, res
assert res["interfering_pairs"] == 1, res
finding = res["findings"][0]
assert set(finding["objects"]) == {"BoxA", "BoxB"}, finding
assert abs(finding["common_volume"] - 500.0) < 1.0, finding
assert "distance" in finding, finding

res2 = check_interference(doc, ["BoxA", "BoxC"])
assert res2.get("success"), res2
assert res2["interfering_pairs"] == 0, res2
print("NATIVE_CHECK_INTERFERENCE_OK", flush=True)