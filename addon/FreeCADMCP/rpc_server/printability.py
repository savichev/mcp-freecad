"""Print-readiness analysis and cross-section slicing.

``check_printability`` tessellates each selected solid (or reads an existing
mesh) and reports what a slicer cares about: mesh health, the bed contact
area, downward overhang area beyond an angle threshold, and sampled wall
thickness by inward ray marching. ``slice_model`` then cuts one solid with a
horizontal plane and writes the exact section wires as DXF or SVG.

Both are read-only for the document: the check only measures (a settling
recompute included), and the slice writes a file outside the document, like
export_dxf. The DXF and SVG writers are hand-built so no document object and
no GUI module is needed; FreeCAD, Part and MeshPart are imported lazily so
the pure geometry helpers stay testable outside FreeCAD.
"""

from __future__ import annotations

import math
import os
from typing import Any

# A check round samples every geometry object; the cap keeps a huge document
# from spawning hundreds of tessellations.
_MAX_OBJECTS = 20

# Bed contact: facets whose highest point sits within this band of the mesh
# bottom and whose normal points straight down rest on the build plate.
_CONTACT_Z_TOL = 1e-2
_CONTACT_NORMAL_Z = -0.9

# Wall-thickness ray casting starts slightly inside the facet centroid. A
# tessellation centroid can sit outside the true surface on concave curves,
# so the inward offset grows until the start point is really inside.
_START_OFFSETS = (1e-4, 1e-2, 0.1)

# Ray marching: an exponential bracket finds the exit interval, then binary
# search narrows it. Probing showed ~9 ms per sample on a complex shape at
# these settings, so the default sample count stays modest.
_RAY_STEP0 = 0.1
_MAX_DEPTH = 500.0
_RAY_TOL = 1e-4
_RAY_ITERATIONS = 24
_DEFAULT_MAX_SAMPLES = 120

# Section-wire discretization: line edges contribute their endpoints, curves
# this many segments.
_LINE_SEGMENTS = 2
_CURVE_SEGMENTS = 72
_POINT_TOL = 1e-9
# Wire edges share exact vertices, but curve discretization can drift a
# hair, so chain matching uses a slightly looser tolerance.
_CHAIN_TOL = 1e-7

_DEFAULT_OVERHANG_ANGLE = 45.0
_VERDICT_ORDER = {"pass": 0, "warn": 1, "fail": 2}
_SLICE_FORMATS = {"dxf": ".dxf", "svg": ".svg"}


def _facet_centroid(facet: Any) -> tuple[float, float, float]:
    points = facet.Points
    return tuple(sum(p[i] for p in points) / len(points) for i in range(3))


def _same_point(a: tuple[float, float, float],
                b: tuple[float, float, float],
                tol: float = _POINT_TOL) -> bool:
    return all(abs(x - y) <= tol for x, y in zip(a, b))




def _ray_thickness(inside: Any, start: tuple[float, float, float],
                   direction: tuple[float, float, float]) -> float | None:
    """Distance from ``start`` along ``direction`` until leaving the solid.

    ``inside`` maps a 3-tuple to bool. Returns None when the start point is
    outside, or ``_MAX_DEPTH`` when the ray never exits (open geometry).
    """
    length = math.sqrt(sum(c * c for c in direction))
    if length <= 1e-12:
        return None
    direction = tuple(c / length for c in direction)
    if not inside(start):
        return None
    lo = 0.0
    hi = None
    step = _RAY_STEP0
    while step <= _MAX_DEPTH:
        t = lo + step
        if not inside(tuple(s + d * t for s, d in zip(start, direction))):
            hi = t
            break
        lo = t
        step *= 2.0
    if hi is None:
        return _MAX_DEPTH
    for _ in range(_RAY_ITERATIONS):
        mid = (lo + hi) / 2.0
        if mid - lo < _RAY_TOL:
            break
        if inside(tuple(s + d * mid for s, d in zip(start, direction))):
            lo = mid
        else:
            hi = mid
    return (lo + hi) / 2.0


def _bed_contact(mesh: Any) -> float:
    """Area of downward-facing facets resting on the build-plate plane."""
    limit = mesh.BoundBox.ZMin + _CONTACT_Z_TOL
    area = 0.0
    for facet in mesh.Facets:
        if facet.Normal.z >= _CONTACT_NORMAL_Z:
            continue
        if max(p[2] for p in facet.Points) <= limit:
            area += facet.Area
    return area


def _overhangs(mesh: Any, angle: float, contact_zmax: float) -> dict[str, Any]:
    """Downward facet area steeper than ``angle`` degrees from vertical.

    A facet whose normal is n.z = -sin(a) makes an angle a with the vertical,
    so the threshold is -sin(angle); facets lying in the bed-contact band are
    excluded because their underside rests on the plate, not on thin air.
    """
    limit = -math.sin(math.radians(angle))
    area = 0.0
    count = 0
    zmin = None
    zmax = None
    for facet in mesh.Facets:
        if facet.Normal.z >= limit:
            continue
        if max(p[2] for p in facet.Points) <= contact_zmax:
            continue
        area += facet.Area
        count += 1
        for p in facet.Points:
            zmin = p[2] if zmin is None else min(zmin, p[2])
            zmax = p[2] if zmax is None else max(zmax, p[2])
    return {"area": area, "facets": count, "zmin": zmin, "zmax": zmax,
            "angle": angle}


def _mesh_health(mesh: Any) -> dict[str, Any]:
    try:
        crossings: int | None = len(mesh.getSelfIntersections())
    except Exception:
        crossings = None
    return {
        "facets": mesh.CountFacets,
        "is_solid": bool(mesh.isSolid()),
        "non_manifold": bool(mesh.hasNonManifolds()),
        "self_intersections": crossings,
        "components": mesh.countComponents(),
    }


def _wall_thickness(shape: Any, mesh: Any, max_samples: int) -> dict[str, Any] | None:
    """Sample wall thickness by ray-marching inward from facet centroids.

    Each sampled facet casts a ray from slightly inside its centroid along
    the inward normal; the distance until the ray leaves the solid is the
    local wall thickness. Returns None when no sample could be taken.
    """
    import FreeCAD

    def inside(point: tuple[float, float, float]) -> bool:
        return bool(shape.isInside(FreeCAD.Vector(*point), 1e-7, False))

    facets = mesh.Facets
    stride = max(1, len(facets) // max(1, max_samples))
    values: list[float] = []
    skipped = 0
    for index in range(0, len(facets), stride):
        facet = facets[index]
        normal = facet.Normal
        n = (normal.x, normal.y, normal.z)
        centroid = _facet_centroid(facet)
        start = None
        for offset in _START_OFFSETS:
            candidate = tuple(c - k * offset for c, k in zip(centroid, n))
            if inside(candidate):
                start = candidate
                break
        if start is None:
            skipped += 1
            continue
        thickness = _ray_thickness(inside, start, tuple(-k for k in n))
        if thickness is None:
            skipped += 1
            continue
        values.append(thickness)
    if not values:
        return None
    values.sort()
    return {
        "samples": len(values),
        "skipped": skipped,
        "min": values[0],
        "median": values[len(values) // 2],
        "max": values[-1],
    }


def _tessellate(shape: Any) -> Any:
    """Tessellate a shape for analysis; deflection scales with part size."""
    import MeshPart

    box = shape.BoundBox
    diagonal = math.sqrt(
        (box.XMax - box.XMin) ** 2 + (box.YMax - box.YMin) ** 2
        + (box.ZMax - box.ZMin) ** 2)
    deflection = max(0.05, diagonal / 500.0)
    return MeshPart.meshFromShape(Shape=shape, LinearDeflection=deflection)


def _print_verdict(health: dict[str, Any], bed_area: float,
                   overhang: dict[str, Any] | None,
                   thickness: dict[str, Any] | None,
                   min_wall_thickness: float,
                   overhang_angle: float) -> tuple[str, list[str]]:
    """Classify one object's print-readiness as (verdict, findings).

    ``fail`` marks broken meshes and walls under the requested minimum;
    ``warn`` marks overhangs, parts with no bed contact and multiple
    components -- all printable, but with caveats a slicer user wants to see.
    """
    findings: list[str] = []
    fails = 0
    warns = 0
    if not health["is_solid"]:
        findings.append("mesh is open (not watertight)")
        fails += 1
    if health["non_manifold"]:
        findings.append("mesh has non-manifold facets")
        fails += 1
    crossings = health["self_intersections"]
    if crossings:
        findings.append(f"mesh self-intersects ({crossings} pair(s))")
        fails += 1
    if health["components"] > 1:
        findings.append(
            f"{health['components']} disconnected components "
            "(check they belong together)")
        warns += 1
    if bed_area <= 0.0:
        findings.append(
            "no flat contact with the build plate -- the part may not stick")
        warns += 1
    if overhang is not None and overhang["area"] > 0.0:
        findings.append(
            f"{overhang['area']:.1f} mm2 of downward faces steeper than "
            f"{overhang_angle:g} degrees (supports likely needed)")
        warns += 1
    if (min_wall_thickness > 0.0 and thickness is not None
            and thickness["min"] < min_wall_thickness):
        findings.append(
            f"thinnest sampled wall {thickness['min']:.3f} mm is below the "
            f"{min_wall_thickness:g} mm minimum")
        fails += 1
    if fails:
        return "fail", findings
    if warns:
        return "warn", findings
    return "pass", findings


def check_printability(
    doc: Any,
    object_names: list[str] | None = None,
    overhang_angle: float = _DEFAULT_OVERHANG_ANGLE,
    min_wall_thickness: float = 0.0,
    max_thickness_samples: int = _DEFAULT_MAX_SAMPLES,
) -> dict[str, Any]:
    """Assess whether the document's solids are ready for 3D printing.

    Every selected object (at most ``_MAX_OBJECTS``; default: every object
    with a shape or mesh) is tessellated -- or its existing mesh is used --
    and reported on: mesh health, bed contact area, downward overhang area
    beyond ``overhang_angle`` degrees from vertical, and sampled wall
    thickness (min/median/max) by inward ray marching. The verdict is
    ``fail`` for broken meshes or walls under ``min_wall_thickness``,
    ``warn`` for overhangs, parts with no bed contact or multiple
    components, and ``pass`` otherwise; ``ok`` is true when nothing fails
    and the settling recompute is clean. The document is never modified.
    """
    if (isinstance(overhang_angle, bool)
            or not isinstance(overhang_angle, (int, float))
            or not (0.0 < overhang_angle < 90.0)):
        raise ValueError(
            "overhang_angle must be a number between 0 and 90 degrees")
    if (isinstance(min_wall_thickness, bool)
            or not isinstance(min_wall_thickness, (int, float))
            or min_wall_thickness < 0.0):
        raise ValueError("min_wall_thickness must not be negative")
    if (isinstance(max_thickness_samples, bool)
            or not isinstance(max_thickness_samples, int)
            or max_thickness_samples < 1):
        raise ValueError("max_thickness_samples must be a positive integer")

    if object_names is None:
        targets = [o for o in doc.Objects
                   if getattr(o, "Shape", None) is not None
                   or getattr(o, "Mesh", None) is not None]
        if not targets:
            raise ValueError(
                f"Document '{doc.Name}' has no objects with a shape or mesh.")
    else:
        if not isinstance(object_names, list) or not object_names:
            raise ValueError("object_names must be a non-empty list of names")
        targets = []
        for name in object_names:
            obj = doc.getObject(name)
            if obj is None:
                raise ValueError(
                    f"Object '{name}' not found in document '{doc.Name}'.")
            if (getattr(obj, "Shape", None) is None
                    and getattr(obj, "Mesh", None) is None):
                raise ValueError(
                    f"Object '{name}' has neither a Shape nor a Mesh; "
                    "check_printability works on geometry objects.")
            targets.append(obj)
    if len(targets) > _MAX_OBJECTS:
        raise ValueError(
            f"check_printability checks at most {_MAX_OBJECTS} objects, got "
            f"{len(targets)}; name a smaller set with 'object_names'."
        )

    recompute_errors: list[str] = []
    try:
        doc.recompute()
    except Exception as exc:
        recompute_errors.append(f"recompute: {type(exc).__name__}: {exc}")

    objects: list[dict[str, Any]] = []
    for obj in targets:
        entry: dict[str, Any] = {"name": obj.Name}
        try:
            shape = getattr(obj, "Shape", None)
            mesh_obj = getattr(obj, "Mesh", None)
            if mesh_obj is not None:
                mesh = mesh_obj
                entry["source"] = "mesh"
            else:
                mesh = _tessellate(shape)
                entry["source"] = "shape"
            box = mesh.BoundBox
            entry["bounding_box"] = [box.XMin, box.YMin, box.ZMin,
                                     box.XMax, box.YMax, box.ZMax]
            entry["volume"] = (shape.Volume if shape is not None
                               else mesh.Volume)
            entry["surface_area"] = (shape.Area if shape is not None
                                     else mesh.Area)
            health = _mesh_health(mesh)
            entry["mesh"] = health
            contact_zmax = box.ZMin + _CONTACT_Z_TOL
            bed_area = _bed_contact(mesh)
            entry["bed_contact_area"] = bed_area
            overhang = _overhangs(mesh, overhang_angle, contact_zmax)
            entry["overhangs"] = overhang
            thickness = (_wall_thickness(shape, mesh, max_thickness_samples)
                         if shape is not None else None)
            entry["wall_thickness"] = thickness
            verdict, findings = _print_verdict(
                health, bed_area, overhang, thickness,
                min_wall_thickness, overhang_angle)
            entry["verdict"] = verdict
            entry["findings"] = findings
        except Exception as exc:
            entry["error"] = f"{type(exc).__name__}: {exc}"
            entry["verdict"] = "fail"
            entry["findings"] = [entry["error"]]
        objects.append(entry)

    verdicts = [entry.get("verdict", "fail") for entry in objects]
    worst = (max(verdicts, key=lambda v: _VERDICT_ORDER[v])
             if verdicts else "pass")
    return {
        "success": True,
        "document": doc.Name,
        "objects_checked": len(objects),
        "verdict": worst,
        "ok": worst != "fail" and not recompute_errors,
        "objects": objects,
        "recompute_errors": recompute_errors,
    }


def _edge_points(edge: Any) -> list[tuple[float, float, float]]:
    segments = (_LINE_SEGMENTS
                if edge.Curve.TypeId == "Part::GeomLine"
                else _CURVE_SEGMENTS + 1)
    return [(p.x, p.y, p.z) for p in edge.discretize(Number=segments)]


def _wire_polygon(wire: Any) -> list[tuple[float, float, float]]:
    """Discretize a section wire into an ordered 3D point list.

    ``OrderedEdges`` guarantees neither traversal order nor edge orientation
    (probing showed a box section stored as a mixed-orientation list), so
    the edges are walked as a chain: each step extends from the current end
    with the unvisited edge that shares that endpoint, oriented to match.
    Line edges contribute their endpoints, curves ``_CURVE_SEGMENTS``
    segments; consecutive duplicates (including the closing point) are
    dropped.
    """
    edges = list(getattr(wire, "OrderedEdges", None) or wire.Edges)
    if not edges:
        return []
    remaining = [_edge_points(edge) for edge in edges]
    points = remaining.pop(0)
    while remaining:
        tail = points[-1]
        match = None
        for index, candidate in enumerate(remaining):
            if _same_point(candidate[0], tail, _CHAIN_TOL):
                match = (index, candidate)
                break
            if _same_point(candidate[-1], tail, _CHAIN_TOL):
                match = (index, list(reversed(candidate)))
                break
        if match is None:
            # Disconnected wire: append what is left rather than lose it.
            for candidate in remaining:
                points.extend(candidate)
            break
        index, candidate = match
        remaining.pop(index)
        points.extend(candidate[1:])
    deduped: list[tuple[float, float, float]] = []
    for point in points:
        if deduped and _same_point(deduped[-1], point):
            continue
        deduped.append(point)
    if len(deduped) > 1 and _same_point(deduped[0], deduped[-1]):
        deduped.pop()
    return deduped


def _slice_metrics(wires: list[Any]) -> tuple[float, float]:
    """Net section area (holes subtracted) and total perimeter.

    Wire areas come from exact ``Part.Face`` construction; nesting is
    resolved with even-odd containment using a point on each wire, so a hole
    inside an outline subtracts instead of adding.
    """
    import Part

    faces: list[Any] = []
    perimeter = 0.0
    for wire in wires:
        try:
            faces.append(Part.Face(wire))
        except Exception:
            faces.append(None)
        try:
            perimeter += wire.Length
        except Exception:
            pass
    area = 0.0
    for index, face in enumerate(faces):
        if face is None:
            continue
        try:
            point = wires[index].Vertexes[0].Point
        except Exception:
            continue
        depth = sum(
            1 for other in faces
            if other is not None and other is not face
            and other.isInside(point, 1e-7, True))
        area += face.Area if depth % 2 == 0 else -face.Area
    return area, perimeter


def _dxf_text(polygons: list[list[tuple[float, float, float]]]) -> str:
    """Minimal R12 DXF: one LINE entity per polygon segment on a SLICE layer."""
    out = ["0", "SECTION", "2", "HEADER", "9", "$ACADVER", "1", "AC1014",
           "0", "ENDSEC", "0", "SECTION", "2", "ENTITIES"]
    for polygon in polygons:
        count = len(polygon)
        for i in range(count):
            x1, y1, z1 = polygon[i]
            x2, y2, z2 = polygon[(i + 1) % count]
            out += ["0", "LINE", "8", "SLICE",
                    "10", f"{x1:.6f}", "20", f"{y1:.6f}", "30", f"{z1:.6f}",
                    "11", f"{x2:.6f}", "21", f"{y2:.6f}", "31", f"{z2:.6f}"]
    out += ["0", "ENDSEC", "0", "EOF"]
    return "\n".join(out) + "\n"


def _svg_text(polygons: list[list[tuple[float, float, float]]]) -> str:
    """SVG polylines of the section, y-axis flipped for screen coordinates."""
    margin = 5.0
    xs = [p[0] for polygon in polygons for p in polygon]
    ys = [p[1] for polygon in polygons for p in polygon]
    x_min, x_max = min(xs), max(xs)
    y_min, y_max = min(ys), max(ys)
    width = x_max - x_min + 2 * margin
    height = y_max - y_min + 2 * margin
    out = [
        f'<svg xmlns="http://www.w3.org/2000/svg" '
        f'viewBox="0 0 {width:.3f} {height:.3f}" '
        f'width="{width:.3f}mm" height="{height:.3f}mm">',
    ]
    for polygon in polygons:
        pts = " ".join(
            f"{p[0] - x_min + margin:.3f},{y_max - p[1] + margin:.3f}"
            for p in polygon)
        out.append(f'<polyline points="{pts}" fill="none" '
                   'stroke="black" stroke-width="0.35"/>')
    out.append("</svg>")
    return "\n".join(out) + "\n"


def slice_model(
    doc: Any,
    object_name: str,
    height: float,
    fmt: str = "dxf",
    path: str | None = None,
) -> dict[str, Any]:
    """Cut one solid with a horizontal plane and export the cross-section.

    ``Part.Shape.slice`` returns the exact section wires at ``height`` (not a
    tessellation); they are written as DXF (R12 LINE entities on a ``SLICE``
    layer) or SVG (polylines, y-axis flipped to match screen coordinates).
    Nested wires are resolved with even-odd containment, so the reported area
    subtracts holes from the outline. The document is not modified; the file
    is written on the machine running FreeCAD.
    """
    fmt = fmt.lower() if isinstance(fmt, str) else ""
    if fmt not in _SLICE_FORMATS:
        raise ValueError(
            f"Unsupported format '{fmt}'; use one of: "
            f"{', '.join(sorted(_SLICE_FORMATS))}")
    if isinstance(height, bool) or not isinstance(height, (int, float)):
        raise ValueError("height must be a number")

    obj = doc.getObject(object_name)
    if obj is None:
        raise ValueError(
            f"Object '{object_name}' not found in document '{doc.Name}'.")
    shape = getattr(obj, "Shape", None)
    if shape is None:
        raise ValueError(
            f"Object '{object_name}' has no Shape; slice_model works on "
            "Part geometry.")

    import FreeCAD

    wires = shape.slice(FreeCAD.Vector(0, 0, 1), height)
    if not wires:
        raise ValueError(
            f"The plane at height {height} does not cut '{object_name}'.")

    polygons = [polygon for polygon in
                (_wire_polygon(w) for w in wires) if len(polygon) >= 2]
    if not polygons:
        raise ValueError(
            f"The section of '{object_name}' at height {height} has no "
            "usable geometry.")

    area, perimeter = _slice_metrics(wires)

    from rpc_server.drawings import resolve_export_path

    target = resolve_export_path(path, doc, _SLICE_FORMATS[fmt])
    content = _dxf_text(polygons) if fmt == "dxf" else _svg_text(polygons)
    with open(target, "w", encoding="ascii") as handle:
        handle.write(content)
    return {
        "success": True,
        "mutation_outcome": "completed",
        "path": target,
        "format": fmt,
        "size": os.path.getsize(target),
        "object": obj.Name,
        "height": height,
        "wires": len(polygons),
        "area": area,
        "perimeter": perimeter,
    }