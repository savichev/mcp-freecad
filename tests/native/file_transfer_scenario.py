"""Native file transfer round-trips and document lifecycle (headless)."""

import os
import sys
import tempfile

import FreeCAD as App
import Part

sys.path.insert(0, ADDON_PATH)
from rpc_server.file_transfer import classify_import, export_from, import_into

doc = App.newDocument("native_files")
box = doc.addObject("Part::Feature", "Box")
box.Shape = Part.makeBox(40, 20, 10)
doc.recompute()

with tempfile.TemporaryDirectory() as folder:
    # STEP round-trip: exported solids come back with the same volume.
    step_path = os.path.join(folder, "box.step")
    result = export_from(doc, ["Box"], step_path, None)
    assert result["success"] is True and result["size"] > 0, result
    assert classify_import(step_path) == "cad"

    importer = App.newDocument("native_files_import")
    added = import_into(importer, step_path)
    assert len(added) == 1, added
    imported_shape = importer.getObject(added[0]["name"]).Shape
    assert abs(imported_shape.Volume - 8000.0) < 1e-3, imported_shape.Volume

    # BREP round-trip keeps a single solid.
    brep_path = os.path.join(folder, "box.brep")
    export_from(doc, ["Box"], brep_path, None)
    brep_doc = App.newDocument("native_brep")
    added_brep = import_into(brep_doc, brep_path)
    assert len(added_brep) == 1, added_brep

    # STL export meshes the solid and imports back as a Mesh::Feature.
    stl_path = os.path.join(folder, "box.stl")
    result = export_from(doc, ["Box"], stl_path, None)
    assert result["format"] == "stl" and result["size"] > 0, result
    mesh_doc = App.newDocument("native_mesh")
    added_mesh = import_into(mesh_doc, stl_path)
    assert added_mesh[0]["type_id"] == "Mesh::Feature", added_mesh
    mesh_obj = mesh_doc.getObject(added_mesh[0]["name"])
    assert mesh_obj.Mesh.CountFacets > 0

    # fmt overrides the path extension.
    obj_path = os.path.join(folder, "box.mesh")
    result = export_from(doc, ["Box"], obj_path, "obj")
    assert result["format"] == "obj" and result["path"].endswith(".obj"), result

    # Document lifecycle: saveAs -> save -> close -> reopen.
    model_path = os.path.join(folder, "model.FCStd")
    doc.saveAs(model_path)
    box.Shape = Part.makeBox(50, 20, 10)  # dirty the document
    doc.recompute()
    doc.save()
    App.closeDocument(doc.Name)
    reopened = App.openDocument(model_path)
    assert abs(reopened.getObject("Box").Shape.Volume - 10000.0) < 1e-6

print("NATIVE_FILE_TRANSFER_OK", flush=True)