"""Native Part Design and measurement checks against real FreeCAD (headless).

Covers create_body / create_sketch(body_name) / create_pad / create_pocket /
create_revolution (chaining via body.addObject, Reversed pocket direction,
Revolution Axis/Base/Angle) and measure_distance / measure_angle (defaults and
sub-element references), including the validation errors the public contract
promises.
"""

import math
import sys

import FreeCAD as App
import Part

sys.path.insert(0, ADDON_PATH)
from rpc_server.part_design import (
    create_body, create_pad, create_pocket, create_revolution,
)
from rpc_server.measurements import measure_distance, measure_angle
from rpc_server.sketches import create_sketch

# ---------- Part Design: Body + Pad + Pocket ----------
doc = App.newDocument("native_p11")
body = create_body(doc, "Body")
assert body["success"] and body["body_name"] == "Body", body
assert doc.getObject("Body").TypeId == "PartDesign::Body"

profile = create_sketch(
    doc, "Profile",
    geometry=[{"type": "circle", "center": [0, 0], "radius": 5.0}],
    body_name="Body",
)
assert profile["success"] and profile["body_name"] == "Body", profile

pad = create_pad(doc, "Body", "Profile", 10.0)
assert pad["success"] and pad["feature_name"], pad
pad_obj = doc.getObject(pad["feature_name"])
assert pad_obj.TypeId == "PartDesign::Pad"
body_obj = doc.getObject("Body")
expected_pad = math.pi * 25 * 10  # r=5, h=10 cylinder
assert body_obj.Shape.isValid(), "body shape invalid after pad"
assert abs(body_obj.Shape.Volume - expected_pad) < 1e-3, body_obj.Shape.Volume

hole = create_sketch(
    doc, "Hole",
    geometry=[{"type": "circle", "center": [0, 0], "radius": 2.0}],
    body_name="Body",
)
assert hole["success"], hole
pocket = create_pocket(doc, "Body", "Hole", 5.0, reversed_=True)
assert pocket["success"], pocket
expected_pocket = expected_pad - math.pi * 4 * 5  # cut r=2, depth 5
assert abs(body_obj.Shape.Volume - expected_pocket) < 1e-3, body_obj.Shape.Volume
# Chaining is automatic: pocket follows the pad.
assert pocket["feature_name"] != pad["feature_name"]

# ---------- Part Design: Revolution (torus) ----------
rev_body = create_body(doc, "RevBody")
assert rev_body["success"], rev_body
rev_profile = create_sketch(
    doc, "RevProfile",
    geometry=[{"type": "circle", "center": [10, 0], "radius": 2.0}],
    body_name="RevBody",
)
assert rev_profile["success"], rev_profile
# Rotate the sketch 90 degrees around X so its plane (XZ) contains the Z axis;
# revolving the off-axis profile then yields a torus.
sketch_obj = doc.getObject("RevProfile")
sketch_obj.Placement = App.Placement(App.Vector(0, 0, 0),
                                     App.Rotation(App.Vector(1, 0, 0), 90))
doc.recompute()
rev = create_revolution(doc, "RevBody", "RevProfile",
                        axis_name="V_Axis", angle=360.0)
assert rev["success"], rev
rev_obj = doc.getObject(rev["feature_name"])
assert rev_obj.TypeId == "PartDesign::Revolution"
assert rev_obj.State and "Invalid" not in rev_obj.State, rev_obj.State
expected_torus = 2 * math.pi ** 2 * 10 * 4  # R=10, r=2 torus (Pappus)
assert rev_obj.Shape.isValid(), "revolution shape invalid"
assert abs(rev_obj.Shape.Volume - expected_torus) < 1.0, rev_obj.Shape.Volume

# ---------- Validation: profile must live inside the body ----------
loose = create_sketch(doc, "Loose",
                      geometry=[{"type": "circle", "center": [0, 0], "radius": 1.0}])
assert loose["success"] and loose["body_name"] is None, loose
try:
    create_pad(doc, "Body", "Loose", 5.0)
    raise AssertionError("expected ValueError for profile outside the body")
except ValueError as exc:
    assert "not inside Body" in str(exc), exc

try:
    create_revolution(doc, "Body", "RevProfile", axis_name="X_Axis")
    raise AssertionError("expected ValueError for unknown axis_name")
except ValueError as exc:
    assert "axis_name" in str(exc), exc

try:
    create_revolution(doc, "Body", "RevProfile", axis_name="V_Axis", angle=0.0)
    raise AssertionError("expected ValueError for zero angle")
except ValueError:
    pass

try:
    create_pad(doc, "Body", "Profile", -1.0)
    raise AssertionError("expected ValueError for non-positive length")
except ValueError:
    pass

# ---------- Measurements: distance and default angles ----------
mdoc = App.newDocument("native_measure")
b1 = mdoc.addObject("Part::Box", "B1")
b1.Length = b1.Width = b1.Height = 10
b2 = mdoc.addObject("Part::Box", "B2")
b2.Length = b2.Width = b2.Height = 10
b2.Placement.Base = App.Vector(20, 0, 0)
mdoc.recompute()

dist = measure_distance(mdoc, "B1", "B2")
assert dist["success"] and abs(dist["distance"] - 10.0) < 1e-9, dist
assert dist["closest_points"] and len(dist["closest_points"][0]) == 2, dist

b3 = mdoc.addObject("Part::Box", "B3")
b3.Length = b3.Width = b3.Height = 10
b3.Placement.Rotation = App.Rotation(App.Vector(0, 0, 1), 45)
mdoc.recompute()

angle = measure_angle(mdoc, "B1", "B3")
assert angle["success"], angle
assert abs(angle["angle_degrees"] - 45.0) < 1e-6, angle
assert "Face0" in angle["object1"]["reference"], angle

# Sub-element references: edges contribute their tangent direction.
angle_edge = measure_angle(mdoc, "B1", "B3", "Edge0", "Edge0")
assert angle_edge["success"], angle_edge
assert "Edge0" in angle_edge["object2"]["reference"], angle_edge

# Validation: missing object and out-of-range sub-element.
try:
    measure_distance(mdoc, "B1", "Nope")
    raise AssertionError("expected ValueError for missing object")
except ValueError:
    pass

try:
    measure_angle(mdoc, "B1", "B3", "Face99", None)
    raise AssertionError("expected ValueError for out-of-range sub-element")
except ValueError as exc:
    assert "out of range" in str(exc), exc

print("NATIVE_P11_OK", flush=True)