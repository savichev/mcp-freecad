"""Native assembly checks against real FreeCAD (headless)."""

import math
import sys

import FreeCAD as App
import Part

sys.path.insert(0, ADDON_PATH)
from rpc_server.assemblies import create_assembly, create_link, set_placement

doc = App.newDocument("native_assemblies")
box = doc.addObject("Part::Feature", "Box")
box.Shape = Part.makeBox(10, 10, 10)
cyl = doc.addObject("Part::Feature", "Cyl")
cyl.Shape = Part.makeCylinder(3, 10)
doc.recompute()

# An App::Part container grouping the two objects.
asm = create_assembly(doc, "Asm", members=["Box", "Cyl"])
assert asm["success"], asm
assert set(asm["members"]) == {"Box", "Cyl"}, asm
group = doc.getObject(asm["assembly_name"])
assert group.TypeId == "App::Part", group.TypeId
assert {o.Name for o in group.Group} == {"Box", "Cyl"}, [o.Name for o in group.Group]

# A placed link copy of the box.
link = create_link(doc, "BoxLink", "Box", position=[30, 0, 0],
                   rotation={"axis": [0, 0, 1], "angle": 90})
assert link["success"], link
link_obj = doc.getObject(link["link_name"])
assert link_obj.TypeId == "App::Link", link_obj.TypeId
assert link_obj.LinkedObject.Name == "Box", link_obj.LinkedObject.Name
assert abs(link_obj.Placement.Base.x - 30) < 1e-9, link_obj.Placement.Base
assert abs(link_obj.Placement.Rotation.Angle - math.radians(90)) < 1e-9

# set_placement moves the box; its rotation is untouched.
moved = set_placement(doc, "Box", position=[5, 5, 0])
assert moved["success"], moved
assert moved["placement"]["base"] == [5.0, 5.0, 0.0], moved["placement"]
assert abs(doc.getObject("Box").Placement.Base.x - 5) < 1e-9

# A rotation-only set_placement keeps the current position.
turned = set_placement(doc, "Cyl", rotation={"axis": [1, 0, 0], "angle": 45})
assert turned["success"], turned
assert abs(turned["placement"]["rotation_angle_deg"] - 45) < 1e-6, turned["placement"]
assert turned["placement"]["base"] == [0.0, 0.0, 0.0], turned["placement"]

print("NATIVE_ASSEMBLIES_OK", flush=True)