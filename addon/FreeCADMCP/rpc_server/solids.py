"""Solid-modeling operations for the RPC server.

Boolean combinations produce native ``Part::MultiFuse`` / ``Part::MultiCommon``
/ ``Part::Cut`` objects; edge treatments produce ``Part::Fillet`` /
``Part::Chamfer``. All five are C++ types registered with FreeCAD, so a
document that contains them still satisfies the restricted-mode invariant once
``access_policy.COMPOSITE_TYPES`` admits them.

``Part::Fillet``/``Part::Chamfer`` number their edges **1-based** (edge number
``k`` refers to ``Shape.Edges[k-1]`` and number ``0`` is invalid), which is
inconsistent with TechDraw's 0-based sub-element names. The public contract of
``fillet``/``chamfer`` therefore takes 0-based indices -- the same positions as
``Shape.Edges`` -- and converts here.

FreeCAD is imported lazily so the validators stay importable and testable
outside a running FreeCAD.
"""

from __future__ import annotations

import math
from typing import Any

#: The boolean operations ``boolean_operation`` accepts.
BOOLEAN_OPERATIONS = ("fuse", "cut", "common")

#: Cap for fillet/chamfer sizes; matches the restricted-mode numeric bound so a
#: pathological value cannot reach OCCT.
_MAX_SIZE = 1_000_000.0

#: Shown with every fillet/chamfer result: edge references are topological and
#: can shift when the base shape changes (FreeCAD's topological naming problem).
_TOPOLOGICAL_WARNING = (
    "Edge references are topological: if the base shape changes later, the "
    "treated edges may move or the feature may fail to recompute."
)


def _resolve_objects(doc: Any, names: Any, field: str) -> list[Any]:
    """Resolve object names to existing Shape-bearing objects, in order."""
    if not isinstance(names, (list, tuple)) or not names:
        raise ValueError(f"{field} must be a non-empty list of object names")
    resolved: list[Any] = []
    for name in names:
        if not isinstance(name, str) or not name:
            raise ValueError(f"{field} entries must be non-empty strings, got {name!r}")
        obj = doc.getObject(name)
        if obj is None:
            raise ValueError(
                f"{field} references object '{name}' which is not in the document"
            )
        shape = getattr(obj, "Shape", None)
        if shape is None or shape.isNull():
            raise ValueError(
                f"{field} object '{name}' ({obj.TypeId}) has no Shape; "
                "boolean operations need geometry to combine"
            )
        resolved.append(obj)
    return resolved


def _resolve_base(doc: Any, object_name: Any) -> Any:
    """Resolve the single base object an edge treatment applies to."""
    if not isinstance(object_name, str) or not object_name:
        raise ValueError(f"object_name must be a non-empty string, got {object_name!r}")
    obj = doc.getObject(object_name)
    if obj is None:
        raise ValueError(f"Object '{object_name}' not found in document '{doc.Name}'.")
    shape = getattr(obj, "Shape", None)
    if shape is None or shape.isNull():
        raise ValueError(f"Object '{object_name}' ({obj.TypeId}) has no Shape to treat.")
    return obj


def _resolve_edge_indices(shape: Any, edges: Any, label: str) -> list[int]:
    """Validate 0-based edge indices against ``shape.Edges``.

    Returns the indices as given (0-based); callers add the 1-based offset that
    ``Part::Fillet``/``Part::Chamfer`` expect.
    """
    if not isinstance(edges, (list, tuple)) or not edges:
        raise ValueError(f"{label} needs a non-empty list of edge indices")
    count = len(shape.Edges)
    if count == 0:
        raise ValueError(f"{label} object has no edges to treat")
    indices: list[int] = []
    for edge in edges:
        if isinstance(edge, bool) or not isinstance(edge, int):
            raise ValueError(f"{label} edge indices must be integers, got {edge!r}")
        if not 0 <= edge < count:
            raise ValueError(
                f"{label} edge index {edge} is out of range; the object has "
                f"{count} edge(s) indexed 0..{count - 1}"
            )
        indices.append(edge)
    return indices


def _validate_size(value: Any, field: str) -> float:
    """A fillet/chamfer size: finite, positive, and within the numeric cap."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{field} must be a number, got {value!r}")
    size = float(value)
    if not math.isfinite(size) or size <= 0 or size > _MAX_SIZE:
        raise ValueError(
            f"{field} must be a finite positive number up to {_MAX_SIZE:g}, got {value!r}"
        )
    return size


def boolean_operation(
    doc: Any, operation: Any, object_names: Any, name: str | None = None,
) -> dict[str, Any]:
    """Combine, subtract or intersect solids in one transaction.

    ``fuse``/``common`` take two or more objects; ``cut`` takes a base object
    followed by one or more tool objects (extra tools are fused first, since
    FreeCAD's ``Part::Cut`` is binary). Returns the created object's name.
    """
    import FreeCAD
    from rpc_server.transaction import run_transaction

    if not isinstance(operation, str):
        raise ValueError(f"operation must be a string, got {operation!r}")
    operation = operation.strip().lower()
    if operation not in BOOLEAN_OPERATIONS:
        raise ValueError(
            f"operation must be one of: {', '.join(BOOLEAN_OPERATIONS)}; got {operation!r}"
        )
    objects = _resolve_objects(doc, object_names, "objects")
    if operation == "cut":
        if len(objects) < 2:
            raise ValueError("cut needs a base object plus at least one tool object")
    elif len(objects) < 2:
        raise ValueError(f"{operation} needs at least two objects to combine")

    def build() -> dict[str, Any]:
        result_name = name if isinstance(name, str) and name else operation.capitalize()
        auxiliary: list[str] = []
        if operation == "cut":
            base, tools = objects[0], objects[1:]
            tool = tools[0]
            if len(tools) > 1:
                tool_obj = doc.addObject("Part::MultiFuse", f"{base.Name}_Tools")
                tool_obj.Shapes = list(tools)
                tool = tool_obj
                auxiliary.append(tool_obj.Name)
            result = doc.addObject("Part::Cut", result_name)
            result.Base = base
            result.Tool = tool
        else:
            type_id = "Part::MultiFuse" if operation == "fuse" else "Part::MultiCommon"
            result = doc.addObject(type_id, result_name)
            result.Shapes = list(objects)
        payload: dict[str, Any] = {
            "success": True,
            "object_name": result.Name,
            "type_id": result.TypeId,
            "operation": operation,
            "inputs": [obj.Name for obj in objects],
        }
        if auxiliary:
            payload["auxiliary_objects"] = auxiliary
        payload["mutation_outcome"] = "completed"
        return payload

    result = run_transaction(doc, f"Boolean {operation}", build)
    FreeCAD.Console.PrintMessage(
        f"Boolean {operation} '{result['object_name']}' created via RPC.\n"
    )
    return result


def _edge_treatment(
    doc: Any, object_name: Any, edges: Any, size: Any, size2: Any,
    kind: str, name: str | None,
) -> dict[str, Any]:
    """Shared fillet/chamfer builder.

    ``kind`` is ``"fillet"`` or ``"chamfer"``; ``size``/``size2`` are the radius
    (fillet) or distance (chamfer) pair. Edge indices are 0-based here and are
    converted to the 1-based numbering ``Part::Fillet``/``Part::Chamfer`` use.
    """
    import FreeCAD
    from rpc_server.transaction import run_transaction

    base = _resolve_base(doc, object_name)
    indices = _resolve_edge_indices(base.Shape, edges, kind)
    first = _validate_size(size, "radius" if kind == "fillet" else "distance")
    second = None
    if size2 is not None:
        second = _validate_size(size2, "radius2" if kind == "fillet" else "distance2")
    type_id = "Part::Fillet" if kind == "fillet" else "Part::Chamfer"
    size_field = "radius" if kind == "fillet" else "distance"

    def build() -> dict[str, Any]:
        feat = doc.addObject(type_id, name if isinstance(name, str) and name
                             else f"{base.Name}_{kind.capitalize()}")
        feat.Base = base
        # 1-based edge numbers: 0-based index i -> number i + 1.
        feat.Edges = [
            (index + 1, first, second if second is not None else first)
            for index in indices
        ]
        payload: dict[str, Any] = {
            "success": True,
            "object_name": feat.Name,
            "type_id": feat.TypeId,
            "base": base.Name,
            "edges": indices,
            size_field: first,
            "edge_count": len(base.Shape.Edges),
            "warning": _TOPOLOGICAL_WARNING,
            "mutation_outcome": "completed",
        }
        if second is not None:
            payload[f"{size_field}2"] = second
        return payload

    result = run_transaction(doc, f"{kind.capitalize()} {base.Name}", build)
    FreeCAD.Console.PrintMessage(
        f"{kind.capitalize()} '{result['object_name']}' added to '{base.Name}' via RPC.\n"
    )
    return result


def fillet(
    doc: Any, object_name: Any, edges: Any, radius: Any,
    radius2: Any = None, name: str | None = None,
) -> dict[str, Any]:
    """Round the given edges of a solid (``Part::Fillet``) in one transaction."""
    return _edge_treatment(doc, object_name, edges, radius, radius2, "fillet", name)


def chamfer(
    doc: Any, object_name: Any, edges: Any, distance: Any,
    distance2: Any = None, name: str | None = None,
) -> dict[str, Any]:
    """Bevel the given edges of a solid (``Part::Chamfer``) in one transaction."""
    return _edge_treatment(doc, object_name, edges, distance, distance2, "chamfer", name)