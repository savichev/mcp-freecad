"""Native Sketcher checks against real FreeCAD (headless).

Builds several sketch types in one document through create_sketch (the addon's
RPC path). Headless FreeCAD's Sketcher solver segfaults on the single-geometry
DistanceX/DistanceY form, so create_sketch always emits the two-geometry form;
this scenario also guards that the multi-sketch path stays intact.
"""

import sys

import FreeCAD as App

sys.path.insert(0, ADDON_PATH)
from rpc_server.sketches import create_sketch

doc = App.newDocument("native_sketches")

# Fully-constrained circle: radius set, centre pinned to the origin.
circle = create_sketch(
    doc, "Circle",
    geometry=[{"type": "circle", "center": [0, 0], "radius": 10}],
    constraints=[
        {"type": "radius", "geo": 0, "value": 7.5},
        {"type": "coincident", "geo1": 0, "pos1": 3, "geo2": -1, "pos2": 1},
    ],
)
assert circle["success"], circle
assert circle["geometry_count"] == 1, circle
assert circle["solve_status"] == 0, circle
assert circle["fully_constrained"] is True, circle
assert circle["dof"] == 0, circle
sk = doc.getObject(circle["sketch_name"])
assert sk.TypeId == "Sketcher::SketchObject", sk.TypeId
assert abs(sk.Geometry[0].Radius - 7.5) < 1e-9, sk.Geometry[0].Radius
assert abs(sk.Geometry[0].Center.x) < 1e-9, sk.Geometry[0].Center

# Shape-constrained rectangle: closed loop + H/V + width/height leaves two
# translational DoF, so the solver converges without full constraint.
rect = create_sketch(
    doc, "Rect",
    geometry=[
        {"type": "line", "start": [0, 0], "end": [40, 0]},
        {"type": "line", "start": [40, 0], "end": [40, 20]},
        {"type": "line", "start": [40, 20], "end": [0, 20]},
        {"type": "line", "start": [0, 20], "end": [0, 0]},
    ],
    constraints=[
        {"type": "coincident", "geo1": 0, "pos1": 2, "geo2": 1, "pos2": 1},
        {"type": "coincident", "geo1": 1, "pos1": 2, "geo2": 2, "pos2": 1},
        {"type": "coincident", "geo1": 2, "pos1": 2, "geo2": 3, "pos2": 1},
        {"type": "coincident", "geo1": 3, "pos1": 2, "geo2": 0, "pos2": 1},
        {"type": "horizontal", "geo": 0},
        {"type": "vertical", "geo": 1},
        {"type": "horizontal", "geo": 2},
        {"type": "vertical", "geo": 3},
        {"type": "distanceX", "geo": 0, "pos1": 1, "pos2": 2, "value": 40},
        {"type": "distanceY", "geo": 1, "pos1": 1, "pos2": 2, "value": 20},
    ],
)
assert rect["success"], rect
assert rect["geometry_count"] == 4, rect
assert rect["constraint_count"] == 10, rect
assert rect["solve_status"] == 0, rect
assert rect["fully_constrained"] is False, rect
assert rect["dof"] == 2, rect

# A single loose line leaves its full four DoF.
loose = create_sketch(
    doc, "Loose",
    geometry=[{"type": "line", "start": [0, 0], "end": [10, 0]}],
)
assert loose["success"], loose
assert loose["fully_constrained"] is False, loose
assert loose["dof"] == 4, loose

# Arc geometry is accepted and solves.
arc = create_sketch(
    doc, "Arc",
    geometry=[{"type": "arc", "center": [0, 0], "radius": 5,
               "start_angle": 0, "end_angle": 90}],
)
assert arc["success"], arc
assert arc["geometry_count"] == 1, arc
assert arc["solve_status"] == 0, arc

print("NATIVE_SKETCHES_OK", flush=True)