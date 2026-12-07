"""Shape measurements for the ``get_mass_properties`` RPC handler.

Pure geometry reporting on ``Part.Shape`` objects: volume, area, centre of
mass, bounding box, inertia matrix and validity flags, plus an optional
pairwise interference check. Mass itself needs a material density, which
documents do not carry by default; callers derive it as volume x density.
"""

from __future__ import annotations

from typing import Any

#: Pairs whose shared volume is at most this (mm^3) count as touching, not
#: interfering; it absorbs recompute noise without flagging real overlaps.
_INTERFERENCE_EPSILON = 1e-9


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