"""File import/export dispatch for the RPC server.

Import and export paths live on the machine running FreeCAD (the addon
process), not on the MCP client. Formats are dispatched by file extension:
CAD kernel formats (STEP/IGES/BREP) carry solids and keep a feature tree,
DXF files carry 2D geometry as Draft objects (plus their layers), and mesh
formats (STL/OBJ/3MF/PLY) carry triangulated geometry.
"""

from __future__ import annotations

import contextlib
import os
from typing import Any

#: Extension -> (family, import helper name). The helper names are resolved
#: lazily so the module loads without FreeCAD installed.
_CAD_IMPORT_EXTENSIONS = {".step", ".stp", ".iges", ".igs", ".brep"}
_DXF_IMPORT_EXTENSIONS = {".dxf"}
_MESH_IMPORT_EXTENSIONS = {".stl", ".obj", ".3mf", ".ply"}

#: Export format -> extension written when ``format`` overrides the path.
_EXPORT_FORMAT_EXTENSIONS = {
    "step": ".step", "stp": ".step", "iges": ".iges", "igs": ".iges",
    "brep": ".brep", "stl": ".stl", "obj": ".obj", "3mf": ".3mf",
}
_CAD_EXPORT_EXTENSIONS = {".step", ".stp", ".iges", ".igs", ".brep"}
_MESH_EXPORT_EXTENSIONS = {".stl", ".obj", ".3mf"}

#: Linear deflection (mm) used when converting solids to meshes for export.
_DEFAULT_MESH_LINEAR_DEFLECTION = 0.1


def classify_import(path: str) -> str:
    """Return "cad", "dxf" or "mesh" for *path*, raising on unsupported files."""
    if not os.path.isfile(path):
        raise ValueError(f"File not found: {path}")
    extension = os.path.splitext(path)[1].lower()
    if extension in _CAD_IMPORT_EXTENSIONS:
        return "cad"
    if extension in _DXF_IMPORT_EXTENSIONS:
        return "dxf"
    if extension in _MESH_IMPORT_EXTENSIONS:
        return "mesh"
    raise ValueError(
        f"Unsupported import format '{extension or path}'; supported: "
        f"{', '.join(sorted(_CAD_IMPORT_EXTENSIONS | _DXF_IMPORT_EXTENSIONS | _MESH_IMPORT_EXTENSIONS))}. "
        "For .FCStd documents use reload_document, for other formats use execute_code."
    )


def _resolve_export(path: str, fmt: str | None) -> tuple[str, str]:
    """Return ``(target path, extension)`` with ``fmt`` overriding the path."""
    if not path:
        raise ValueError("path must not be empty")
    extension = os.path.splitext(path)[1].lower()
    if fmt is not None:
        fmt = fmt.lower()
        if fmt not in _EXPORT_FORMAT_EXTENSIONS:
            raise ValueError(
                f"Unsupported format '{fmt}'; use one of: "
                f"{', '.join(sorted(_EXPORT_FORMAT_EXTENSIONS))}"
            )
        target_extension = _EXPORT_FORMAT_EXTENSIONS[fmt]
        path = os.path.splitext(path)[0] + target_extension
        return path, target_extension
    if extension in _CAD_EXPORT_EXTENSIONS | _MESH_EXPORT_EXTENSIONS:
        return path, extension
    raise ValueError(
        f"Cannot infer an export format from '{path}'; pass an absolute path with "
        f"one of {', '.join(sorted(_CAD_EXPORT_EXTENSIONS | _MESH_EXPORT_EXTENSIONS))} "
        "or set format explicitly."
    )


@contextlib.contextmanager
def suppress_dxf_dialog():
    """Temporarily silence the modal DXF import dialog.

    ``importDXF.insert`` shows a modal dialog in the GUI whenever the Draft
    ``dxfShowDialog`` preference is on (the default), and an RPC-driven import
    has no user to answer it — the GUI thread would block until someone clicks
    the dialog on the FreeCAD machine. The preference is restored afterwards,
    so manual imports in the GUI keep behaving as configured.
    """
    # The preference store only exists in a real FreeCAD process; in headless
    # test stubs (or an odd build) there is no dialog to suppress, so the whole
    # guard degrades to a no-op instead of failing the import.
    try:
        import FreeCAD

        group = FreeCAD.ParamGet("User parameter:BaseApp/Preferences/Mod/Draft")
        previous = group.GetBool("dxfShowDialog", True)
        group.SetBool("dxfShowDialog", False)
    except Exception:
        yield
        return
    try:
        yield
    finally:
        try:
            group.SetBool("dxfShowDialog", previous)
        except Exception:
            pass


def import_into(doc: Any, path: str) -> list[dict[str, str]]:
    """Import a file into *doc* and report the objects it added."""
    family = classify_import(path)
    existing = {o.Name for o in doc.Objects}
    if family == "cad":
        if path.lower().endswith(".brep"):
            import Part
            Part.insert(path, doc.Name)
        else:
            import Import
            Import.insert(path, doc.Name)
    elif family == "dxf":
        # FreeCAD's bundled C++ DXF reader; no ezdxf dependency. Creates Draft
        # geometry plus a Layer/LayerContainer for the drawing's layers.
        import importDXF
        with suppress_dxf_dialog():
            importDXF.insert(path, doc.Name)
    else:
        import Mesh
        Mesh.insert(path, doc.Name)
    doc.recompute()
    added = []
    for obj in doc.Objects:
        if obj.Name not in existing:
            added.append({"name": obj.Name, "type_id": obj.TypeId})
    if not added:
        raise ValueError(f"Importing '{path}' added no objects to the document")
    return added


def _shape_objects(doc: Any, obj_names: list[str]) -> list[Any]:
    objects = []
    for name in obj_names:
        obj = doc.getObject(name)
        if obj is None:
            raise ValueError(f"Object '{name}' not found in document '{doc.Name}'")
        if getattr(obj, "Shape", None) is None:
            raise ValueError(
                f"Object '{name}' ({obj.TypeId}) has no Shape; export works on "
                "Part shapes and Mesh::Feature objects"
            )
        objects.append(obj)
    return objects


def _collect_mesh_objects(doc: Any, obj_names: list[str]) -> tuple[list[Any], list[Any]]:
    """Split named objects into (shape objects, mesh objects)."""
    shapes: list[Any] = []
    meshes: list[Any] = []
    for name in obj_names:
        obj = doc.getObject(name)
        if obj is None:
            raise ValueError(f"Object '{name}' not found in document '{doc.Name}'")
        type_id = getattr(obj, "TypeId", "")
        if type_id.startswith("Mesh::") or hasattr(obj, "Mesh"):
            meshes.append(obj)
        elif getattr(obj, "Shape", None) is not None:
            shapes.append(obj)
        else:
            raise ValueError(
                f"Object '{name}' ({type_id}) has neither a Shape nor a Mesh"
            )
    return shapes, meshes


def _export_as_mesh(doc: Any, shapes: list[Any], meshes: list[Any], target: str) -> None:
    import Mesh
    import MeshPart

    temporary: list[str] = []
    try:
        # Solids cannot be triangulated by Mesh.export directly; mesh them
        # into temporary document objects, export, then remove the temporaries.
        for index, obj in enumerate(shapes):
            mesh = MeshPart.meshFromShape(
                Shape=obj.Shape, LinearDeflection=_DEFAULT_MESH_LINEAR_DEFLECTION
            )
            feature = doc.addObject("Mesh::Feature", f"_mcp_export_mesh_{index}")
            feature.Mesh = mesh
            temporary.append(feature.Name)
            meshes.append(feature)
        Mesh.export(meshes, target)
    finally:
        for name in temporary:
            obj = doc.getObject(name)
            if obj is not None:
                try:
                    doc.removeObject(name)
                except Exception:
                    pass


def export_from(doc: Any, obj_names: list[str], path: str, fmt: str | None = None) -> dict[str, Any]:
    """Export named objects to *path* and report the written file."""
    if not obj_names:
        raise ValueError("obj_names must contain at least one object name")
    target, extension = _resolve_export(path, fmt)
    shapes, meshes = _collect_mesh_objects(doc, obj_names)
    if extension in _CAD_EXPORT_EXTENSIONS:
        if not shapes:
            raise ValueError(
                f"Export to '{extension}' needs Part shapes; the selected objects "
                "are meshes only"
            )
        import Part
        Part.export(shapes, target)
    else:
        if not shapes and not meshes:
            raise ValueError("No exportable objects selected")
        _export_as_mesh(doc, shapes, meshes, target)
    size = os.path.getsize(target)
    if size == 0:
        raise ValueError(f"Export produced an empty file at {target}")
    return {
        "success": True,
        "path": target,
        "size": size,
        "format": extension.lstrip("."),
        "objects": list(obj_names),
        "mutation_outcome": "completed",
    }


def export_dxf(doc: Any, obj_names: list[str], path: str | None) -> dict[str, Any]:
    """Export document objects to a DXF file via FreeCAD's bundled exporter.

    Accepts Draft geometry and Part shapes (wires and edges become DXF
    entities); groups contribute their contents. ``path`` follows the usual
    rules: absolute, document-relative, or omitted for a temporary file whose
    path is reported back.
    """
    from rpc_server.drawings import resolve_export_path

    if not isinstance(obj_names, list) or not obj_names:
        raise ValueError("object_names must be a non-empty list of object names")
    objects = _shape_objects(doc, obj_names)
    target = resolve_export_path(path, doc, ".dxf")
    import importDXF
    importDXF.export(objects, target)
    size = os.path.getsize(target)
    if size == 0:
        raise ValueError(f"DXF export produced an empty file at {target}")
    return {
        "success": True,
        "objects": [obj.Name for obj in objects],
        "path": target,
        "size": size,
        "mutation_outcome": "completed",
    }