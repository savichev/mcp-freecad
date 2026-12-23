"""Native model-audit checks against real FreeCAD (headless).

Drives audit_model through a clean document (pass), two interfering
bodies (fail) and an open mesh (warn).
"""

import sys
from pathlib import Path

import FreeCAD as App
import MeshPart
import Part

if str(Path(ADDON_PATH)) not in sys.path:
    sys.path.insert(0, str(ADDON_PATH))

from rpc_server.model_audit import audit_model  # noqa: E402

doc = App.newDocument("native_model_audit")
try:
    # --- clean document: healthy shape and healthy mesh -> pass ---
    box = doc.addObject("Part::Feature", "Box")
    box.Shape = Part.makeBox(20, 10, 5)
    mesh_obj = doc.addObject("Mesh::Feature", "Mesh")
    mesh_obj.Mesh = MeshPart.meshFromShape(Shape=box.Shape,
                                           LinearDeflection=0.1,
                                           AngularDeflection=0.5)
    doc.recompute()

    result = audit_model(doc)
    assert result["verdict"] == "pass", result
    assert result["ok"] is True
    assert result["checks"]["shapes"] == {"checked": 1, "healthy": 1}, result
    assert result["checks"]["meshes"] == {"checked": 1, "healthy": 1}, result
    assert result["checks"]["model"]["object_count"] == 2, result

    # --- interfering bodies: overlapping solids -> fail ---
    doc.removeObject(box.Name)
    doc.removeObject(mesh_obj.Name)
    first = doc.addObject("Part::Feature", "First")
    first.Shape = Part.makeBox(10, 10, 10)
    second = doc.addObject("Part::Feature", "Second")
    second.Shape = Part.makeBox(10, 10, 10, App.Vector(5, 5, 0))
    doc.recompute()

    result = audit_model(doc)
    assert result["verdict"] == "fail", result
    interference = [f for f in result["findings"]
                    if f["check"] == "interference"]
    assert len(interference) == 1, result
    assert "First and Second" in interference[0]["message"], interference
    assert result["checks"]["interference"]["interfering_pairs"] == 1, result

    # --- open mesh: a mesh with a hole -> warn, not fail ---
    doc.removeObject(first.Name)
    doc.removeObject(second.Name)
    open_mesh = doc.addObject("Mesh::Feature", "OpenMesh")
    # The Mesh property hands out an immutable copy, so punch the hole
    # before assigning.
    mesh = MeshPart.meshFromShape(Shape=Part.makeBox(10, 10, 10),
                                  LinearDeflection=0.1,
                                  AngularDeflection=0.5)
    mesh.removeFacets([0])
    open_mesh.Mesh = mesh
    doc.recompute()

    result = audit_model(doc)
    assert result["verdict"] == "warn", result
    mesh_findings = [f for f in result["findings"] if f["check"] == "mesh"]
    assert len(mesh_findings) == 1, result
    assert "open" in mesh_findings[0]["message"], mesh_findings
    assert result["checks"]["meshes"] == {"checked": 1, "healthy": 0}, result

    print("NATIVE_MODEL_AUDIT_OK")
finally:
    App.closeDocument(doc.Name)