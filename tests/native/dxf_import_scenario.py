"""Native DXF import checks against real FreeCAD (headless).

Uses FreeCAD's bundled C++ DXF reader (importDXF.insert) -- no ezdxf needed.
A minimal R12 DXF (a 50x30 rectangle of 4 LINEs plus a CIRCLE, units in mm)
must import as Draft/Part geometry plus its layers.
"""

import os
import sys
import tempfile

import FreeCAD as App

sys.path.insert(0, ADDON_PATH)
from rpc_server.file_transfer import classify_import, import_into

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

doc = App.newDocument("native_dxf")
path = os.path.join(tempfile.gettempdir(), "native_dxf.dxf")
with open(path, "w", encoding="ascii") as handle:
    handle.write(DXF)

# Classification: .dxf is its own family (2D Draft import).
assert classify_import(path) == "dxf", classify_import(path)

added = import_into(doc, path)
assert added, "DXF import added no objects"

# Geometry: 4 LINEs + 1 CIRCLE, no joining -> at least 5 Part::Feature shapes.
# Layer/LayerContainer objects have no Shape attribute, so probe it safely.
geometry = [a for a in added
            if getattr(doc.getObject(a["name"]), "Shape", None) is not None]
assert len(geometry) >= 5, (len(geometry), [a["type_id"] for a in added])
assert all(a["type_id"] == "Part::Feature" for a in geometry), geometry

# The drawing's layers come along (Layer / LayerContainer).
names = [a["name"] for a in added]
assert "Layer" in names or "LayerContainer" in names, names

# An unsupported extension still raises, and now lists .dxf as supported.
try:
    classify_import(__file__)  # a .py file is not an import format
    raise AssertionError("expected ValueError for unsupported extension")
except ValueError as exc:
    assert ".dxf" in str(exc), exc

print("NATIVE_DXF_IMPORT_OK", flush=True)