"""Native CAM profile check against real FreeCAD (headless).

A box solid gets a Profile operation computed by the CAM kernel and posted
to G-code through the fanuc post processor; the toolpath must be non-empty
and the G-code file must contain real G-code commands.
"""

import os
import sys
import tempfile

import FreeCAD as App

sys.path.insert(0, ADDON_PATH)
from rpc_server.cam import cam_profile

doc = App.newDocument("native_cam_profile")
box = doc.addObject("Part::Box", "Box")
box.Length = 50.0
box.Width = 30.0
box.Height = 10.0
doc.recompute()

gcode_path = os.path.join(tempfile.gettempdir(), "native_cam_profile.nc")
res = cam_profile("native_cam_profile", "Box", name="NativeCam",
                  tool_diameter=6.0, path=gcode_path)
assert res.get("success"), res
assert res["toolpath"]["segments"] > 0, res
assert os.path.getsize(gcode_path) > 0, res
with open(gcode_path, encoding="utf-8") as handle:
    gcode = handle.read()
assert "G1" in gcode or "G0" in gcode, gcode[:200]
# The job and the operation live in the document.
assert doc.getObject(res["job"]) is not None, res
assert doc.getObject(res["operation"]) is not None, res

os.remove(gcode_path)
print("NATIVE_CAM_PROFILE_OK", flush=True)