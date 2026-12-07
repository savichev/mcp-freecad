"""Native Part Design pattern checks against real FreeCAD (headless).

Linear and polar patterns are built in separate documents (a body chains one
pattern from its Tip, so two patterns on one body would interact). Each case
patterns a boss that sits on a base plate, which keeps the result a single
solid; the expected volume is plate + N * (boss volume above the plate).
"""

import math
import sys

import FreeCAD as App

sys.path.insert(0, ADDON_PATH)
from rpc_server.part_design import create_body, create_pad, create_pattern
from rpc_server.sketches import create_sketch

BOSS_R = 3.0
PLATE_LEN = 5.0
BOSS_LEN = 10.0
# A boss of radius BOSS_R and length BOSS_LEN on a plate of PLATE_LEN adds,
# above the plate, a cylinder of BOSS_R and (BOSS_LEN - PLATE_LEN).
BOSS_ABOVE = math.pi * BOSS_R ** 2 * (BOSS_LEN - PLATE_LEN)


def rect(x0, y0, x1, y1):
    pts = [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]
    return [{"type": "line", "start": list(pts[i]), "end": list(pts[(i + 1) % 4])}
            for i in range(4)]


def build(doc, body, plate_pts, boss_center):
    body_res = create_body(doc, body)
    assert body_res["success"], body_res
    plate_sk = create_sketch(doc, "PlateSketch", geometry=rect(*plate_pts),
                             body_name=body)
    assert plate_sk["success"], plate_sk
    plate = create_pad(doc, body, "PlateSketch", PLATE_LEN, name="Plate")
    assert plate["success"], plate
    boss_sk = create_sketch(doc, "BossSketch",
                            geometry=[{"type": "circle", "center": list(boss_center),
                                       "radius": BOSS_R}], body_name=body)
    assert boss_sk["success"], boss_sk
    boss = create_pad(doc, body, "BossSketch", BOSS_LEN, name="Boss")
    assert boss["success"], boss
    return plate, boss


def solids_and_volume(body_obj):
    shape = body_obj.Shape
    return len(shape.Solids), shape.Volume


# --- Linear: plate 0..40, boss at (10,10), pattern along the boss sketch X axis.
doc1 = App.newDocument("native_pat_linear")
build(doc1, "Body", (0, 0, 40, 40), (10, 10))
lp = create_pattern(doc1, "Body", "linear", ["Boss"],
                    direction={"object": "BossSketch", "subelement": "H_Axis"},
                    length=20.0, occurrences=3)
assert lp["success"], lp
assert lp["pattern_type"] == "linear" and lp["occurrences"] == 3, lp
lp_obj = doc1.getObject(lp["feature_name"])
assert lp_obj.TypeId == "PartDesign::LinearPattern", lp_obj.TypeId
assert "Invalid" not in lp_obj.State, lp_obj.State
solids, vol = solids_and_volume(doc1.getObject("Body"))
expected = 40 * 40 * PLATE_LEN + 3 * BOSS_ABOVE
assert solids == 1, (solids, vol)
assert abs(vol - expected) < 1.0, (vol, expected)

# --- Polar: centred plate -20..20, boss at (10,0), 4 around the sketch normal.
doc2 = App.newDocument("native_pat_polar")
build(doc2, "Body", (-20, -20, 20, 20), (10, 0))
pp = create_pattern(doc2, "Body", "polar", ["Boss"],
                    axis={"object": "BossSketch", "subelement": "N_Axis"},
                    angle=360.0, occurrences=4)
assert pp["success"], pp
assert pp["pattern_type"] == "polar" and pp["angle"] == 360.0, pp
pp_obj = doc2.getObject(pp["feature_name"])
assert pp_obj.TypeId == "PartDesign::PolarPattern", pp_obj.TypeId
assert "Invalid" not in pp_obj.State, pp_obj.State
solids, vol = solids_and_volume(doc2.getObject("Body"))
expected = 40 * 40 * PLATE_LEN + 4 * BOSS_ABOVE
assert solids == 1, (solids, vol)
assert abs(vol - expected) < 1.0, (vol, expected)

# --- Validation: a linear pattern without a direction is rejected.
try:
    create_pattern(doc1, "Body", "linear", ["Boss"], length=10.0, occurrences=2)
    raise AssertionError("expected ValueError for missing direction")
except ValueError as exc:
    assert "direction" in str(exc), exc

print("NATIVE_PATTERNS_OK", flush=True)