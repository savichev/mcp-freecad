"""Draft array creation for the ``create_array`` RPC handler.

Linear (rectangular) and polar arrays are built with ``use_link=False`` so the
result is a plain ``Part::FeaturePython`` object rather than a link array;
that form is what downstream boolean operations expect. FreeCAD and Draft are
imported lazily so the module stays importable (and its validators testable)
outside a running FreeCAD.
"""

from __future__ import annotations

from typing import Any

#: Draft's default per-axis spacing vectors, used when the caller omits one.
_DEFAULT_SPACING = {
    "x": (10.0, 0.0, 0.0),
    "y": (0.0, 10.0, 0.0),
    "z": (0.0, 0.0, 10.0),
}


def _positive_int(value: Any, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"{field} must be a positive integer, got {value!r}")
    return value


def _validate_vector(value: Any, field: str) -> tuple[float, float, float]:
    """Validate a 3-number list and return it as a float triple."""
    if not isinstance(value, (list, tuple)) or len(value) != 3:
        raise ValueError(f"{field} must be a list of 3 numbers, got {value!r}")
    try:
        return (float(value[0]), float(value[1]), float(value[2]))
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{field} must contain numbers, got {value!r}") from exc


def create_array(
    doc: Any,
    base_name: str,
    array_type: str = "linear",
    count_x: int = 2,
    count_y: int = 1,
    count_z: int = 1,
    spacing_x: Any = None,
    spacing_y: Any = None,
    spacing_z: Any = None,
    count: Any = None,
    angle: float = 360.0,
    center: Any = None,
    fuse: bool = False,
) -> dict[str, Any]:
    """Create a linear or polar Draft array of ``base_name`` inside ``doc``."""
    import FreeCAD
    import Draft

    if array_type not in ("linear", "polar"):
        raise ValueError(f"array_type must be 'linear' or 'polar', got {array_type!r}")
    base = doc.getObject(base_name)
    if base is None:
        raise ValueError(f"Base object '{base_name}' not found in document '{doc.Name}'.")

    if array_type == "linear":
        _positive_int(count_x, "count_x")
        _positive_int(count_y, "count_y")
        _positive_int(count_z, "count_z")
        v_x = FreeCAD.Vector(*(_validate_vector(spacing_x, "spacing_x") if spacing_x is not None else _DEFAULT_SPACING["x"]))
        v_y = FreeCAD.Vector(*(_validate_vector(spacing_y, "spacing_y") if spacing_y is not None else _DEFAULT_SPACING["y"]))
        v_z = FreeCAD.Vector(*(_validate_vector(spacing_z, "spacing_z") if spacing_z is not None else _DEFAULT_SPACING["z"]))
        arr = Draft.make_ortho_array(
            base, v_x=v_x, v_y=v_y, v_z=v_z,
            n_x=count_x, n_y=count_y, n_z=count_z, use_link=False,
        )
        elements = count_x * count_y * count_z
    else:
        _positive_int(count, "count")
        if isinstance(angle, bool) or not isinstance(angle, (int, float)) or angle <= 0:
            raise ValueError(f"angle must be a positive number, got {angle!r}")
        ctr = FreeCAD.Vector(*(_validate_vector(center, "center") if center is not None else (0.0, 0.0, 0.0)))
        arr = Draft.make_polar_array(base, number=count, angle=float(angle), center=ctr, use_link=False)
        elements = count

    if fuse:
        arr.Fuse = True
    doc.recompute()

    FreeCAD.Console.PrintMessage(f"Created {array_type} array '{arr.Name}' via RPC.\n")
    return {
        "success": True,
        "array_name": arr.Name,
        "type_id": arr.TypeId,
        "array_type": array_type,
        "elements": elements,
        "fuse": bool(fuse),
        "mutation_outcome": "completed",
    }