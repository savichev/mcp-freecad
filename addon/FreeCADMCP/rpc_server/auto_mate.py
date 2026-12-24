"""Auto-mate: infer an assembly joint type from two element references.

Given two element references inside an assembly (e.g. the cylindrical face
of a hole and the cylindrical face of a shaft), the tool classifies the
geometry, infers a compatible joint type (cylinder+cylinder -> Revolute,
plane+plane -> Fixed, sphere+sphere -> Ball, ...), derives the vertex
sub-reference that locates the joint coordinate system, creates the joint
through :func:`rpc_server.assembly_joints.create_joint` and solves the
assembly. An explicit ``joint_type`` skips the inference.

The vertex sub-reference equals the element name by default: the Assembly
workbench's own ``findPlacement`` treats a vertex sub-name matching the
element as the canonical attachment point (circle/edge centre, face centre
of gravity, cylinder axis point, sphere centre), which is exactly what the
GUI produces when the user clicks a face centre.
"""

from __future__ import annotations

import traceback
from typing import Any

# Internal plumbing of the joint family lives in assembly_joints; the
# underscore-prefixed helpers are shared inside this package on purpose.
from rpc_server.assembly_joints import (
    _JOINT_TYPES,
    _reference_in_assembly,
    _resolve_assembly,
    create_joint,
    solve_assembly,
)

_FACE_KINDS = {
    "Part::GeomPlane": "plane",
    "Part::GeomCylinder": "cylinder",
    "Part::GeomSphere": "sphere",
    "Part::GeomCone": "cone",
    "Part::GeomToroid": "torus",
}

_EDGE_KINDS = {
    "Part::GeomCircle": "circle",
    "Part::GeomLine": "line",
}

# Unordered kind pairs -> joint type. Everything else needs an explicit
# joint_type: the solver types below are the ones the Assembly workbench
# can satisfy with the coordinate systems these elements produce.
_INFERENCE_RULES = {
    ("circle", "circle"): "Revolute",
    ("cylinder", "cylinder"): "Revolute",
    ("cylinder", "plane"): "Fixed",
    ("plane", "plane"): "Fixed",
    ("sphere", "sphere"): "Ball",
    ("vertex", "vertex"): "Fixed",
}

# Joint types whose coordinate systems must share an axis direction; the
# inference refuses to pick them for clearly non-parallel geometry.
_PARALLEL_REQUIRED_RULES = {("circle", "circle"), ("cylinder", "cylinder")}

# Axes closer than this (|cos|) still count as parallel; the solver snaps
# the parts together, small misalignment is normal when clicking faces.
_PARALLEL_DOT_MIN = 0.9


def _parse_element_name(element: str) -> tuple[str, int]:
    """Split 'Face3' into ('Face', 3); raise ValueError on malformed names.

    A topological-naming suffix (';...') after the number is tolerated.
    """
    letters = 0
    while letters < len(element) and element[letters].isalpha():
        letters += 1
    digits = letters
    while digits < len(element) and element[digits].isdigit():
        digits += 1
    suffix = element[digits:]
    if letters == 0 or digits == letters or (suffix and not suffix.startswith(";")):
        raise ValueError(f"element name {element!r} is malformed")
    return element[:letters], int(element[letters:digits])


def _classify_element(obj: Any, element: str) -> dict[str, Any]:
    """Classify a Face/Edge/Vertex element into {"kind", "axis"}.

    ``axis`` is the surface/curve axis (cylinder axis, plane normal, circle
    normal, line direction) where the geometry has one, else None.
    """
    kind_type, _ = _parse_element_name(element)
    if kind_type not in ("Face", "Edge", "Vertex"):
        raise ValueError(
            f"element {element!r} on '{obj.Name}' must be a Face, Edge or Vertex"
        )
    try:
        shape = obj.Shape
    except Exception as e:
        raise ValueError(
            f"object '{obj.Name}' has no readable geometry: "
            f"{type(e).__name__}: {e}"
        ) from e
    try:
        sub = shape.getElement(element)
    except IndexError:
        # Out-of-bound element names raise instead of returning None.
        sub = None
    if sub is None:
        raise ValueError(f"element {element!r} not found on '{obj.Name}'")

    if kind_type == "Face":
        surface = sub.Surface
        return {
            "kind": _FACE_KINDS.get(surface.TypeId, "other"),
            "axis": getattr(surface, "Axis", None),
        }
    if kind_type == "Edge":
        curve = sub.Curve
        axis = getattr(curve, "Axis", None)
        if axis is None:
            axis = getattr(curve, "Direction", None)
        return {"kind": _EDGE_KINDS.get(curve.TypeId, "other"), "axis": axis}
    return {"kind": "vertex", "axis": None}


def _axes_parallel(info1: dict[str, Any], info2: dict[str, Any]) -> bool:
    axis1, axis2 = info1.get("axis"), info2.get("axis")
    if axis1 is None or axis2 is None:
        return True
    return abs(axis1.dot(axis2)) >= _PARALLEL_DOT_MIN


def _infer_joint_type(
    info1: dict[str, Any], info2: dict[str, Any], element1: str, element2: str
) -> str:
    """Pick the joint type for two classified elements; ValueError if none fits."""
    pair = (info1["kind"], info2["kind"])
    joint_type = _INFERENCE_RULES.get(pair) or _INFERENCE_RULES.get(pair[::-1])
    if joint_type is None:
        raise ValueError(
            f"cannot infer a joint type for {info1['kind']} ({element1}) + "
            f"{info2['kind']} ({element2}); pass joint_type explicitly "
            f"(one of {list(_JOINT_TYPES)})"
        )
    if pair in _PARALLEL_REQUIRED_RULES and not _axes_parallel(info1, info2):
        raise ValueError(
            f"a {joint_type} joint needs parallel axes, but {info1['kind']} "
            f"({element1}) and {info2['kind']} ({element2}) are not parallel; "
            f"pass joint_type explicitly to override"
        )
    return joint_type


def _derive_vertex(element: str) -> str:
    """The element name itself selects the canonical joint-system origin.

    ``findPlacement`` interprets a vertex sub-name the same as the element
    as the attachment point: circle/arc centre for edges, centre of gravity
    or axis point for faces, the vertex itself for vertices.
    """
    return element


def _validate_vertex(obj: Any, vertex: str, element: str, field: str) -> None:
    """Check an explicitly given vertex sub-reference resolves on the object."""
    try:
        kind_type, _ = _parse_element_name(vertex)
    except ValueError:
        raise ValueError(f"{field}.vertex {vertex!r} is malformed") from None
    if kind_type != "Vertex":
        # Edge/Face sub-names select centres inside the element (the GUI may
        # use face-local edge names); only Vertex names have an unambiguous
        # object-global resolution we can check here.
        return
    try:
        found = obj.Shape.getElement(vertex)
    except IndexError:
        found = None
    if found is None:
        raise ValueError(
            f"{field}.vertex '{vertex}' not found on '{obj.Name}' "
            f"(element {element!r} has no such vertex)"
        )


def _parse_mate_reference(doc: Any, reference: Any, field: str) -> tuple[Any, str, str | None]:
    """Validate {object, element[, vertex]} into (object, element, vertex)."""
    if not isinstance(reference, dict):
        raise ValueError(
            f"{field} must be an object with 'object' and 'element' keys "
            "(and optionally 'vertex')"
        )
    unknown = set(reference) - {"object", "element", "vertex"}
    if unknown:
        raise ValueError(
            f"{field} may only contain 'object', 'element' and 'vertex', got {sorted(unknown)}"
        )
    obj_name = reference.get("object")
    element = reference.get("element")
    vertex = reference.get("vertex")
    if not isinstance(obj_name, str) or not obj_name:
        raise ValueError(f"{field}.object must be a non-empty string")
    if not isinstance(element, str) or not element:
        raise ValueError(f"{field}.element must be a non-empty string")
    if vertex is not None and (not isinstance(vertex, str) or not vertex):
        raise ValueError(f"{field}.vertex must be a non-empty string when provided")
    obj = doc.getObject(obj_name)
    if obj is None:
        raise ValueError(f"{field}.object '{obj_name}' not found in document '{doc.Name}'")
    return obj, element, vertex


def auto_mate(
    doc_name: str,
    reference1: Any,
    reference2: Any,
    joint_type: str | None = None,
    name: str | None = None,
    assembly_name: str | None = None,
) -> dict:
    """Mate two elements of an assembly: infer the joint type, create and solve.

    ``reference1``/``reference2`` are ``{"object", "element"}`` dicts (the
    element is a Face, Edge or Vertex name on the object); an optional
    ``vertex`` key overrides the auto-derived attachment point. The joint
    type is inferred from the element geometry unless ``joint_type`` is
    given. The joint is created through :func:`create_joint` (which
    pre-solves the parts) and the assembly is then solved; ground one
    component first with :func:`ground_component` for predictable movement.
    """
    import FreeCAD

    stage = "initialization"
    joint_created = False
    try:
        stage = "document lookup"
        try:
            doc = FreeCAD.getDocument(doc_name)
        except Exception:
            return {"success": False, "mutation_outcome": "not_started",
                    "error": f"Document '{doc_name}' not found."}

        if joint_type is not None and joint_type not in _JOINT_TYPES:
            return {"success": False, "mutation_outcome": "not_started",
                    "error": f"joint_type must be one of {list(_JOINT_TYPES)}, got {joint_type!r}"}
        if name is not None and (not isinstance(name, str) or not name):
            return {"success": False, "mutation_outcome": "not_started",
                    "error": "name must be a non-empty string when provided"}

        stage = "assembly lookup"
        assembly = _resolve_assembly(doc, assembly_name)

        stage = "reference validation"
        obj1, element1, vertex1 = _parse_mate_reference(doc, reference1, "reference1")
        obj2, element2, vertex2 = _parse_mate_reference(doc, reference2, "reference2")
        if obj1 is obj2:
            return {"success": False, "mutation_outcome": "not_started",
                    "error": "both references point to the same object; "
                             "auto-mate joins two different components"}
        _reference_in_assembly(assembly, obj1, "reference1")
        _reference_in_assembly(assembly, obj2, "reference2")

        stage = "element classification"
        info1 = _classify_element(obj1, element1)
        info2 = _classify_element(obj2, element2)

        stage = "joint type inference"
        inferred = joint_type is None
        if inferred:
            joint_type = _infer_joint_type(info1, info2, element1, element2)

        stage = "vertex resolution"
        vertex1 = vertex1 if vertex1 is not None else _derive_vertex(element1)
        vertex2 = vertex2 if vertex2 is not None else _derive_vertex(element2)
        _validate_vertex(obj1, vertex1, element1, "reference1")
        _validate_vertex(obj2, vertex2, element2, "reference2")
        ref1 = {"object": obj1.Name, "element": element1, "vertex": vertex1}
        ref2 = {"object": obj2.Name, "element": element2, "vertex": vertex2}

        stage = "joint name"
        if name is None:
            name = f"AutoMate_{obj1.Name}_{obj2.Name}"

        stage = "joint creation"
        result = create_joint(doc_name, name, joint_type, ref1, ref2, assembly_name)
        if not result.get("success"):
            return {"success": False,
                    "mutation_outcome": result.get("mutation_outcome", "not_started"),
                    "error": result.get("error", "Joint creation failed"),
                    "joint_type": joint_type, "joint_type_inferred": inferred,
                    "reference1": ref1, "reference2": ref2}
        joint_created = True

        stage = "solve"
        solve = solve_assembly(doc_name, assembly_name)
        inferred_note = ", inferred" if inferred else ""
        FreeCAD.Console.PrintMessage(
            f"Auto-mate joint '{result['joint_name']}' ({joint_type}{inferred_note}) "
            f"created in '{assembly.Name}' via RPC.\n"
        )
        response: dict[str, Any] = {
            "success": True,
            "mutation_outcome": "completed",
            "joint_name": result["joint_name"],
            "joint_type": joint_type,
            "joint_type_inferred": inferred,
            "assembly": assembly.Name,
            "reference1": ref1,
            "reference2": ref2,
            "element_kinds": {"reference1": info1["kind"], "reference2": info2["kind"]},
            "solve_status": solve.get("solve_status"),
        }
        if not solve.get("success"):
            response["success"] = False
            response["mutation_outcome"] = "completed"
            response["error"] = (
                f"Joint '{result['joint_name']}' was created, but the assembly "
                f"solve failed: {solve.get('error')}"
            )
        return response
    except Exception as e:
        return {"success": False,
                "mutation_outcome": "partial_or_unknown" if joint_created else "not_started",
                "error": f"Auto-mate failed during {stage}: {type(e).__name__}: {e}",
                "traceback": traceback.format_exc()}