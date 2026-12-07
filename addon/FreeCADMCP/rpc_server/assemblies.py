"""Assembly helpers for the RPC server: App::Part containers, App::Link
linked copies, and placement control.

An "assembly" here is an ``App::Part`` container grouping existing objects;
a "link" is an ``App::Link`` placed copy of another object. Placement is set
from an optional position (``[x, y, z]``) and rotation
(``{"axis": [x, y, z], "angle": <degrees>}``), keeping whatever the object
already has for the parts left unspecified.
"""

from __future__ import annotations

from typing import Any

_DEGREES_PER_RADIAN = 180.0 / 3.141592653589793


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


def parse_position(value: Any, field: str = "position") -> tuple[float, float, float] | None:
    """Validate an optional position into a 3-float tuple, or None."""
    if value is None:
        return None
    return _point(value, field)


def parse_rotation(value: Any, field: str = "rotation") -> tuple[tuple[float, float, float], float] | None:
    """Validate ``{"axis": [x, y, z], "angle": <degrees>}`` into (axis, angle).

    The angle is kept in degrees here; ``FreeCAD.Rotation`` takes degrees for
    its axis-angle constructor.
    """
    if value is None:
        return None
    if not isinstance(value, dict):
        raise ValueError(f"'{field}' must be an object with 'axis' and 'angle' keys")
    unknown = set(value) - {"axis", "angle"}
    if unknown:
        raise ValueError(f"'{field}' may only contain 'axis' and 'angle', got {sorted(unknown)}")
    axis = _point(value.get("axis"), f"{field}.axis")
    if axis == (0.0, 0.0, 0.0):
        raise ValueError(f"'{field}.axis' must not be a zero vector")
    angle = value.get("angle")
    if isinstance(angle, bool) or not isinstance(angle, (int, float)):
        raise ValueError(f"'{field}.angle' must be a number of degrees, got {angle!r}")
    return (axis, float(angle))


def build_placement(
    position: tuple[float, float, float] | None = None,
    rotation: tuple[tuple[float, float, float], float] | None = None,
    current: Any = None,
) -> Any:
    """Compose a ``FreeCAD.Placement`` from optional position/rotation.

    Unspecified parts fall back to ``current``'s Base/Rotation when given
    (so ``set_placement`` moves or turns an object without resetting the
    other), otherwise to the identity placement.
    """
    import FreeCAD

    if current is not None:
        base = FreeCAD.Vector(current.Base.x, current.Base.y, current.Base.z)
        # Copy via the Rotation copy constructor: .Angle is in radians while the
        # axis-angle constructor expects degrees, so rebuilding from .Angle would
        # mis-scale the rotation.
        rot = FreeCAD.Rotation(current.Rotation)
    else:
        base = FreeCAD.Vector(0, 0, 0)
        rot = FreeCAD.Rotation()
    if position is not None:
        base = FreeCAD.Vector(*position)
    if rotation is not None:
        axis, angle_deg = rotation
        rot = FreeCAD.Rotation(FreeCAD.Vector(*axis), angle_deg)
    return FreeCAD.Placement(base, rot)


def _placement_report(placement: Any) -> dict[str, Any]:
    return {
        "base": [placement.Base.x, placement.Base.y, placement.Base.z],
        "rotation_axis": [
            placement.Rotation.Axis.x, placement.Rotation.Axis.y, placement.Rotation.Axis.z,
        ],
        "rotation_angle_deg": placement.Rotation.Angle * _DEGREES_PER_RADIAN,
    }


def create_assembly(doc: Any, name: str, members: list[Any] | None = None) -> dict[str, Any]:
    """Create an ``App::Part`` container, optionally grouping existing objects.

    Members are resolved before the transaction opens so a bad name fails
    without creating an empty assembly.
    """
    from rpc_server.transaction import run_transaction
    import FreeCAD

    if not isinstance(name, str) or not name:
        raise ValueError("name must be a non-empty string")
    resolved = []
    if members is not None:
        if not isinstance(members, list):
            raise ValueError("members must be a list of object names")
        for member_name in members:
            obj = doc.getObject(member_name)
            if obj is None:
                raise ValueError(
                    f"member '{member_name}' not found in document '{doc.Name}'"
                )
            resolved.append(obj)

    def build() -> dict[str, Any]:
        group = doc.addObject("App::Part", name)
        for obj in resolved:
            group.addObject(obj)
        return {
            "success": True,
            "assembly_name": group.Name,
            "members": [obj.Name for obj in resolved],
            "mutation_outcome": "completed",
        }

    result = run_transaction(doc, f"Create assembly {name}", build)
    FreeCAD.Console.PrintMessage(
        f"Assembly '{result['assembly_name']}' created in '{doc.Name}' via RPC "
        f"({len(result['members'])} member(s)).\n"
    )
    return result


def create_link(
    doc: Any,
    name: str,
    linked_object: str,
    position: Any = None,
    rotation: Any = None,
    scale: float | None = None,
) -> dict[str, Any]:
    """Create an ``App::Link`` placed copy of an existing object.

    The link tracks its source: editing the source updates the link. Position
    and rotation place the link; scale is a uniform positive factor.
    """
    from rpc_server.transaction import run_transaction
    import FreeCAD

    if not isinstance(name, str) or not name:
        raise ValueError("name must be a non-empty string")
    base = doc.getObject(linked_object)
    if base is None:
        raise ValueError(
            f"linked object '{linked_object}' not found in document '{doc.Name}'"
        )
    pos = parse_position(position, "position")
    rot = parse_rotation(rotation, "rotation")
    if scale is not None:
        if isinstance(scale, bool) or not isinstance(scale, (int, float)) or scale <= 0:
            raise ValueError(f"scale must be a positive number, got {scale!r}")
        scale = float(scale)

    def build() -> dict[str, Any]:
        link = doc.addObject("App::Link", name)
        link.LinkedObject = base
        if pos is not None or rot is not None:
            link.Placement = build_placement(pos, rot)
        if scale is not None:
            if not hasattr(link, "Scale"):
                raise ValueError(
                    "App::Link in this FreeCAD build has no 'Scale' property"
                )
            link.Scale = scale
        return {
            "success": True,
            "link_name": link.Name,
            "linked_object": base.Name,
            "mutation_outcome": "completed",
        }

    result = run_transaction(doc, f"Create link {name}", build)
    FreeCAD.Console.PrintMessage(
        f"Link '{result['link_name']}' -> '{base.Name}' created in '{doc.Name}' via RPC.\n"
    )
    return result


def set_placement(
    doc: Any, obj_name: str, position: Any = None, rotation: Any = None,
) -> dict[str, Any]:
    """Set an object's Placement, keeping unspecified parts as they were.

    At least one of position/rotation must be given. The reply reports the
    resulting placement so a caller can confirm the move/turn took effect.
    """
    from rpc_server.transaction import run_modification
    import FreeCAD

    obj = doc.getObject(obj_name)
    if obj is None:
        raise ValueError(f"Object '{obj_name}' not found in document '{doc.Name}'.")
    if not hasattr(obj, "Placement"):
        raise ValueError(f"Object '{obj_name}' ({obj.TypeId}) has no Placement property")
    pos = parse_position(position, "position")
    rot = parse_rotation(rotation, "rotation")
    if pos is None and rot is None:
        raise ValueError("at least one of position or rotation must be provided")

    def apply() -> None:
        obj.Placement = build_placement(pos, rot, current=obj.Placement)

    run_modification(doc, f"Set placement of {obj_name}", apply)
    FreeCAD.Console.PrintMessage(
        f"Placement of '{obj.Name}' updated via RPC.\n"
    )
    return {
        "success": True,
        "object": obj.Name,
        "placement": _placement_report(obj.Placement),
        "mutation_outcome": "completed",
    }