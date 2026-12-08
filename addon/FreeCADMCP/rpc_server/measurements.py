"""Shape measurements for the ``get_mass_properties`` RPC handler.

Pure geometry reporting on ``Part.Shape`` objects: volume, area, centre of
mass, bounding box, inertia matrix and validity flags, plus an optional
pairwise interference check. Mass itself needs a material density, which
documents do not carry by default; callers derive it as volume x density.
"""

from __future__ import annotations

import math
import re
from typing import Any

#: Pairs whose shared volume is at most this (mm^3) count as touching, not
#: interfering; it absorbs recompute noise without flagging real overlaps.
_INTERFERENCE_EPSILON = 1e-9

#: ``Face2`` / ``Edge3`` style sub-element references for measure_angle; the
#: index is 0-based, matching ``Shape.Faces`` / ``Shape.Edges`` and the
#: TechDraw sub-element convention used elsewhere in this server.
_SUBELEMENT_RE = re.compile(r"^(Face|Edge)(\d+)$", re.IGNORECASE)


def _vector_dict(vector: Any) -> dict[str, float]:
    return {"x": float(vector.x), "y": float(vector.y), "z": float(vector.z)}


def _bound_box_dict(box: Any) -> dict[str, float]:
    return {
        "XMin": float(box.XMin), "XMax": float(box.XMax),
        "YMin": float(box.YMin), "YMax": float(box.YMax),
        "ZMin": float(box.ZMin), "ZMax": float(box.ZMax),
        "XLength": float(box.XLength), "YLength": float(box.YLength),
        "ZLength": float(box.ZLength),
    }


def _inertia_rows(matrix: Any) -> list[list[float]]:
    # Base.Matrix.A is a row-major 4x4 tuple; report the 3x3 rotational part.
    a = matrix.A
    return [list(map(float, a[i * 4:i * 4 + 3])) for i in range(3)]


def shape_report(shape: Any) -> dict[str, Any]:
    """Measure one shape; per-field failures degrade instead of aborting."""
    report: dict[str, Any] = {}
    errors: list[str] = []

    def capture(field: str, getter) -> None:
        try:
            report[field] = getter()
        except Exception as exc:
            errors.append(f"{field}: {exc}")

    capture("Volume", lambda: float(shape.Volume))
    capture("Area", lambda: float(shape.Area))
    capture("CenterOfMass", lambda: _vector_dict(shape.CenterOfMass))
    capture("BoundBox", lambda: _bound_box_dict(shape.BoundBox))
    capture("Valid", lambda: bool(shape.isValid()))
    capture("Closed", lambda: bool(shape.isClosed()))
    capture("SolidCount", lambda: len(shape.Solids))
    capture("FaceCount", lambda: len(shape.Faces))
    capture("EdgeCount", lambda: len(shape.Edges))
    capture("VertexCount", lambda: len(shape.Vertexes))
    capture("MatrixOfInertia", lambda: _inertia_rows(shape.MatrixOfInertia))
    if errors:
        report["errors"] = errors
    return report


def interference_pairs(entries: list[tuple[str, Any]]) -> list[dict[str, Any]]:
    """Report overlapping object pairs with shared volume and minimum distance.

    Only pairs that actually overlap are distance-checked, so the expensive
    ``distToShape`` call runs once per interfering pair instead of for every
    combination.
    """
    findings: list[dict[str, Any]] = []
    for i in range(len(entries)):
        for j in range(i + 1, len(entries)):
            name_a, shape_a = entries[i]
            name_b, shape_b = entries[j]
            try:
                common = shape_a.common(shape_b)
                volume = float(common.Volume)
            except Exception as exc:
                findings.append({"objects": [name_a, name_b], "error": str(exc)})
                continue
            if volume <= _INTERFERENCE_EPSILON:
                continue
            entry: dict[str, Any] = {"objects": [name_a, name_b], "common_volume": volume}
            try:
                entry["distance"] = float(shape_a.distToShape(shape_b)[0])
            except Exception:
                pass  # overlap is already the finding; distance is a bonus
            findings.append(entry)
    return findings


def _resolve_shape(doc: Any, name: Any, field: str = "object") -> Any:
    if not isinstance(name, str) or not name:
        raise ValueError(f"{field} must be a non-empty object name, got {name!r}")
    obj = doc.getObject(name)
    if obj is None:
        raise ValueError(f"Object '{name}' not found in document '{doc.Name}'.")
    shape = getattr(obj, "Shape", None)
    if shape is None or shape.isNull():
        raise ValueError(f"Object '{name}' ({obj.TypeId}) has no Shape to measure.")
    return shape


def _point_list(value: Any) -> list[float]:
    return [float(value.x), float(value.y), float(value.z)]


def measure_distance(doc: Any, object1: Any, object2: Any) -> dict[str, Any]:
    """Minimum distance between two object shapes, plus the closest points.

    Read-only; does not modify the document. ``distToShape`` returns one point
    pair per closest feature, so a planar gap can report several pairs.
    """
    shape1 = _resolve_shape(doc, object1, "object1")
    shape2 = _resolve_shape(doc, object2, "object2")
    distance, points, _info = shape1.distToShape(shape2)
    closest: list[list[list[float]]] = []
    for pair in points or []:
        try:
            closest.append([_point_list(pair[0]), _point_list(pair[1])])
        except (TypeError, IndexError, AttributeError):
            continue
    return {
        "success": True,
        "distance": float(distance),
        "object1": object1,
        "object2": object2,
        "closest_points": closest,
    }


def _face_normal(face: Any) -> Any:
    return face.normalAt(0.0, 0.0)


def _edge_tangent(edge: Any) -> Any:
    return edge.tangentAt(edge.FirstParameter)


def _resolve_subelement(shape: Any, ref: Any, owner: str) -> tuple[Any, str]:
    """Resolve a ``Face2``/``Edge3`` reference (0-based) to a shape sub-element."""
    if not isinstance(ref, str):
        raise ValueError(f"subelement must be a string like 'Face2' or 'Edge3', got {ref!r}")
    match = _SUBELEMENT_RE.match(ref.strip())
    if not match:
        raise ValueError(
            f"subelement {ref!r} must look like 'Face2' or 'Edge3' (0-based index)"
        )
    kind = match.group(1).lower()
    index = int(match.group(2))
    items = shape.Faces if kind == "face" else shape.Edges
    if index >= len(items):
        raise ValueError(
            f"subelement {ref!r} is out of range; '{owner}' has {len(items)} "
            f"{kind}s (0..{len(items) - 1})"
        )
    return items[index], kind


def measure_angle(
    doc: Any, object1: Any, object2: Any,
    sub1: Any = None, sub2: Any = None,
) -> dict[str, Any]:
    """Angle in degrees between two objects, via face normals or edge tangents.

    By default the angle is between the normals of each object's first face.
    Passing ``sub1``/``sub2`` (``"Face2"``/``"Edge3"``, 0-based) measures a
    specific sub-element instead: faces contribute their normal, edges their
    tangent. Read-only.
    """
    shape1 = _resolve_shape(doc, object1, "object1")
    shape2 = _resolve_shape(doc, object2, "object2")

    def direction(shape: Any, sub: Any, owner: str) -> tuple[Any, str, Any]:
        if sub is not None:
            item, kind = _resolve_subelement(shape, sub, owner)
            vector = _face_normal(item) if kind == "face" else _edge_tangent(item)
            return vector, f"{kind.capitalize()}{sub}", item
        faces = shape.Faces
        if not faces:
            raise ValueError(f"Object '{owner}' has no faces; pass a subelement")
        return _face_normal(faces[0]), "Face0 (default)", faces[0]

    vec1, ref1, item1 = direction(shape1, sub1, object1)
    vec2, ref2, item2 = direction(shape2, sub2, object2)
    try:
        radians = vec1.getAngle(vec2)
    except Exception as exc:  # degenerate normals
        raise ValueError(f"Could not compute an angle from the references: {exc}") from exc
    return {
        "success": True,
        "angle_degrees": math.degrees(float(radians)),
        "object1": {"name": object1, "reference": ref1, "direction": _point_list(vec1)},
        "object2": {"name": object2, "reference": ref2, "direction": _point_list(vec2)},
    }


def check_interference(doc: Any, object_names: list[str]) -> dict[str, Any]:
    """Report overlapping object pairs with shared volume and minimum distance.

    Read-only; compares every pair of the named objects (at least two) and
    returns only the pairs whose shapes actually overlap, each with its common
    volume and the closest distance between them.
    """
    if not isinstance(object_names, list) or len(object_names) < 2:
        raise ValueError("object_names must list at least two objects to compare")
    entries = [(name, _resolve_shape(doc, name)) for name in object_names]
    findings = interference_pairs(entries)
    return {
        "success": True,
        "objects": list(object_names),
        "pairs_checked": len(object_names) * (len(object_names) - 1) // 2,
        "interfering_pairs": len(findings),
        "findings": findings,
    }


def inspect_model(doc: Any) -> dict[str, Any]:
    """Read-only model report: objects, volumes, bounding boxes, validity.

    Lists every object with its type and, for shapes, the volume, bounding box
    and validity flag; runs the pairwise interference check over the document's
    solids; and reports the drawing pages and FEM analyses the document
    contains. Does not modify the document.
    """
    objects: list[dict[str, Any]] = []
    solid_entries: list[tuple[str, Any]] = []
    for obj in doc.Objects:
        entry: dict[str, Any] = {"name": obj.Name, "type": obj.TypeId}
        label = getattr(obj, "Label", None)
        if label and label != obj.Name:
            entry["label"] = label
        shape = getattr(obj, "Shape", None)
        if shape is not None and not shape.isNull():
            try:
                entry["volume_mm3"] = round(float(shape.Volume), 3)
                box = shape.BoundBox
                entry["bounding_box"] = {
                    "min": [round(box.XMin, 3), round(box.YMin, 3), round(box.ZMin, 3)],
                    "max": [round(box.XMax, 3), round(box.YMax, 3), round(box.ZMax, 3)],
                }
                entry["valid"] = bool(shape.isValid())
            except Exception:
                pass
            if getattr(shape, "Solids", None):
                solid_entries.append((obj.Name, shape))
        objects.append(entry)
    interference = interference_pairs(solid_entries) if len(solid_entries) >= 2 else []
    return {
        "success": True,
        "document": doc.Name,
        "file": getattr(doc, "FileName", "") or None,
        "object_count": len(doc.Objects),
        "objects": objects,
        "interference": interference,
        "drawing_pages": [obj.Name for obj in doc.Objects
                          if obj.TypeId == "TechDraw::DrawPage"],
        "fem_analyses": [obj.Name for obj in doc.Objects
                         if getattr(obj, "TypeId", "") in
                         ("Fem::FemAnalysis", "Fem::FemAnalysisPython")],
    }