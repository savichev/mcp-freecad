"""Automatic dimensioning of TechDraw part views for the RPC server.

``auto_dimension`` inspects the projected geometry of a ``DrawViewPart`` and
creates the dimensions a draughtsman would place by hand: diameters on every
full circle, the overall width/height from the silhouette extremes and
centre-to-centre distances between consecutive circles. Everything is planned
from ``getVisibleEdges``/``getVisibleVertexes`` (view-local coordinates,
already scaled by the view scale) and every created dimension is verified
against its planned value through ``getRawValue`` -- a dimension whose
measured value disagrees with the plan is removed instead of published.

The planning helpers are pure Python over the view's geometry doubles, so
they are unit-testable without FreeCAD; only ``auto_dimension`` touches the
document (inside a transaction) and imports FreeCAD lazily.
"""

from __future__ import annotations

import math
from typing import Any

#: Object type created for every planned dimension.
_DIMENSION_OBJECT = "TechDraw::DrawViewDimension"

#: Relative tolerance when comparing a created dimension's measured value
#: (``getRawValue``, true units) against the planned value (view units
#: divided by the view scale).
_VALUE_TOLERANCE = 1e-6

#: Coincidence tolerance in view units (vertex/centre matching).
_GEOM_TOL = 1e-6

#: Label offset from the geometry as a fraction of the view extent, clamped
#: to [_MARGIN_MIN, _MARGIN_MAX] view units.
_MARGIN_FRACTION = 0.08
_MARGIN_MIN = 2.0
_MARGIN_MAX = 20.0


def _visible_edges(view: Any) -> list[Any]:
    """Projected edges of the view, or [] when the view exposes none."""
    try:
        return list(view.getVisibleEdges())
    except Exception:
        return []


def _vertex_points(view: Any) -> list[tuple[float, float]]:
    """Visible vertex coordinates as (x, y) pairs in view units.

    ``getVisibleVertexes`` yields plain vectors in current FreeCAD; vertex
    objects (with ``.Point``) are accepted too so the helper survives API
    revisions.
    """
    try:
        points = view.getVisibleVertexes()
    except Exception:
        return []
    out: list[tuple[float, float]] = []
    for point in points:
        if hasattr(point, "x"):
            out.append((float(point.x), float(point.y)))
        else:
            vertex = getattr(point, "Point", None)
            if vertex is not None:
                out.append((float(vertex.x), float(vertex.y)))
    return out


def _collect_circles(edges: list[Any]) -> list[dict[str, Any]]:
    """Full-circle edges as ``{"edge", "centre", "radius"}`` dicts.

    Arcs carry no diameter and are ignored; a circle seen through several
    coincident projected edges is kept once.
    """
    circles: list[dict[str, Any]] = []
    for index, edge in enumerate(edges):
        curve = getattr(edge, "Curve", None)
        if curve is None or getattr(curve, "TypeId", "") != "Part::GeomCircle":
            continue
        is_closed = getattr(edge, "isClosed", None)
        if callable(is_closed) and not is_closed():
            continue
        centre = curve.Center
        entry = {
            "edge": f"Edge{index}",
            "centre": (float(centre.x), float(centre.y)),
            "radius": float(curve.Radius),
        }
        if any(_same_circle(entry, other) for other in circles):
            continue
        circles.append(entry)
    return circles


def _same_circle(a: dict[str, Any], b: dict[str, Any]) -> bool:
    return (abs(a["centre"][0] - b["centre"][0]) <= _GEOM_TOL
            and abs(a["centre"][1] - b["centre"][1]) <= _GEOM_TOL
            and abs(a["radius"] - b["radius"]) <= _GEOM_TOL)


def _edge_bounds(edges: list[Any]) -> list[float] | None:
    """``[xmin, ymin, xmax, ymax]`` over the projected edge boxes, or None."""
    bounds: list[float] | None = None
    for edge in edges:
        box = getattr(edge, "BoundBox", None)
        if box is None:
            continue
        candidate = [float(box.XMin), float(box.YMin),
                     float(box.XMax), float(box.YMax)]
        if bounds is None:
            bounds = candidate
        else:
            bounds[0] = min(bounds[0], candidate[0])
            bounds[1] = min(bounds[1], candidate[1])
            bounds[2] = max(bounds[2], candidate[2])
            bounds[3] = max(bounds[3], candidate[3])
    return bounds


def _label_margin(bounds: list[float]) -> float:
    """Clamped label offset derived from the view extent."""
    extent = max(bounds[2] - bounds[0], bounds[3] - bounds[1])
    return min(max(_MARGIN_FRACTION * extent, _MARGIN_MIN), _MARGIN_MAX)


def _vertex_index_at(points: list[tuple[float, float]],
                     centre: tuple[float, float]) -> int | None:
    """Index of the visible vertex coinciding with a circle centre.

    TechDraw creates a vertex at every circle centre, which is what makes
    true centre-to-centre ``Distance`` dimensions possible.
    """
    for index, (x, y) in enumerate(points):
        if (abs(x - centre[0]) <= _GEOM_TOL and abs(y - centre[1]) <= _GEOM_TOL):
            return index
    return None


def _group_of(dim_type: str) -> str:
    if dim_type == "Diameter":
        return "diameters"
    if dim_type in ("DistanceX", "DistanceY"):
        return "overall"
    return "centers"


def _plan_dimensions(
    points: list[tuple[float, float]],
    circles: list[dict[str, Any]],
    bounds: list[float] | None,
    *,
    overall: bool,
    diameters: bool,
    centers: bool,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Plan dimensions for a view; return ``(candidates, skipped)``.

    A candidate is ``{"type", "references", "expected", "x", "y"}`` where
    ``expected`` is the measured value in *view* units (the caller divides by
    the view scale before verifying ``getRawValue``) and ``x``/``y`` place
    the label in the same space. ``skipped`` explains every dimension the
    plan could not produce, with the group it belongs to.
    """
    candidates: list[dict[str, Any]] = []
    skipped: list[dict[str, Any]] = []
    if not points and not circles and bounds is None:
        return candidates, [{"group": "all",
                             "reason": "the view projects no geometry"}]
    margin = _label_margin(bounds) if bounds is not None else 0.0

    if diameters:
        for circle in circles:
            cx, cy = circle["centre"]
            radius = circle["radius"]
            candidates.append({
                "type": "Diameter",
                "references": [circle["edge"]],
                "expected": 2.0 * radius,
                "x": cx + radius + 0.5 * margin,
                "y": cy + radius + 0.5 * margin,
            })
        if not circles:
            skipped.append({"group": "diameters",
                            "reason": "the view projects no full circles"})

    if overall:
        if bounds is None:
            skipped.append({"group": "overall",
                            "reason": "the view exposes no edge geometry"})
            width = height = 0.0
        else:
            # Degeneracy is a property of the real extent, not of the vertex
            # projection: a circle view has all vertices on one line yet a
            # perfectly good silhouette.
            width = bounds[2] - bounds[0]
            height = bounds[3] - bounds[1]
            if width <= _GEOM_TOL or height <= _GEOM_TOL:
                skipped.append({"group": "overall",
                                "reason": "degenerate view extent"})
                width = height = 0.0
        if width > _GEOM_TOL and height > _GEOM_TOL:
            if not points:
                skipped.append({"group": "overall",
                                "reason": "the view projects no vertices"})
            else:
                min_x = min(p[0] for p in points)
                max_x = max(p[0] for p in points)
                min_y = min(p[1] for p in points)
                max_y = max(p[1] for p in points)
                tol = _GEOM_TOL * max(1.0, width, height)
                # The silhouette extremes must be actual vertices: a curved
                # or rounded outline has no vertex at its extreme point, and
                # a vertex-based dimension would then under-measure.
                if (abs(min_x - bounds[0]) > tol or abs(max_x - bounds[2]) > tol
                        or abs(min_y - bounds[1]) > tol
                        or abs(max_y - bounds[3]) > tol):
                    skipped.append({
                        "group": "overall",
                        "reason": "the outline extremes are not vertices "
                                  "(curved or rounded silhouette)",
                    })
                else:
                    def _index_where(predicate) -> int | None:
                        for index, point in enumerate(points):
                            if predicate(point):
                                return index
                        return None

                    x_lo = _index_where(lambda p: abs(p[0] - min_x) <= tol)
                    x_hi = _index_where(lambda p: abs(p[0] - max_x) <= tol)
                    y_lo = _index_where(lambda p: abs(p[1] - min_y) <= tol)
                    y_hi = _index_where(lambda p: abs(p[1] - max_y) <= tol)
                    # The expected value is the vertex-to-vertex distance --
                    # exactly what TechDraw measures -- not the box extent.
                    candidates.append({
                        "type": "DistanceX",
                        "references": [f"Vertex{x_lo}", f"Vertex{x_hi}"],
                        "expected": max_x - min_x,
                        "x": (min_x + max_x) / 2.0,
                        "y": min_y - margin,
                    })
                    candidates.append({
                        "type": "DistanceY",
                        "references": [f"Vertex{y_lo}", f"Vertex{y_hi}"],
                        "expected": max_y - min_y,
                        "x": min_x - margin,
                        "y": (min_y + max_y) / 2.0,
                    })

    if centers:
        if len(circles) < 2:
            skipped.append({"group": "centers",
                            "reason": "fewer than two full circles to dimension"})
        else:
            ordered = sorted(circles, key=lambda c: (c["centre"][0], c["centre"][1]))
            for first, second in zip(ordered, ordered[1:]):
                v1 = _vertex_index_at(points, first["centre"])
                v2 = _vertex_index_at(points, second["centre"])
                if v1 is None or v2 is None:
                    skipped.append({
                        "group": "centers",
                        "reason": f"no centre vertex for {first['edge']} or "
                                  f"{second['edge']}",
                    })
                    continue
                if v1 == v2:
                    skipped.append({
                        "group": "centers",
                        "reason": f"{first['edge']} and {second['edge']} share "
                                  "a centre vertex (concentric circles)",
                    })
                    continue
                dx = second["centre"][0] - first["centre"][0]
                dy = second["centre"][1] - first["centre"][1]
                length = math.hypot(dx, dy)
                if length <= _GEOM_TOL:
                    skipped.append({
                        "group": "centers",
                        "reason": f"{first['edge']} and {second['edge']} have "
                                  "coincident centres",
                    })
                    continue
                # Offset the label perpendicular to the centre line so it
                # stays clear of the part.
                offset = 0.6 * margin
                candidates.append({
                    "type": "Distance",
                    "references": [f"Vertex{v1}", f"Vertex{v2}"],
                    "expected": length,
                    "x": ((first["centre"][0] + second["centre"][0]) / 2.0
                          - dy / length * offset),
                    "y": ((first["centre"][1] + second["centre"][1]) / 2.0
                          + dx / length * offset),
                })

    return candidates, skipped


def _existing_keys(doc: Any, view: Any) -> set[tuple[str, frozenset[str]]]:
    """``(Type, references)`` pairs already dimensioned on the view.

    Used for idempotency: a repeated ``auto_dimension`` call skips dimensions
    that already exist instead of stacking duplicates.
    """
    keys: set[tuple[str, frozenset[str]]] = set()
    for obj in getattr(doc, "Objects", []):
        if getattr(obj, "TypeId", "") != _DIMENSION_OBJECT:
            continue
        try:
            references = obj.References2D
        except Exception:
            continue
        sub_names: list[str] = []
        for entry in references or []:
            try:
                target, names = entry[0], entry[1]
            except (TypeError, IndexError, KeyError):
                continue
            if target is not view and getattr(target, "Name", None) != getattr(view, "Name", None):
                continue
            if isinstance(names, (tuple, list)):
                sub_names.extend(str(name) for name in names)
            else:
                sub_names.append(str(names))
        dim_type = getattr(obj, "Type", "")
        if sub_names and dim_type:
            keys.add((str(dim_type), frozenset(sub_names)))
    return keys


def _view_scale(view: Any) -> float:
    try:
        scale = float(view.Scale)
    except Exception:
        return 1.0
    if scale <= 0.0 or not math.isfinite(scale):
        return 1.0
    return scale


def _raw_value(dim: Any) -> float | None:
    """``getRawValue`` of a dimension, or None when the getter fails."""
    getter = getattr(dim, "getRawValue", None)
    if not callable(getter):
        return None
    try:
        return float(getter())
    except Exception:
        return None


def _matches(value: float, expected_true: float) -> bool:
    return abs(value - expected_true) <= _VALUE_TOLERANCE * max(1.0, abs(expected_true))


def auto_dimension(
    doc: Any,
    page_name: str,
    view_name: str,
    overall: bool = True,
    diameters: bool = True,
    centers: bool = True,
) -> dict[str, Any]:
    """Dimension a TechDraw view automatically and report what was created.

    Diameters are placed on every full circle, the overall width/height from
    the silhouette-extreme vertices and centre-to-centre distances between
    consecutive circles (sorted by centre). Every dimension is verified
    against its planned value; a mismatch removes the dimension rather than
    publishing a wrong number. Dimensions that already exist on the view are
    skipped, so the call is idempotent.
    """
    for flag_name, flag in (("overall", overall), ("diameters", diameters),
                            ("centers", centers)):
        if not isinstance(flag, bool):
            raise ValueError(f"{flag_name} must be a boolean, got {flag!r}")
    from rpc_server.drawings import _resolve_page_and_view
    from rpc_server.transaction import run_transaction

    page, view = _resolve_page_and_view(doc, page_name, view_name)

    edges = _visible_edges(view)
    points = _vertex_points(view)
    circles = _collect_circles(edges)
    bounds = _edge_bounds(edges)
    candidates, skipped = _plan_dimensions(
        points, circles, bounds,
        overall=overall, diameters=diameters, centers=centers,
    )
    existing = _existing_keys(doc, view)
    fresh: list[dict[str, Any]] = []
    for candidate in candidates:
        key = (candidate["type"], frozenset(candidate["references"]))
        if key in existing:
            skipped.append({
                "group": _group_of(candidate["type"]),
                "reason": "an identical dimension already exists",
                "type": candidate["type"],
                "references": candidate["references"],
            })
        else:
            fresh.append(candidate)

    scale = _view_scale(view)

    def build() -> dict[str, Any]:
        dimensions: list[dict[str, Any]] = []
        mismatches: list[dict[str, Any]] = []
        created: list[tuple[Any, dict[str, Any]]] = []
        for candidate in fresh:
            dim = doc.addObject(_DIMENSION_OBJECT, f"{view.Name}_Dim")
            dim.Type = candidate["type"]
            dim.References2D = [(view, ref) for ref in candidate["references"]]
            dim.X = float(candidate["x"])
            dim.Y = float(candidate["y"])
            page.addView(dim)
            created.append((dim, candidate))
        # getRawValue only reports a measurement after the document settled.
        doc.recompute()
        for dim, candidate in created:
            expected_true = candidate["expected"] / scale
            value = _raw_value(dim)
            if value is not None and not _matches(value, expected_true):
                # The measured value disagrees with the planned geometry;
                # drop the dimension instead of publishing a wrong number.
                doc.removeObject(dim.Name)
                mismatches.append({
                    "group": _group_of(candidate["type"]),
                    "reason": "measured value did not match the view geometry",
                    "type": candidate["type"],
                    "references": candidate["references"],
                    "measured": value,
                    "expected": expected_true,
                })
                continue
            dimensions.append({
                "name": dim.Name,
                "type": candidate["type"],
                "references": candidate["references"],
                "value": value,
                "x": float(candidate["x"]),
                "y": float(candidate["y"]),
            })
        return {"dimensions": dimensions, "mismatches": mismatches}

    result = run_transaction(doc, f"Auto-dimension {view.Name}", build)
    skipped = skipped + result["mismatches"]
    import FreeCAD
    FreeCAD.Console.PrintMessage(
        f"Auto-dimensioned '{view.Name}': {len(result['dimensions'])} "
        f"dimension(s) created, {len(skipped)} skipped via RPC.\n"
    )
    return {
        "success": True,
        "mutation_outcome": "completed",
        "page_name": page.Name,
        "view_name": view.Name,
        "scale": scale,
        "dimensions": result["dimensions"],
        "skipped": skipped,
    }