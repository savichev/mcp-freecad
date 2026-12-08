"""DXF profile import turned into extruded solids."""

import traceback
from typing import Any

# Endpoint proximity (mm) for grouping imported edges into contours.
_GROUP_TOLERANCE = 1e-4
# Degenerate faces below this area are skipped.
_MIN_FACE_AREA = 1e-9


def _group_edges(edges: list[Any], tol: float = _GROUP_TOLERANCE) -> list[dict[str, Any]]:
    """Group edges that share endpoints (contours of the drawing)."""
    groups: list[dict[str, Any]] = []
    for edge in edges:
        points = [vertex.Point for vertex in edge.Vertexes]
        if not points and edge.isClosed():
            points = [edge.valueAt(edge.FirstParameter)]
        placed = False
        for group in groups:
            for point in points:
                for known in group["points"]:
                    if point.distanceToPoint(known) < tol:
                        group["edges"].append(edge)
                        group["points"].extend(points)
                        placed = True
                        break
                if placed:
                    break
            if placed:
                break
        if not placed:
            groups.append({"edges": [edge], "points": list(points)})
    return groups


def _face_with_holes(faces: list[Any]) -> list[list[Any]]:
    """Nest smaller faces contained in bigger ones as holes of the bigger one."""
    faces = sorted(faces, key=lambda face: -face.Area)
    plates: list[list[Any]] = []
    for face in faces:
        center = face.CenterOfMass
        host = None
        for plate in plates:
            outer = plate[0]
            if outer.Area > face.Area and outer.isInside(center, 1e-6, True):
                host = plate
                break
        if host is not None:
            host.append(face)
        else:
            plates.append([face])
    return plates


def dxf_to_solid(
    doc_name: str,
    path: str,
    name: str = "DxfSolid",
    height: float = 10.0,
) -> dict:
    """Import a DXF file and extrude its closed regions into solids.

    The DXF is read with FreeCAD's bundled C++ reader (no ezdxf needed).
    Connected edges form contours; closed contours become faces, faces nested
    inside bigger ones are subtracted as holes, and the result is extruded
    along +Z by ``height`` millimetres. Open contours are skipped and counted.
    The imported 2D edge objects are removed once the solids exist, so the
    document keeps only the solids.
    """
    import FreeCAD
    import Part

    stage = "initialization"
    created: list[str] = []
    try:
        if not isinstance(path, str) or not path:
            return {"success": False, "mutation_outcome": "not_started",
                    "error": "path must be a non-empty string"}
        if not isinstance(name, str) or not name:
            return {"success": False, "mutation_outcome": "not_started",
                    "error": "name must be a non-empty string"}
        if isinstance(height, bool) or not isinstance(height, (int, float)):
            return {"success": False, "mutation_outcome": "not_started",
                    "error": f"height must be a number, got {height!r}"}
        if height <= 0:
            return {"success": False, "mutation_outcome": "not_started",
                    "error": f"height must be positive, got {height}"}

        stage = "document lookup"
        try:
            doc = FreeCAD.getDocument(doc_name)
        except Exception:
            stage = "document creation"
            doc = FreeCAD.newDocument(doc_name)

        stage = "dxf import"
        import importDXF
        from rpc_server.file_transfer import suppress_dxf_dialog
        imported_before = {obj.Name for obj in doc.Objects}
        with suppress_dxf_dialog():
            importDXF.insert(path, doc.Name)
        doc.recompute()
        imported = [obj for obj in doc.Objects if obj.Name not in imported_before]
        if not imported:
            return {"success": False, "mutation_outcome": "not_started",
                    "error": f"DXF '{path}' added no objects to the document"}

        stage = "profile collection"
        edges: list[Any] = []
        for obj in imported:
            shape = getattr(obj, "Shape", None)
            if shape is not None:
                edges.extend(shape.Edges)
        if not edges:
            return {"success": False, "mutation_outcome": "partial_or_unknown",
                    "error": "DXF contains no geometric edges to extrude"}

        stage = "contour building"
        faces: list[Any] = []
        open_wires = 0
        for group in _group_edges(edges):
            try:
                wire = Part.Wire(group["edges"])
                if not wire.isClosed():
                    open_wires += 1
                    continue
                face = Part.Face(wire)
                if face.Area < _MIN_FACE_AREA:
                    open_wires += 1
                    continue
                faces.append(face)
            except Exception:
                open_wires += 1
        if not faces:
            return {"success": False, "mutation_outcome": "partial_or_unknown",
                    "error": "DXF has no closed regions to extrude "
                             f"({open_wires} open contour(s) skipped)"}

        stage = "extrusion"
        solids = []
        for plate in _face_with_holes(faces):
            shape = plate[0]
            for hole in plate[1:]:
                shape = shape.cut(hole)
            solid = shape.extrude(FreeCAD.Vector(0, 0, height))
            # Extruding a face with a hole yields a one-solid CompSolid; keep
            # the plain solid for downstream booleans and FEM.
            if solid.ShapeType == "CompSolid" and len(solid.Solids) == 1:
                solid = solid.Solids[0]
            solids.append(solid)

        stage = "object creation"
        solid_objects = []
        for index, solid in enumerate(solids, start=1):
            obj = doc.addObject("Part::Feature", f"{name}_{index:03d}")
            obj.Shape = solid
            created.append(obj.Name)
            solid_objects.append({"object": obj.Name, "volume_mm3": round(solid.Volume, 3)})

        stage = "cleanup"
        for obj in imported:
            try:
                doc.removeObject(obj.Name)
            except Exception:
                pass
        doc.recompute()

        FreeCAD.Console.PrintMessage(
            f"DXF '{path}' extruded into {len(created)} solid(s) via RPC.\n"
        )
        return {"success": True, "mutation_outcome": "completed",
                "document": doc.Name, "path": path, "height_mm": height,
                "closed_regions": len(faces), "open_wires_skipped": open_wires,
                "solids": solid_objects}
    except Exception as e:
        for obj_name in created:
            try:
                FreeCAD.getDocument(doc_name).removeObject(obj_name)
            except Exception:
                pass
        return {"success": False, "mutation_outcome": "partial_or_unknown",
                "error": f"DXF solid creation failed during {stage}: "
                         f"{type(e).__name__}: {e}",
                "traceback": traceback.format_exc()}