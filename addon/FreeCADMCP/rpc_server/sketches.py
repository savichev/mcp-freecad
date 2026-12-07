"""Sketcher sketch creation for the ``create_sketch`` RPC handler.

A sketch is built from a declarative geometry list (lines, circles, arcs) and
an optional constraint list, in one transaction. FreeCAD, Sketcher and Part
are imported lazily so the spec parsers stay testable outside a running
FreeCAD. Geometry/constraint specs are validated into plain tuples here; the
FreeCAD objects are only constructed in ``create_sketch``.
"""

from __future__ import annotations

import math
from typing import Any

_GEOMETRY_TYPES = {"line", "circle", "arc"}

#: Caller-facing constraint type (lower-cased) -> Sketcher.Constraint name.
#: Lower-casing the key lets callers pass "distanceX" or "DistanceX" alike;
#: str.capitalize() would mangle the X/Y, so the mapping is explicit.
_CONSTRAINT_NAMES = {
    "coincident": "Coincident",
    "horizontal": "Horizontal",
    "vertical": "Vertical",
    "parallel": "Parallel",
    "perpendicular": "Perpendicular",
    "tangent": "Tangent",
    "equal": "Equal",
    "distance": "Distance",
    "distancex": "DistanceX",
    "distancey": "DistanceY",
    "radius": "Radius",
    "diameter": "Diameter",
}

#: Point-index values a constraint may reference (start, end, centre).
_POINT_POSITIONS = {1, 2, 3}


def _point(value: Any, field: str) -> tuple[float, float, float]:
    """Accept [x, y], [x, y, z] or {"x","y","z"} and return a 3-float tuple."""
    if isinstance(value, dict):
        if set(value) - {"x", "y", "z"}:
            raise ValueError(f"'{field}' may only contain x, y and z keys")
        return (
            float(value.get("x", 0)), float(value.get("y", 0)), float(value.get("z", 0)),
        )
    if isinstance(value, (list, tuple)) and 2 <= len(value) <= 3:
        values = [float(component) for component in value]
        if len(values) == 2:
            values.append(0.0)
        return (values[0], values[1], values[2])
    raise ValueError(
        f"'{field}' must be [x, y], [x, y, z] or an {{x, y, z}} dict, got {value!r}"
    )


def _number(value: Any, field: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"'{field}' must be a number, got {value!r}")
    return float(value)


def _positive(value: Any, field: str) -> float:
    result = _number(value, field)
    if not result > 0:
        raise ValueError(f"'{field}' must be positive, got {value!r}")
    return result


def _degrees(value: Any, field: str) -> float:
    return math.radians(_number(value, field))


def parse_geometry_spec(spec: Any, index: int) -> tuple:
    """Validate one geometry entry into ``(kind, args)`` the builder consumes.

    ``args`` is the tuple of geometric parameters: ``(start, end)`` for a line,
    ``(center, radius)`` for a circle, ``(center, radius, start_rad, end_rad)``
    for an arc (arc angles converted to radians; the arc sweeps
    counter-clockwise from start to end).
    """
    if not isinstance(spec, dict):
        raise ValueError(f"geometry[{index}] must be an object with a 'type' key")
    geometry_type = spec.get("type")
    if geometry_type not in _GEOMETRY_TYPES:
        raise ValueError(
            f"geometry[{index}] has unsupported type {geometry_type!r}; "
            "use one of: line, circle, arc"
        )
    if geometry_type == "line":
        start = _point(spec.get("start"), f"geometry[{index}].start")
        end = _point(spec.get("end"), f"geometry[{index}].end")
        return ("line", (start, end))
    center = _point(spec.get("center"), f"geometry[{index}].center")
    radius = _positive(spec.get("radius"), f"geometry[{index}].radius")
    if geometry_type == "circle":
        return ("circle", (center, radius))
    start_angle = _degrees(spec.get("start_angle"), f"geometry[{index}].start_angle")
    end_angle = _degrees(spec.get("end_angle"), f"geometry[{index}].end_angle")
    return ("arc", (center, radius, start_angle, end_angle))


def _geo_index(value: Any, field: str, geo_count: int) -> int:
    """Validate a geometry index; -1 refers to the sketch origin/root point."""
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"'{field}' must be an integer geometry index, got {value!r}")
    if value == -1:
        return value
    if not 0 <= value < geo_count:
        raise ValueError(
            f"'{field}'={value} is out of range; use 0..{geo_count - 1} or -1 for the origin"
        )
    return value


def _point_pos(value: Any, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValueError(f"'{field}' must be an integer point index, got {value!r}")
    if value not in _POINT_POSITIONS:
        raise ValueError(
            f"'{field}' must be 1 (start), 2 (end) or 3 (centre), got {value!r}"
        )
    return value


def parse_constraint_spec(spec: Any, index: int, geo_count: int) -> tuple:
    """Validate one constraint entry into ``(SketcherName, args_tuple)``.

    ``geo_count`` is the number of geometries already added, used to bound
    geometry indices. The args tuple is passed straight to
    ``Sketcher.Constraint`` by the builder.
    """
    if not isinstance(spec, dict):
        raise ValueError(f"constraints[{index}] must be an object with a 'type' key")
    constraint_type = spec.get("type")
    if not isinstance(constraint_type, str):
        raise ValueError(f"constraints[{index}].type must be a string, got {constraint_type!r}")
    key = constraint_type.lower()
    if key not in _CONSTRAINT_NAMES:
        raise ValueError(
            f"constraints[{index}] has unsupported type {constraint_type!r}; use one of: "
            f"{', '.join(sorted(_CONSTRAINT_NAMES))}"
        )
    name = _CONSTRAINT_NAMES[key]

    def geo(field: str) -> int:
        return _geo_index(spec.get(field), f"constraints[{index}].{field}", geo_count)

    def pos(field: str) -> int:
        return _point_pos(spec.get(field), f"constraints[{index}].{field}")

    if key == "coincident":
        return (name, (geo("geo1"), pos("pos1"), geo("geo2"), pos("pos2")))
    if key in ("horizontal", "vertical"):
        return (name, (geo("geo"),))
    if key in ("parallel", "perpendicular"):
        return (name, (geo("geo1"), geo("geo2")))
    if key == "tangent":
        first, second = geo("geo1"), geo("geo2")
        if spec.get("pos1") is not None or spec.get("pos2") is not None:
            return (name, (first, pos("pos1"), second, pos("pos2")))
        return (name, (first, second))
    if key == "equal":
        return (name, (geo("geo1"), geo("geo2")))
    if key in ("distance", "distancex", "distancey"):
        value = _number(spec.get("value"), f"constraints[{index}].value")
        if "geo2" in spec:
            return (name, (geo("geo1"), pos("pos1"), geo("geo2"), pos("pos2"), value))
        # Convenience single-geometry form (two points on one geometry): emit
        # the two-geometry form with geo1 == geo2. The single-geometry
        # DistanceX/DistanceY form segfaults the headless Sketcher solver, so
        # it is never passed through to Sketcher.Constraint.
        first = geo("geo")
        return (name, (first, pos("pos1"), first, pos("pos2"), value))
    # radius / diameter
    value = _number(spec.get("value"), f"constraints[{index}].value")
    return (name, (geo("geo"), value))


def _build_geometry(kind: str, args: tuple) -> Any:
    import FreeCAD
    import Part

    if kind == "line":
        start, end = args
        return Part.LineSegment(FreeCAD.Vector(*start), FreeCAD.Vector(*end))
    if kind == "circle":
        center, radius = args
        return Part.Circle(FreeCAD.Vector(*center), FreeCAD.Vector(0, 0, 1), radius)
    center, radius, start_angle, end_angle = args
    circle = Part.Circle(FreeCAD.Vector(*center), FreeCAD.Vector(0, 0, 1), radius)
    return Part.ArcOfCircle(circle, start_angle, end_angle)


def _build_constraint(name: str, args: tuple) -> Any:
    import Sketcher

    try:
        return Sketcher.Constraint(name, *args)
    except Exception as exc:
        raise ValueError(f"constraint {name}{args!r}: {exc}") from exc


def create_sketch(
    doc: Any,
    name: str,
    geometry: list[Any],
    constraints: list[Any] | None = None,
    attachment: dict[str, Any] | None = None,
    body_name: str | None = None,
) -> dict[str, Any]:
    """Create a Sketcher sketch with the given geometry and constraints.

    Everything happens in one transaction; a failed build is rolled back and
    leaves no partial sketch. The reply reports the solver status, the degree
    of freedom and whether the sketch is fully constrained, so a caller can
    tell an under-constrained sketch from a conflicting one.

    Note: creating several sketches in one document via RPC is a GUI-only
    path (the addon does not load headless); headless test scripts should
    give each sketch its own document, since headless FreeCAD segfaults when
    a second sketch is built inside a transaction.
    """
    from rpc_server.transaction import run_transaction
    import FreeCAD

    if not isinstance(name, str) or not name:
        raise ValueError("name must be a non-empty string")
    if not isinstance(geometry, list) or not geometry:
        raise ValueError("geometry must be a non-empty list")
    geo_specs = [parse_geometry_spec(entry, i) for i, entry in enumerate(geometry)]
    geo_count = len(geo_specs)
    if constraints is not None and not isinstance(constraints, list):
        raise ValueError("constraints must be a list")
    con_specs = [
        parse_constraint_spec(entry, i, geo_count)
        for i, entry in enumerate(constraints or [])
    ]

    attach = None
    if attachment is not None:
        if not isinstance(attachment, dict):
            raise ValueError("attachment must be an object")
        support_name = attachment.get("object")
        if not isinstance(support_name, str) or not support_name:
            raise ValueError("attachment.object must be a non-empty object name")
        support = doc.getObject(support_name)
        if support is None:
            raise ValueError(
                f"attachment object '{support_name}' not found in document '{doc.Name}'"
            )
        subelement = attachment.get("subelement", "")
        if not isinstance(subelement, str):
            raise ValueError("attachment.subelement must be a string")
        map_mode = attachment.get("map_mode", "FlatFace")
        if not isinstance(map_mode, str) or not map_mode:
            raise ValueError("attachment.map_mode must be a non-empty string")
        attach = (support, subelement, map_mode)

    body = None
    if body_name is not None:
        if not isinstance(body_name, str) or not body_name:
            raise ValueError("body_name must be a non-empty string")
        body = doc.getObject(body_name)
        if body is None:
            raise ValueError(f"body '{body_name}' not found in document '{doc.Name}'")
        if getattr(body, "TypeId", "") != "PartDesign::Body":
            raise ValueError(
                f"body '{body_name}' is a {body.TypeId}, not a PartDesign::Body"
            )

    def build() -> dict[str, Any]:
        sketch = doc.addObject("Sketcher::SketchObject", name)
        if body is not None:
            # A Part Design profile sketch must live inside the Body.
            body.addObject(sketch)
        if attach is not None:
            support, subelement, map_mode = attach
            sketch.AttachmentSupport = [(support, subelement)]
            sketch.MapMode = map_mode
        for kind, args in geo_specs:
            sketch.addGeometry(_build_geometry(kind, args), False)
        for constraint_name, args in con_specs:
            sketch.addConstraint(_build_constraint(constraint_name, args))
        solve_status = sketch.solve()
        return {
            "success": True,
            "sketch_name": sketch.Name,
            "body_name": body.Name if body is not None else None,
            "geometry_count": sketch.GeometryCount,
            "constraint_count": sketch.ConstraintCount,
            "fully_constrained": bool(sketch.FullyConstrained),
            "dof": int(sketch.DoF),
            "solve_status": int(solve_status),
            "mutation_outcome": "completed",
        }

    result = run_transaction(doc, f"Create sketch {name}", build)
    if result["solve_status"] != 0:
        result["warning"] = (
            f"The sketch solver returned status {result['solve_status']}; the "
            "constraints may be redundant or conflicting. Inspect the sketch "
            "before relying on its geometry."
        )
    FreeCAD.Console.PrintMessage(
        f"Sketch '{result['sketch_name']}' created in '{doc.Name}' via RPC "
        f"({result['geometry_count']} geometries, {result['constraint_count']} "
        f"constraints, DoF {result['dof']}).\n"
    )
    return result