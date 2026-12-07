"""Native Gmsh FEM meshing check against real FreeCAD (headless).

A Part::Box solid is meshed through the RPC fem_mesh helper (ObjectsFem +
femmesh.gmshtools.GmshTools). The Gmsh binary must be reachable from PATH or
the FEM preferences; without it the scenario fails with Gmsh's own
diagnostics, which is the expected behaviour of the feature.
"""

import sys

import FreeCAD as App

sys.path.insert(0, ADDON_PATH)
from rpc_server.fem_meshing import fem_mesh

doc = App.newDocument("FemMeshNative")
box = doc.addObject("Part::Box", "Box")
box.Length = 20.0
box.Width = 10.0
box.Height = 5.0
doc.recompute()

res = fem_mesh("FemMeshNative", "MeshGmsh", "Box", element_size=2.5, order="1st")
assert res.get("success"), res
assert res.get("node_count", 0) > 100, res
assert res.get("mesh_object") == "MeshGmsh", res
volume = res.get("mesh_volume_mm3")
if volume is not None:
    # A coarse tetrahedral mesh approximates the box volume from inside.
    assert 0.7 * 1000.0 <= volume <= 1000.0, res
print("NATIVE_FEM_MESH_OK")