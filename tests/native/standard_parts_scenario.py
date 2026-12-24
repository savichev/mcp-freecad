"""Native standard-part checks against real FreeCAD (headless).

Generates every kind of standard part and verifies the geometry: valid
single solids with parameter-exact volumes and bounding boxes, the gear
bore actually cut, the bearing envelope holding 2 + ball_count solids,
and a parameter error leaving the document untouched.
"""

import math
import sys
from pathlib import Path

import FreeCAD as App

if str(Path(ADDON_PATH)) not in sys.path:
    sys.path.insert(0, str(ADDON_PATH))

from rpc_server.standard_parts import create_standard_part  # noqa: E402

doc = App.newDocument("native_standard_parts")
try:
    # --- hex_bolt M8x30: shank cylinder + hex head, one solid ---
    res = create_standard_part(doc, "hex_bolt", "Bolt", size="M8",
                               params={"length": 30})
    assert res["success"], res
    assert res["solids"] == 1, res
    bolt = doc.getObject(res["object"])
    assert bolt.Shape.isValid()
    bb = bolt.Shape.BoundBox
    # 30 mm shank + 5.3 mm head; hex across-flats 13 along Y, vertex-to-
    # vertex 13/sqrt(3)*2 along X.
    assert abs(bb.ZLength - 35.3) < 1e-6, bb
    assert abs(bb.YLength - 13.0) < 1e-6, bb
    assert abs(bb.XLength - 2 * 13.0 / math.sqrt(3.0)) < 1e-6, bb
    hex_area = 1.5 * math.sqrt(3.0) * (13.0 / math.sqrt(3.0)) ** 2
    expected = math.pi * 4.0 ** 2 * 30.0 + hex_area * 5.3
    assert abs(bolt.Shape.Volume - expected) < 0.5, bolt.Shape.Volume

    # --- hex_nut M10: hex prism with a through hole ---
    res = create_standard_part(doc, "hex_nut", "Nut", size="M10")
    assert res["success"], res
    nut = doc.getObject(res["object"])
    assert res["solids"] == 1 and nut.Shape.isValid(), res
    nut_hex_area = 1.5 * math.sqrt(3.0) * (16.0 / math.sqrt(3.0)) ** 2
    expected = nut_hex_area * 8.4 - math.pi * 5.0 ** 2 * 8.4
    assert abs(nut.Shape.Volume - expected) < 0.5, nut.Shape.Volume
    assert abs(nut.Shape.BoundBox.YLength - 16.0) < 1e-6

    # --- washer M8: DIN 125A ring ---
    res = create_standard_part(doc, "washer", "Washer", size="M8")
    assert res["success"], res
    washer = doc.getObject(res["object"])
    expected = math.pi * (8.0 ** 2 - 4.2 ** 2) * 1.6
    assert abs(washer.Shape.Volume - expected) < 0.1, washer.Shape.Volume

    # --- spur_gear m=2 z=20 b=8: tip circle is exactly 44 mm ---
    res = create_standard_part(doc, "spur_gear", "Gear",
                               params={"module": 2, "teeth": 20, "width": 8})
    assert res["success"], res
    gear = doc.getObject(res["object"])
    assert res["solids"] == 1 and gear.Shape.isValid(), res
    bb = gear.Shape.BoundBox
    # Even tooth counts put vertices on both axes: the bounding box spans
    # the full tip diameter in X and Y.
    assert abs(bb.XLength - 44.0) < 1e-6, bb
    assert abs(bb.YLength - 44.0) < 1e-6, bb
    assert abs(bb.ZLength - 8.0) < 1e-6, bb

    # --- gear with bore: exactly the bore cylinder is removed ---
    res = create_standard_part(doc, "spur_gear", "GearBored",
                               params={"module": 2, "teeth": 20, "width": 8,
                                       "bore": 10})
    assert res["success"], res
    bored = doc.getObject(res["object"])
    removed = gear.Shape.Volume - bored.Shape.Volume
    assert abs(removed - math.pi * 5.0 ** 2 * 8.0) < 1.0, removed

    # --- coil_spring: wire 2, mean coil 16, free length 60, 8 coils ---
    res = create_standard_part(doc, "coil_spring", "Spring",
                               params={"wire_diameter": 2,
                                       "coil_diameter": 16,
                                       "free_length": 60,
                                       "active_coils": 8})
    assert res["success"], res
    spring = doc.getObject(res["object"])
    assert res["solids"] == 1 and spring.Shape.isValid(), res
    bb = spring.Shape.BoundBox
    # The swept BSpline surfaces make the bounding box control-point based
    # (an overestimate), so check that it covers the nominal envelope
    # instead: helix r=8 plus wire r=1 across, 58 mm helix plus wire ends.
    assert bb.XMin <= -9.0 + 1e-6 and bb.XMax >= 9.0 - 1e-6, bb
    assert bb.YMin <= -9.0 + 1e-6 and bb.YMax >= 9.0 - 1e-6, bb
    assert bb.ZMin <= -1.0 + 1e-6 and bb.ZMax >= 59.0 - 1e-6, bb
    # Wire cross-section * helix length (8 turns of r=8, pitch 7.25).
    helix_length = 8 * math.sqrt((2 * math.pi * 8.0) ** 2 + 7.25 ** 2)
    expected = math.pi * 1.0 ** 2 * helix_length
    assert abs(spring.Shape.Volume - expected) / expected < 0.02, \
        spring.Shape.Volume

    # --- ball_bearing 20x47x14 with 8 balls: 2 rings + 8 balls ---
    res = create_standard_part(doc, "ball_bearing", "Bearing",
                               params={"bore": 20, "outer_diameter": 47,
                                       "width": 14})
    assert res["success"], res
    assert res["solids"] == 10, res
    bearing = doc.getObject(res["object"])
    bb = bearing.Shape.BoundBox
    assert abs(bb.XLength - 47.0) < 1e-6, bb
    assert abs(bb.YLength - 47.0) < 1e-6, bb
    assert abs(bb.ZLength - 14.0) < 1e-6, bb

    # --- i_beam 100x68x7.6x11 over 200 mm ---
    res = create_standard_part(doc, "i_beam", "Beam",
                               params={"height": 100, "flange_width": 68,
                                       "web_thickness": 7.6,
                                       "flange_thickness": 11,
                                       "length": 200})
    assert res["success"], res
    beam = doc.getObject(res["object"])
    assert res["solids"] == 1 and beam.Shape.isValid(), res
    bb = beam.Shape.BoundBox
    assert abs(bb.XLength - 68.0) < 1e-6, bb
    assert abs(bb.YLength - 100.0) < 1e-6, bb
    assert abs(bb.ZLength - 200.0) < 1e-6, bb
    expected = (2 * 68 * 11 + 7.6 * (100 - 2 * 11)) * 200
    assert abs(beam.Shape.Volume - expected) < 1.0, beam.Shape.Volume

    # --- a parameter error raises before any geometry work ---
    count_before = len(doc.Objects)
    try:
        create_standard_part(doc, "hex_bolt", "Bad", size="M7")
        raise AssertionError("expected ValueError for an unknown size")
    except ValueError as exc:
        assert "Unknown size" in str(exc)
    assert len(doc.Objects) == count_before

    print("NATIVE_STANDARD_PARTS_OK")
finally:
    App.closeDocument(doc.Name)