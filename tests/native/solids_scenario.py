"""Native solid-modelling checks against real FreeCAD (headless).

Covers boolean_operation (fuse/common/cut), fillet and chamfer, including the
0-based -> 1-based edge-number conversion that Part::Fillet/Chamfer require.
"""

import sys

import FreeCAD as App
import Part

sys.path.insert(0, ADDON_PATH)
from rpc_server.solids import boolean_operation, fillet, chamfer

doc = App.newDocument("native_solids")
b1 = doc.addObject("Part::Box", "B1")
b1.Length = 10; b1.Width = 10; b1.Height = 10
b2 = doc.addObject("Part::Box", "B2")
b2.Length = 10; b2.Width = 10; b2.Height = 10
b2.Placement.Base = App.Vector(5, 5, 5)
doc.recompute()

# --- fuse: union of two overlapping 10^3 boxes = 1000 + 1000 - 125 ---
fuse = boolean_operation(doc, "fuse", ["B1", "B2"])
assert fuse["success"], fuse
fuse_obj = doc.getObject(fuse["object_name"])
assert fuse_obj.TypeId == "Part::MultiFuse", fuse_obj.TypeId
assert len(fuse_obj.Shape.Solids) == 1
assert abs(fuse_obj.Shape.Volume - 1875.0) < 1e-6, fuse_obj.Shape.Volume
assert fuse["inputs"] == ["B1", "B2"], fuse["inputs"]

# --- common: intersection = 5x5x5 = 125 ---
common = boolean_operation(doc, "common", ["B1", "B2"])
assert common["success"], common
common_obj = doc.getObject(common["object_name"])
assert common_obj.TypeId == "Part::MultiCommon"
assert abs(common_obj.Shape.Volume - 125.0) < 1e-6, common_obj.Shape.Volume

# --- cut: base minus tool = 1000 - 125 = 875 ---
cut = boolean_operation(doc, "cut", ["B1", "B2"])
assert cut["success"], cut
cut_obj = doc.getObject(cut["object_name"])
assert cut_obj.TypeId == "Part::Cut"
assert abs(cut_obj.Shape.Volume - 875.0) < 1e-6, cut_obj.Shape.Volume

# --- cut with several tools fuses the tools first ---
b3 = doc.addObject("Part::Box", "B3")
b3.Length = 6; b3.Width = 6; b3.Height = 6
b3.Placement.Base = App.Vector(2, 2, 2)
doc.recompute()
multi = boolean_operation(doc, "cut", ["B1", "B2", "B3"])
assert multi["success"], multi
assert multi.get("auxiliary_objects"), multi
multi_obj = doc.getObject(multi["object_name"])
assert multi_obj.TypeId == "Part::Cut"
assert multi_obj.Shape.isValid()

# --- fillet: 0-based edge index converts to Part's 1-based numbering ---
fil = fillet(doc, "B1", [0], 2.0)
assert fil["success"], fil
fil_obj = doc.getObject(fil["object_name"])
assert fil_obj.TypeId == "Part::Fillet", fil_obj.TypeId
assert fil_obj.Base.Name == "B1"
assert fil["edges"] == [0], fil["edges"]
assert fil_obj.Shape.isValid()
assert fil_obj.Shape.Volume < 1000.0, fil_obj.Shape.Volume
assert fil.get("warning"), fil

# --- chamfer on another edge ---
ch = chamfer(doc, "B1", [1], 1.5)
assert ch["success"], ch
ch_obj = doc.getObject(ch["object_name"])
assert ch_obj.TypeId == "Part::Chamfer", ch_obj.TypeId
assert ch_obj.Shape.isValid()
assert ch_obj.Shape.Volume < 1000.0, ch_obj.Shape.Volume

# --- validation: out-of-range edge index ---
try:
    fillet(doc, "B1", [999], 2.0)
    raise AssertionError("expected ValueError for out-of-range edge")
except ValueError:
    pass

# --- validation: cut needs at least two objects ---
try:
    boolean_operation(doc, "cut", ["B1"])
    raise AssertionError("expected ValueError for single-object cut")
except ValueError:
    pass

# --- validation: non-positive size ---
try:
    fillet(doc, "B1", [0], 0.0)
    raise AssertionError("expected ValueError for zero radius")
except ValueError:
    pass

print("NATIVE_SOLIDS_OK", flush=True)