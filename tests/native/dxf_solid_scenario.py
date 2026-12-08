"""Native DXF-to-solid check against real FreeCAD (headless).

A minimal R12 DXF (a 50x30 rectangle of 4 LINEs with a CIRCLE hole in the
middle) must extrude into one valid solid whose volume equals the rectangle
minus the circle, times the height. The imported 2D edges are removed, so the
document keeps only the solid.
"""

import os
import sys
import tempfile

import FreeCAD as App

sys.path.insert(0, ADDON_PATH)
from rpc_server.dxf_solid import dxf_to_solid

DXF = """0
SECTION
2
HEADER
9
$INSUNITS
70
4
0
ENDSEC
0
SECTION
2
ENTITIES
0
LINE
8
0
10
0.0
20
0.0
30
0.0
11
50.0
21
0.0
31
0.0
0
LINE
8
0
10
50.0
20
0.0
30
0.0
11
50.0
21
30.0
31
0.0
0
LINE
8
0
10
50.0
20
30.0
30
0.0
11
0.0
21
30.0
31
0.0
0
LINE
8
0
10
0.0
20
30.0
30
0.0
11
0.0
21
0.0
31
0.0
0
CIRCLE
8
0
10
25.0
20
15.0
30
0.0
40
5.0
0
ENDSEC
0
EOF
"""

path = os.path.join(tempfile.gettempdir(), "native_dxf_solid.dxf")
with open(path, "w", encoding="ascii") as handle:
    handle.write(DXF)

res = dxf_to_solid("native_dxf_solid", path, name="Plate", height=10.0)
assert res.get("success"), res
# Two closed contours (rectangle + circle); the circle is nested as a hole.
assert res.get("closed_regions") == 2, res
assert res.get("open_wires_skipped") == 0, res
solids = res.get("solids", [])
assert len(solids) == 1, solids
# Rectangle 50x30 minus a r=5 circle, extruded 10 mm.
expected = (50.0 * 30.0 - 3.141592653589793 * 5.0 ** 2) * 10.0
assert abs(solids[0]["volume_mm3"] - expected) < 1.0, (solids[0], expected)

doc = App.getDocument("native_dxf_solid")
features = [o for o in doc.Objects if o.TypeId == "Part::Feature"]
assert len(features) == 1, [o.Name for o in doc.Objects]
assert features[0].Shape.isValid(), features[0].Name

print("NATIVE_DXF_SOLID_OK", flush=True)