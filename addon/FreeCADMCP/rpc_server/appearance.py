"""Appearance (ViewObject) control for the ``set_appearance`` RPC handler.

``ViewObject`` exists only in the FreeCAD GUI process; documents opened in
headless ``freecadcmd`` have ``ViewObject is None``. The addon runs inside the
GUI, so appearance changes are available there. Colour parsing follows
``property_mapper._to_shape_color`` (an RGB/RGBA list becomes a 4-float RGBA
tuple) and additionally rejects components outside 0-1 for a clearer error.
"""

from __future__ import annotations

from typing import Any


def _parse_color(value: Any, field: str) -> tuple[float, float, float, float]:
    """Normalise an RGB/RGBA list (components 0-1) to a 4-float RGBA tuple."""
    if not isinstance(value, (list, tuple)) or len(value) not in (3, 4):
        raise ValueError(f"{field} must be an RGB or RGBA list, got {value!r}")
    try:
        components = [float(component) for component in value]
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{field} must contain numbers, got {value!r}") from exc
    if any(component < 0.0 or component > 1.0 for component in components):
        raise ValueError(f"{field} components must be within 0-1, got {value!r}")
    if len(components) == 3:
        components.append(1.0)
    return (components[0], components[1], components[2], components[3])


def parse_transparency(value: Any) -> float:
    """Validate a 0-100 transparency percentage."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"transparency must be a number, got {value!r}")
    value = float(value)
    if not 0.0 <= value <= 100.0:
        raise ValueError(f"transparency must be within 0-100, got {value!r}")
    return value


def parse_line_width(value: Any) -> float:
    """Validate a positive line width."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"line_width must be a number, got {value!r}")
    value = float(value)
    if not value > 0:
        raise ValueError(f"line_width must be positive, got {value!r}")
    return value


def apply_appearance(
    view: Any,
    color: Any = None,
    transparency: Any = None,
    line_color: Any = None,
    line_width: Any = None,
) -> list[str]:
    """Apply the provided changes to a ViewObject; return changed property names."""
    if view is None:
        raise ValueError(
            "Object has no ViewObject; appearance requires the FreeCAD GUI "
            "(not available in headless mode)."
        )
    changed: list[str] = []
    if color is not None:
        view.ShapeColor = _parse_color(color, "color")
        changed.append("ShapeColor")
    if transparency is not None:
        value = parse_transparency(transparency)
        try:
            view.Transparency = value
        except TypeError:
            # Some FreeCAD builds keep ViewObject.Transparency integer-typed
            # and reject a float (1.1 daily raises "type must be int, dict or
            # tuple, not float"); fall back to the nearest whole percent.
            view.Transparency = int(round(value))
        changed.append("Transparency")
    if line_color is not None:
        view.LineColor = _parse_color(line_color, "line_color")
        changed.append("LineColor")
    if line_width is not None:
        view.LineWidth = parse_line_width(line_width)
        changed.append("LineWidth")
    return changed