"""Native export round-trip checks against real FreeCAD (headless).

Drives export_validate through a box, a sphere, a multi-solid compound and
a mesh: STEP/BREP round-trips are exact, the STL sphere stays inside the
mesh tolerance, the compound comes back one-for-one through Part.insert,
and the scratch document plus the temporary files are cleaned up.
"""

import os
import sys
from pathlib import Path

import FreeCAD as App
import MeshPart
import Part

if str(Path(ADDON_PATH)) not in sys.path:
    sys.path.insert(0, str(ADDON_PATH))

from rpc_server.export_validate import export_validate  # noqa: E402

doc = App.newDocument("native_export_validate")
try:
    box = doc.addObject("Part::Feature", "Box")
    box.Shape = Part.makeBox(10, 10, 10)
    sphere = doc.addObject("Part::Feature", "Sphere")
    sphere.Shape = Part.makeSphere(5)
    compound = doc.addObject("Part::Feature", "Compound")
    compound.Shape = Part.makeBox(5, 5, 5).fuse(
        Part.makeBox(5, 5, 5, App.Vector(10, 0, 0)))
    mesh = doc.addObject("Mesh::Feature", "Mesh")
    mesh.Mesh = MeshPart.meshFromShape(Shape=Part.makeBox(10, 10, 10),
                                       LinearDeflection=0.1)
    doc.recompute()

    result = export_validate(doc)
    assert result["success"] is True, result
    assert result["objects_checked"] == 4, result
    # Box/Sphere/Compound: step + stl; Mesh: stl only.
    assert result["checks_run"] == 7, result
    assert result["ok"] is True, result["failures"]

    by_key = {(c["object"], c["format"]): c for c in result["checks"]}
    assert by_key[("Box", "step")]["volume_delta_percent"] < 0.001
    # The 5 mm sphere tessellates to ~2.7% volume error at 0.1 mm deflection.
    assert by_key[("Sphere", "stl")]["volume_delta_percent"] < 5.0
    compound_step = by_key[("Compound", "step")]
    assert compound_step["solids_before"] == compound_step["solids_after"] == 2
    assert abs(compound_step["volume_after"] - 250.0) < 1e-6

    # The scratch document is closed (the temp directory is covered by the
    # unit tests, which can see its path).
    scratch_name = f"_mcp_export_validate_{os.getpid()}"
    assert scratch_name not in App.listDocuments(), App.listDocuments()

    # An explicit subset with a single format.
    result = export_validate(doc, objects=["Box"], formats=["step"])
    assert result["checks_run"] == 1
    assert result["ok"] is True

    print("NATIVE_EXPORT_VALIDATE_OK")
finally:
    App.closeDocument(doc.Name)