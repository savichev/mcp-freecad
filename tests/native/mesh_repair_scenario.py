"""Native mesh-repair checks against real FreeCAD (headless).

Drives check_mesh and repair_mesh through a healthy mesh (repair is a
no-op), a mesh whose hole gets filled, overlapping bodies whose
self-intersections are reported but not repaired, and the selection and
error paths.
"""

import sys
from pathlib import Path

import FreeCAD as App
import Mesh
import MeshPart

if str(Path(ADDON_PATH)) not in sys.path:
    sys.path.insert(0, str(ADDON_PATH))

from rpc_server.mesh_repair import check_mesh, repair_mesh  # noqa: E402


def make_box_mesh(doc, name, placement=None):
    box = doc.addObject("Part::Box", name + "Source")
    box.Length = 20
    box.Width = 10
    box.Height = 5
    if placement is not None:
        box.Placement = placement
    doc.recompute()
    obj = doc.addObject("Mesh::Feature", name)
    obj.Mesh = MeshPart.meshFromShape(Shape=box.Shape, LinearDeflection=0.1,
                                      AngularDeflection=0.5)
    return obj


doc = App.newDocument("native_mesh_repair")
try:
    healthy = make_box_mesh(doc, "Healthy")

    # --- healthy mesh: the check passes and the repair changes nothing ---
    result = check_mesh(doc)
    assert result["ok"] is True, result
    entry = result["objects"][0]
    assert entry["name"] == "Healthy" and entry["issues"] == [], entry
    facets_before = entry["facets"]

    repaired = repair_mesh(doc)
    assert repaired["fixed"] is True, repaired
    report = repaired["meshes"][0]
    assert report["applied"] == ["structural_cleanup"], report
    assert report["after"]["facets"] == facets_before, report

    # --- open mesh: the hole gets filled ---
    open_mesh = make_box_mesh(doc, "Open")
    broken = Mesh.Mesh(open_mesh.Mesh)
    broken.removeFacets([0])
    open_mesh.Mesh = broken

    result = check_mesh(doc, mesh_name="Open")
    assert result["objects"][0]["issues"] == ["open"], result

    repaired = repair_mesh(doc, mesh_name="Open")
    report = repaired["meshes"][0]
    assert report["fixed"] is True, report
    assert "fillupHoles" in " ".join(report["applied"]), report
    assert open_mesh.Mesh.isSolid() is True

    # --- overlapping bodies: self-intersections are reported, not repaired ---
    overlap_a = make_box_mesh(doc, "OverlapA")
    overlap_b = make_box_mesh(
        doc, "OverlapB",
        placement=App.Placement(App.Vector(10, 5, 0), App.Rotation()))
    combined = Mesh.Mesh(overlap_a.Mesh)
    combined.addMesh(overlap_b.Mesh)
    overlap_a.Mesh = combined
    doc.removeObject("OverlapB")

    result = check_mesh(doc, mesh_name="OverlapA")
    entry = result["objects"][0]
    assert "self_intersections" in entry["issues"], entry
    assert entry["self_intersections"] > 0, entry

    repaired = repair_mesh(doc, mesh_name="OverlapA")
    report = repaired["meshes"][0]
    assert report["fixed"] is False, report
    assert "self_intersections" in report["issues_after"], report

    # --- selection and error paths ---
    result = check_mesh(doc, mesh_name="Healthy")
    assert result["objects_checked"] == 1, result

    try:
        check_mesh(doc, mesh_name="Ghost")
    except ValueError as exc:
        assert "Ghost" in str(exc)
    else:
        raise AssertionError("expected ValueError for an unknown mesh")

    print("NATIVE_MESH_REPAIR_OK")
finally:
    App.closeDocument(doc.Name)