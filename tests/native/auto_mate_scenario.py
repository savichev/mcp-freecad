"""Native auto-mate checks against real FreeCAD (headless).

JointObject imports cleanly under freecadcmd (no GUI needed) and the
assembly solver runs headless, so the full auto-mate flow is exercised end
to end: element classification, joint-type inference, joint creation
(including the pre-solve) and the assembly solve.

Note: a headless Assembly::AssemblyObject reports Type == "" (the GUI
workbench sets "Assembly"), so the joint pre-solve moves the reference2
part; grounding the reference1 parts up front keeps every movement
deterministic.
"""

import sys
from pathlib import Path

import FreeCAD as App
import Part

# JointObject lives in the Assembly workbench module directory.
assembly_mod = Path(App.getHomePath()) / "Mod" / "Assembly"
if str(assembly_mod) not in sys.path:
    sys.path.insert(0, str(assembly_mod))

if str(Path(ADDON_PATH)) not in sys.path:
    sys.path.insert(0, str(ADDON_PATH))

from rpc_server.assembly_joints import ground_component  # noqa: E402
from rpc_server.auto_mate import auto_mate  # noqa: E402

doc = App.newDocument("native_auto_mate")
try:
    asm = doc.addObject("Assembly::AssemblyObject", "Asm")

    # Plate 40x40x10 with a Ø10 through-hole centred at (20, 20).
    plate = doc.addObject("Part::Feature", "Plate")
    plate.Shape = Part.makeBox(40, 40, 10).cut(
        Part.makeCylinder(5, 10, App.Vector(20, 20, 0)))
    # Shaft Ø9.8 x 30, geometry baked at (60, 60, 0) so the solver has work.
    shaft = doc.addObject("Part::Feature", "Shaft")
    shaft.Shape = Part.makeCylinder(4.9, 30, App.Vector(60, 60, 0))
    asm.addObject(plate)
    asm.addObject(shaft)
    doc.recompute()

    # Locate the cylindrical faces by geometry, not by index.
    def cylinder_face(obj):
        for i, face in enumerate(obj.Shape.Faces):
            if face.Surface.TypeId == "Part::GeomCylinder":
                return f"Face{i + 1}"
        raise AssertionError(f"no cylindrical face on {obj.Name}")

    hole_face = cylinder_face(plate)
    shaft_face = cylinder_face(shaft)
    assert hole_face == "Face7" and shaft_face == "Face1"

    # Ground the fixed parts so every mate moves a predictable part.
    grounded = ground_component(doc.Name, "Plate")
    assert grounded["success"], grounded

    # --- cylinder + cylinder -> Revolute, the shaft flies into the hole ---
    res = auto_mate(doc.Name,
                    {"object": "Plate", "element": hole_face},
                    {"object": "Shaft", "element": shaft_face})
    assert res["success"], res
    assert res["joint_type"] == "Revolute"
    assert res["joint_type_inferred"] is True
    assert res["element_kinds"] == {"reference1": "cylinder",
                                    "reference2": "cylinder"}
    assert res["joint_name"] == "AutoMate_Plate_Shaft"
    # The auto-derived vertex is the element itself (canonical origin).
    assert res["reference1"] == {"object": "Plate", "element": hole_face,
                                 "vertex": hole_face}
    assert res["solve_status"] == 0

    joint = doc.getObject(res["joint_name"])
    assert joint is not None and joint.JointType == "Revolute"
    # Joint coordinate systems: hole axis midpoint (20, 20, 5) and the
    # shaft's local axis midpoint (60, 60, 15).
    assert joint.Placement1.Base.distanceToPoint(App.Vector(20, 20, 5)) < 1e-6
    assert joint.Placement2.Base.distanceToPoint(App.Vector(60, 60, 15)) < 1e-6
    # The pre-solve moved the shaft so both origins meet: placement base
    # (20, 20, 5) - (60, 60, 15) = (-40, -40, -10).
    assert shaft.Placement.Base.distanceToPoint(App.Vector(-40, -40, -10)) < 1e-6

    # --- plane + plane -> Fixed: a block lands on the plate top face ---
    block = doc.addObject("Part::Feature", "Block")
    block.Shape = Part.makeBox(10, 10, 5)
    asm.addObject(block)
    doc.recompute()

    def plane_face_by_z(obj, top: bool):
        # Pick the horizontal plane face by its centre-of-gravity height;
        # face orientation vs. surface normal makes normal-matching brittle.
        planes = [(i, face) for i, face in enumerate(obj.Shape.Faces)
                  if face.Surface.TypeId == "Part::GeomPlane"
                  and abs(face.Surface.Axis.z) > 0.999]
        assert planes, f"no horizontal plane face on {obj.Name}"
        i, face = (max if top else min)(planes, key=lambda p: p[1].CenterOfGravity.z)
        return f"Face{i + 1}", face

    top_face, top = plane_face_by_z(plate, top=True)
    bottom_face, _ = plane_face_by_z(block, top=False)
    # The hole is centred, so the top face's centre of gravity is (20, 20, 10).
    assert top.CenterOfGravity.distanceToPoint(App.Vector(20, 20, 10)) < 1e-6

    res = auto_mate(doc.Name,
                    {"object": "Plate", "element": top_face},
                    {"object": "Block", "element": bottom_face})
    assert res["success"], res
    assert res["joint_type"] == "Fixed"
    assert res["element_kinds"] == {"reference1": "plane", "reference2": "plane"}
    assert res["solve_status"] == 0
    fixed = doc.getObject(res["joint_name"])
    assert fixed is not None and fixed.JointType == "Fixed"
    assert fixed.Placement1.Base.distanceToPoint(App.Vector(20, 20, 10)) < 1e-6
    # The block moved from the origin towards the plate top face.
    assert block.Placement.Base.distanceToPoint(App.Vector(0, 0, 0)) > 1e-6

    # --- sphere + sphere -> Ball: the small sphere snaps onto the big one ---
    big = doc.addObject("Part::Feature", "BigSphere")
    big.Shape = Part.makeSphere(5)
    small = doc.addObject("Part::Feature", "SmallSphere")
    small.Shape = Part.makeSphere(3, App.Vector(50, 0, 0))
    asm.addObject(big)
    asm.addObject(small)
    doc.recompute()
    grounded = ground_component(doc.Name, "BigSphere")
    assert grounded["success"], grounded

    res = auto_mate(doc.Name,
                    {"object": "BigSphere", "element": "Face1"},
                    {"object": "SmallSphere", "element": "Face1"})
    assert res["success"], res
    assert res["joint_type"] == "Ball"
    assert res["solve_status"] == 0
    # The small sphere's centre (50, 0, 0) moved onto the big sphere's centre.
    assert small.Placement.Base.distanceToPoint(App.Vector(-50, 0, 0)) < 1e-6

    # --- non-parallel cylinders refuse the Revolute inference ---
    cross = doc.addObject("Part::Feature", "CrossCyl")
    shape = Part.makeCylinder(4, 20)
    shape.rotate(App.Vector(0, 0, 0), App.Vector(0, 1, 0), 90)
    cross.Shape = shape
    asm.addObject(cross)
    doc.recompute()
    objects_before = len(doc.Objects)

    res = auto_mate(doc.Name,
                    {"object": "Plate", "element": hole_face},
                    {"object": "CrossCyl", "element": cylinder_face(cross)})
    assert res["success"] is False
    assert "not parallel" in res["error"]
    assert len(doc.Objects) == objects_before

    # --- explicit joint_type skips the inference ---
    sleeve = doc.addObject("Part::Feature", "Sleeve")
    sleeve.Shape = Part.makeCylinder(4.5, 25, App.Vector(100, 100, 0))
    asm.addObject(sleeve)
    doc.recompute()

    res = auto_mate(doc.Name,
                    {"object": "Plate", "element": hole_face},
                    {"object": "Sleeve", "element": cylinder_face(sleeve)},
                    joint_type="Cylindrical")
    assert res["success"], res
    assert res["joint_type"] == "Cylindrical"
    assert res["joint_type_inferred"] is False
    assert res["solve_status"] == 0
    # Sleeve axis midpoint (100, 100, 12.5) moved onto the hole axis midpoint.
    assert sleeve.Placement.Base.distanceToPoint(
        App.Vector(-80, -80, -7.5)) < 1e-6

    # --- reference errors leave the document untouched ---
    objects_before = len(doc.Objects)
    res = auto_mate(doc.Name,
                    {"object": "Plate", "element": "Face99"},
                    {"object": "Shaft", "element": shaft_face})
    assert res["success"] is False
    assert "not found on 'Plate'" in res["error"]

    res = auto_mate(doc.Name,
                    {"object": "Plate", "element": hole_face},
                    {"object": "Plate", "element": hole_face})
    assert res["success"] is False
    assert "same object" in res["error"]
    assert len(doc.Objects) == objects_before

    print("NATIVE_AUTO_MATE_OK", flush=True)
finally:
    App.closeDocument(doc.Name)