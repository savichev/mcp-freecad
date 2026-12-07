"""Native mass-properties checks against real OCCT shapes (headless)."""

import sys

import FreeCAD as App
import Part

sys.path.insert(0, ADDON_PATH)
from rpc_server.measurements import interference_pairs, shape_report

doc = App.newDocument("native_measurements")
box = doc.addObject("Part::Feature", "Box")
box.Shape = Part.makeBox(40, 20, 10)
cyl = doc.addObject("Part::Feature", "Cylinder")
cyl.Shape = Part.makeCylinder(5, 10)
doc.recompute()

report = shape_report(box.Shape)
assert abs(report["Volume"] - 8000.0) < 1e-6, report
assert abs(report["Area"] - 2800.0) < 1e-6, report
assert report["CenterOfMass"] == {"x": 20.0, "y": 10.0, "z": 5.0}, report
assert report["Valid"] is True and report["Closed"] is True
assert report["SolidCount"] == 1 and report["FaceCount"] == 6
assert report["BoundBox"]["XMax"] == 40.0
inertia = report["MatrixOfInertia"]
assert len(inertia) == 3 and all(len(row) == 3 for row in inertia)
assert "errors" not in report, report

# A cylinder's centre of mass sits on its axis, halfway up.
cyl_report = shape_report(cyl.Shape)
assert abs(cyl_report["Volume"] - 785.398) < 0.01, cyl_report
assert abs(cyl_report["CenterOfMass"]["z"] - 5.0) < 1e-9, cyl_report

# Interference: the cylinder overlaps the box corner region.
entries = [("Box", box.Shape), ("Cylinder", cyl.Shape)]
findings = interference_pairs(entries)
assert len(findings) == 1, findings
assert findings[0]["objects"] == ["Box", "Cylinder"]
assert findings[0]["common_volume"] > 0

# Separate the shapes: no interference remains. Shape references are copies
# taken at access time, so re-read the moved cylinder's shape.
cyl.Placement = App.Placement(App.Vector(100, 0, 0), App.Rotation())
doc.recompute()
moved_entries = [("Box", box.Shape), ("Cylinder", cyl.Shape)]
assert interference_pairs(moved_entries) == []

print("NATIVE_MEASUREMENTS_OK", flush=True)