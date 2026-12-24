"""Native print-readiness and slicing check against real FreeCAD (headless)."""

import math
import os
import sys
import tempfile

import FreeCAD as App
import Part

sys.path.insert(0, ADDON_PATH)
from rpc_server.printability import check_printability, slice_model

doc = App.newDocument("native_printability")
workdir = tempfile.mkdtemp(prefix="mcp_slice_native_")
try:
    # A clean box on the plate: flat bed contact, vertical walls, 10 mm walls.
    box = doc.addObject("Part::Feature", "Box")
    box.Shape = Part.makeBox(20, 20, 10)
    doc.recompute()
    result = check_printability(doc, object_names=["Box"])
    assert result["success"], result
    assert result["verdict"] == "pass", result
    assert result["ok"] is True, result
    entry = result["objects"][0]
    assert entry["source"] == "shape", entry
    assert abs(entry["bed_contact_area"] - 400.0) < 1e-6, entry
    assert entry["overhangs"]["area"] == 0.0, entry
    assert entry["bounding_box"] == [0.0, 0.0, 0.0, 20.0, 20.0, 10.0], entry
    assert abs(entry["volume"] - 4000.0) < 1e-6, entry
    thickness = entry["wall_thickness"]
    assert thickness is not None and thickness["samples"] > 0, entry
    assert abs(thickness["min"] - 10.0) < 0.05, entry
    assert entry["findings"] == [], entry

    # A cone (wide base, narrow top) is self-supporting: no overhangs.
    cone = doc.addObject("Part::Feature", "Cone")
    cone.Shape = Part.makeCone(10, 5, 20)
    doc.recompute()
    result = check_printability(doc, object_names=["Cone"])
    entry = result["objects"][0]
    assert result["verdict"] == "pass", result
    assert entry["overhangs"]["area"] == 0.0, entry
    assert abs(entry["bed_contact_area"] - math.pi * 100.0) < 5.0, entry
    assert entry["wall_thickness"] is not None, entry

    # An inverted cone (apex down, steep flanks) needs supports.
    inverted = doc.addObject("Part::Feature", "Inverted")
    inverted.Shape = Part.makeCone(0, 15, 10)
    doc.recompute()
    result = check_printability(doc, object_names=["Inverted"])
    entry = result["objects"][0]
    assert result["verdict"] == "warn", result
    assert entry["overhangs"]["area"] > 100.0, entry
    assert any("supports" in f for f in entry["findings"]), entry

    # A wall-thickness minimum turns the box into a failure.
    result = check_printability(doc, object_names=["Box"],
                                min_wall_thickness=30.0)
    assert result["verdict"] == "fail", result
    entry = result["objects"][0]
    assert any("minimum" in f for f in entry["findings"]), entry

    # An existing mesh object is checked without tessellation or ray casts.
    import MeshPart
    mesh_obj = doc.addObject("Mesh::Feature", "Printed")
    mesh_obj.Mesh = MeshPart.meshFromShape(Shape=Part.makeBox(20, 20, 10),
                                           LinearDeflection=0.1)
    doc.recompute()
    result = check_printability(doc, object_names=["Printed"])
    entry = result["objects"][0]
    assert result["verdict"] == "pass", result
    assert entry["source"] == "mesh", entry
    assert entry["wall_thickness"] is None, entry

    # Input validation fails fast.
    try:
        check_printability(doc, overhang_angle=0)
        raise AssertionError("expected ValueError for overhang_angle=0")
    except ValueError as exc:
        assert "overhang_angle" in str(exc), exc

    # DXF slice of the box: one square ring, exact area and perimeter.
    section = slice_model(doc, "Box", 5.0, "dxf",
                          os.path.join(workdir, "box.dxf"))
    assert section["success"], section
    assert section["mutation_outcome"] == "completed", section
    assert section["wires"] == 1, section
    assert abs(section["area"] - 400.0) < 1e-6, section
    assert abs(section["perimeter"] - 80.0) < 1e-6, section
    content = open(section["path"], encoding="ascii").read()
    assert section["size"] == len(content.encode("ascii")), section
    assert content.count("0\nLINE\n") == 4, section
    assert "AC1014" in content and "SLICE" in content, section

    # A circular section keeps its exact (unsliced-mesh) area.
    cylinder = doc.addObject("Part::Feature", "Cylinder")
    cylinder.Shape = Part.makeCylinder(10, 10)
    doc.recompute()
    section = slice_model(doc, "Cylinder", 5.0, "dxf",
                          os.path.join(workdir, "cyl.dxf"))
    assert section["wires"] == 1, section
    assert abs(section["area"] - math.pi * 100.0) < 0.01, section
    assert abs(section["perimeter"] - 2 * math.pi * 10.0) < 0.01, section

    # A holed plate: even-odd nesting subtracts the hole from the outline.
    plate = doc.addObject("Part::Feature", "Plate")
    plate.Shape = Part.makeBox(40, 40, 10).cut(
        Part.makeCylinder(10, 10, App.Vector(20, 20, 0)))
    doc.recompute()
    section = slice_model(doc, "Plate", 5.0, "svg",
                          os.path.join(workdir, "plate.svg"))
    assert section["format"] == "svg", section
    assert section["wires"] == 2, section
    expected_area = 40.0 * 40.0 - math.pi * 100.0
    assert abs(section["area"] - expected_area) < 0.01, section
    svg = open(section["path"], encoding="ascii").read()
    assert svg.startswith("<svg "), section
    assert svg.count("<polyline ") == 2, section

    # Cutting above the object, or a mesh-only object, is refused.
    try:
        slice_model(doc, "Box", 50.0)
        raise AssertionError("expected ValueError for a miss")
    except ValueError as exc:
        assert "does not cut" in str(exc), exc
    try:
        slice_model(doc, "Printed", 5.0)
        raise AssertionError("expected ValueError for a mesh object")
    except ValueError as exc:
        assert "no Shape" in str(exc), exc

    print("NATIVE_PRINTABILITY_OK", flush=True)
finally:
    App.closeDocument(doc.Name)
    import shutil
    shutil.rmtree(workdir, ignore_errors=True)