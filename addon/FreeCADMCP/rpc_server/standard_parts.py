"""Parametric standard-part generators built from reference dimension tables.

Seven kinds cover the fasteners and machine elements that come up in
assembly work: hex bolts, hex nuts, plain washers, involute spur gears,
helical compression springs, ball-bearing envelopes and I-beam profiles.
Every part is a static ``Part::Feature`` shape (no parametric proxy),
built along +Z with its base at z=0 -- the bearing is the exception and
is centred on its width.

The dimension tables hold nominal reference values (ISO 4014/4017 heads,
ISO 4032-style nut heights, DIN 125A washers); they are not a substitute
for the current standard revision, and every tabulated value can be
overridden with an explicit parameter. Gears use a true involute flank
with ha*=1, hf*=1.25 and no profile shift; springs are plain-ended
helicoid sweeps; bearings are envelopes (two rings plus ball spheres),
not raceway-accurate geometry.
"""

from __future__ import annotations

import math
import traceback
from typing import Any

KINDS = (
    "hex_bolt", "hex_nut", "washer", "spur_gear",
    "coil_spring", "ball_bearing", "i_beam",
)

# Size -> (nominal diameter d, hex width across flats s, head height k,
# nut height m) in mm. Heads follow ISO 4014/4017; nuts reuse the head's
# across-flats width, which ISO 4032 lists for the common sizes.
_HEX_SIZES = {
    "M5": (5.0, 8.0, 3.5, 4.7),
    "M6": (6.0, 10.0, 4.0, 5.2),
    "M8": (8.0, 13.0, 5.3, 6.5),
    "M10": (10.0, 16.0, 6.4, 8.4),
    "M12": (12.0, 18.0, 7.5, 10.8),
    "M14": (14.0, 21.0, 8.8, 12.8),
    "M16": (16.0, 24.0, 10.0, 14.8),
    "M20": (20.0, 30.0, 12.5, 16.9),
    "M24": (24.0, 36.0, 15.0, 21.5),
}

# Size -> (bore d1, outer diameter d2, thickness s) in mm, DIN 125A.
_WASHER_SIZES = {
    "M5": (5.3, 10.0, 1.0),
    "M6": (6.4, 12.0, 1.6),
    "M8": (8.4, 16.0, 1.6),
    "M10": (10.5, 20.0, 2.0),
    "M12": (13.0, 24.0, 2.5),
    "M14": (15.0, 28.0, 2.5),
    "M16": (17.0, 30.0, 3.0),
    "M20": (21.0, 37.0, 3.0),
    "M24": (25.0, 44.0, 4.0),
}

# Allowed parameter keys per kind.
_PARAMS = {
    "hex_bolt": {"diameter", "length", "head_width", "head_height"},
    "hex_nut": {"diameter", "width", "height"},
    "washer": {"inner_diameter", "outer_diameter", "thickness"},
    "spur_gear": {"module", "teeth", "width", "pressure_angle", "bore"},
    "coil_spring": {"wire_diameter", "coil_diameter", "free_length",
                    "active_coils"},
    "ball_bearing": {"bore", "outer_diameter", "width", "ball_count"},
    "i_beam": {"height", "flange_width", "web_thickness",
               "flange_thickness", "length"},
}

# Generic head proportions used when no size table applies (no size given).
_DEFAULT_HEAD_WIDTH_RATIO = 1.6
_DEFAULT_HEAD_HEIGHT_RATIO = 0.65
_DEFAULT_NUT_HEIGHT_RATIO = 0.8

# Upper bounds that keep generation sane.
_MAX_TEETH = 300
_MAX_BALL_COUNT = 60


def _num(params: dict[str, Any], kind: str, key: str, *,
         minimum: float | None = None, integer: bool = False,
         zero_ok: bool = False, default: Any = None,
         required: bool = False) -> float:
    """Read one validated numeric parameter (exclusive lower bound by default)."""
    value = params.get(key, default)
    if value is None:
        if required:
            raise ValueError(f"params['{key}'] is required for kind '{kind}'")
        raise ValueError(f"params['{key}'] has no value for kind '{kind}'")
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"params['{key}'] must be a number, got {value!r}")
    number = float(value)
    if not math.isfinite(number):
        raise ValueError(f"params['{key}'] must be finite, got {value!r}")
    if minimum is not None and (number < minimum
                                or (number == minimum and not zero_ok)):
        operator = ">=" if zero_ok else ">"
        raise ValueError(
            f"params['{key}'] must be {operator} {minimum}, got {number}")
    if integer and number != int(number):
        raise ValueError(f"params['{key}'] must be an integer, got {value!r}")
    return number


def _resolve_parameters(kind: str, size: Any,
                        params: Any) -> dict[str, float]:
    """Validate kind/size/params and merge table values with explicit ones.

    Raises ``ValueError`` with an actionable message for anything wrong;
    the merged dictionary holds plain floats ready for the builders.
    """
    if kind not in KINDS:
        raise ValueError(
            f"Unknown kind {kind!r}; expected one of: {', '.join(KINDS)}")
    if params is None:
        params = {}
    if not isinstance(params, dict):
        raise ValueError(
            f"params must be a dict or None, got {type(params).__name__}")
    unknown = sorted(set(params) - _PARAMS[kind])
    if unknown:
        raise ValueError(
            f"Unknown parameter(s) {', '.join(unknown)} for kind '{kind}'; "
            f"allowed: {', '.join(sorted(_PARAMS[kind]))}")

    size_key = None
    if size is not None:
        if not isinstance(size, str) or not size.strip():
            raise ValueError(
                f"size must be a non-empty string or None, got {size!r}")
        size_key = size.strip().upper()

    if kind in ("hex_bolt", "hex_nut"):
        table = _HEX_SIZES.get(size_key) if size_key is not None else None
        if size_key is not None and table is None:
            raise ValueError(
                f"Unknown size {size_key!r} for {kind}; expected one of: "
                f"{', '.join(sorted(_HEX_SIZES))}")
        table_diameter = table[0] if table is not None else None
        diameter = _num(params, kind, "diameter", minimum=0.1,
                        default=table_diameter,
                        required=table_diameter is None)
        if kind == "hex_bolt":
            return {
                "diameter": diameter,
                "length": _num(params, kind, "length", minimum=0.0,
                               required=True),
                "head_width": _num(params, kind, "head_width", minimum=0.1,
                                   default=table[1] if table is not None
                                   else _DEFAULT_HEAD_WIDTH_RATIO * diameter),
                "head_height": _num(params, kind, "head_height", minimum=0.1,
                                    default=table[2] if table is not None
                                    else _DEFAULT_HEAD_HEIGHT_RATIO * diameter),
            }
        return {
            "diameter": diameter,
            "width": _num(params, kind, "width", minimum=0.1,
                          default=table[1] if table is not None
                          else _DEFAULT_HEAD_WIDTH_RATIO * diameter),
            "height": _num(params, kind, "height", minimum=0.1,
                           default=table[3] if table is not None
                           else _DEFAULT_NUT_HEIGHT_RATIO * diameter),
        }

    if kind == "washer":
        table = _WASHER_SIZES.get(size_key) if size_key is not None else None
        if size_key is not None and table is None:
            raise ValueError(
                f"Unknown size {size_key!r} for washer; expected one of: "
                f"{', '.join(sorted(_WASHER_SIZES))}")
        needs_all = table is None
        inner = _num(params, kind, "inner_diameter", minimum=0.0,
                     default=table[0] if table is not None else None,
                     required=needs_all)
        outer = _num(params, kind, "outer_diameter", minimum=0.0,
                     default=table[1] if table is not None else None,
                     required=needs_all)
        thickness = _num(params, kind, "thickness", minimum=0.0,
                         default=table[2] if table is not None else None,
                         required=needs_all)
        if inner >= outer:
            raise ValueError(
                f"washer: inner_diameter ({inner}) must be smaller than "
                f"outer_diameter ({outer})")
        return {"inner_diameter": inner, "outer_diameter": outer,
                "thickness": thickness}

    if kind == "spur_gear":
        if size_key is not None:
            raise ValueError("spur_gear does not take a size; "
                             "pass module/teeth/width in params")
        module = _num(params, kind, "module", minimum=0.0, required=True)
        teeth = int(_num(params, kind, "teeth", minimum=5, integer=True,
                         required=True))
        if teeth > _MAX_TEETH:
            raise ValueError(
                f"spur_gear: teeth must be at most {_MAX_TEETH}, got {teeth}")
        width = _num(params, kind, "width", minimum=0.0, required=True)
        pressure = _num(params, kind, "pressure_angle", default=20.0)
        if not 10.0 <= pressure <= 45.0:
            raise ValueError(
                f"spur_gear: pressure_angle must be within 10..45 degrees, "
                f"got {pressure}")
        bore = _num(params, kind, "bore", minimum=0.0, zero_ok=True,
                    default=0.0)
        root_diameter = 2.0 * (module * teeth / 2.0 - 1.25 * module)
        if bore >= root_diameter:
            raise ValueError(
                f"spur_gear: bore ({bore}) must be smaller than the root "
                f"circle diameter ({root_diameter})")
        return {"module": module, "teeth": float(teeth), "width": width,
                "pressure_angle": pressure, "bore": bore}

    if kind == "coil_spring":
        wire = _num(params, kind, "wire_diameter", minimum=0.0, required=True)
        coil = _num(params, kind, "coil_diameter", minimum=wire, required=True)
        free = _num(params, kind, "free_length", minimum=wire, required=True)
        coils = _num(params, kind, "active_coils", minimum=0.0, required=True)
        return {"wire_diameter": wire, "coil_diameter": coil,
                "free_length": free, "active_coils": coils}

    if kind == "ball_bearing":
        bore = _num(params, kind, "bore", minimum=0.0, required=True)
        outer = _num(params, kind, "outer_diameter", minimum=1.2 * bore,
                     required=True)
        width = _num(params, kind, "width", minimum=0.0, required=True)
        count = _num(params, kind, "ball_count", minimum=2, integer=True,
                     default=8.0)
        if count > _MAX_BALL_COUNT:
            raise ValueError(
                f"ball_bearing: ball_count must be at most "
                f"{_MAX_BALL_COUNT}, got {int(count)}")
        return {"bore": bore, "outer_diameter": outer, "width": width,
                "ball_count": count}

    # i_beam
    height = _num(params, kind, "height", minimum=0.0, required=True)
    flange = _num(params, kind, "flange_width", minimum=0.0, required=True)
    web = _num(params, kind, "web_thickness", minimum=0.0, required=True)
    if web >= flange:
        raise ValueError(
            f"i_beam: web_thickness ({web}) must be smaller than "
            f"flange_width ({flange})")
    flange_thickness = _num(params, kind, "flange_thickness", minimum=0.0,
                            required=True)
    if 2.0 * flange_thickness >= height:
        raise ValueError(
            f"i_beam: flange_thickness ({flange_thickness}) must be smaller "
            f"than half the height ({height / 2.0})")
    length = _num(params, kind, "length", minimum=0.0, required=True)
    return {"height": height, "flange_width": flange, "web_thickness": web,
            "flange_thickness": flange_thickness, "length": length}


def _hex_points(across_flats: float) -> list[tuple[float, float]]:
    """Hexagon outline (CCW) with the given width across flats, centred."""
    radius = across_flats / math.sqrt(3.0)
    return [(radius * math.cos(index * math.pi / 3.0),
             radius * math.sin(index * math.pi / 3.0))
            for index in range(6)]


def _i_beam_points(height: float, flange_width: float, web_thickness: float,
                   flange_thickness: float) -> list[tuple[float, float]]:
    """I-profile outline (CCW), centred on the origin, web along Y."""
    half_h = height / 2.0
    half_b = flange_width / 2.0
    half_w = web_thickness / 2.0
    inner_y = half_h - flange_thickness
    return [
        (-half_b, half_h), (half_b, half_h), (half_b, inner_y),
        (half_w, inner_y), (half_w, -inner_y), (half_b, -inner_y),
        (half_b, -half_h), (-half_b, -half_h), (-half_b, -inner_y),
        (-half_w, -inner_y), (-half_w, inner_y), (-half_b, inner_y),
    ]


def _gear_profile_points(module: float, teeth: int, pressure_angle_deg: float,
                         flank_steps: int = 12, tip_steps: int = 4,
                         root_steps: int = 4) -> list[tuple[float, float]]:
    """Involute spur-gear outline (CCW), ha*=1, hf*=1.25, no profile shift.

    The flanks are true involutes of the base circle; below the base
    circle a radial segment drops to the root circle, and tips/roots are
    circular arcs sampled at ``tip_steps``/``root_steps`` intervals.
    Raises ``ValueError`` when the tooth tips would come to a point or
    overlap (too few teeth for the pressure angle).
    """
    alpha = math.radians(pressure_angle_deg)
    pitch_r = module * teeth / 2.0
    base_r = pitch_r * math.cos(alpha)
    tip_r = pitch_r + module
    root_r = pitch_r - 1.25 * module
    if root_r <= 0.0:
        raise ValueError(
            f"spur_gear: root circle diameter is not positive "
            f"(module={module}, teeth={teeth})")

    def inv(angle: float) -> float:
        return math.tan(angle) - angle

    inv_alpha = inv(alpha)
    pitch_angle = 2.0 * math.pi / teeth
    half_tooth = math.pi / (2.0 * teeth)

    def half_angle(radius: float) -> float:
        """Angular half tooth thickness at ``radius`` (tooth centred on 0)."""
        cos_a = min(1.0, base_r / radius)
        return half_tooth + inv_alpha - inv(math.acos(cos_a))

    tip_half = half_angle(tip_r)
    if tip_half <= 0.0:
        raise ValueError(
            f"spur_gear: tooth tips overlap at pressure_angle="
            f"{pressure_angle_deg} degrees and teeth={teeth} -- increase "
            f"the teeth count or reduce the pressure angle")

    flank_start = max(base_r, root_r)
    points: list[tuple[float, float]] = []
    for tooth in range(teeth):
        centre = tooth * pitch_angle
        # Rising flank: root/base circle out to the tip circle.
        for step in range(flank_steps + 1):
            r = flank_start + (tip_r - flank_start) * step / flank_steps
            a = centre - half_angle(r)
            points.append((r * math.cos(a), r * math.sin(a)))
        # Tip arc across the tooth.
        for step in range(1, tip_steps):
            a = centre - tip_half + 2.0 * tip_half * step / tip_steps
            points.append((tip_r * math.cos(a), tip_r * math.sin(a)))
        # Falling flank back down.
        for step in range(flank_steps + 1):
            r = tip_r - (tip_r - flank_start) * step / flank_steps
            a = centre + half_angle(r)
            points.append((r * math.cos(a), r * math.sin(a)))
        # Radial drop to the root circle when it sits below the base circle.
        if flank_start > root_r:
            a_end = centre + half_angle(base_r)
            points.append((root_r * math.cos(a_end), root_r * math.sin(a_end)))
            next_start = (tooth + 1) * pitch_angle - half_angle(base_r)
        else:
            a_end = centre + half_angle(root_r)
            next_start = (tooth + 1) * pitch_angle - half_angle(root_r)
        # Root arc towards the next tooth.
        for step in range(1, root_steps):
            a = a_end + (next_start - a_end) * step / root_steps
            points.append((root_r * math.cos(a), root_r * math.sin(a)))
    return points


def _prism_solid(points: list[tuple[float, float]], height: float) -> Any:
    """Extrude a closed XY polygon along +Z from z=0."""
    import FreeCAD
    import Part
    closed = points + [points[0]]
    wire = Part.makePolygon([FreeCAD.Vector(x, y, 0.0) for x, y in closed])
    return Part.Face(wire).extrude(FreeCAD.Vector(0.0, 0.0, height))


def _single_solid(shape: Any) -> Any:
    """Unwrap a one-solid compound so downstream booleans stay plain solids."""
    if shape.ShapeType == "Compound" and len(shape.Solids) == 1:
        return shape.Solids[0]
    return shape


def _bolt_shape(diameter: float, width: float, head_height: float,
                length: float) -> Any:
    """Hex bolt: shank along +Z (z=0..length), head on top (z=length..+k)."""
    import FreeCAD
    import Part
    shank = Part.makeCylinder(diameter / 2.0, length)
    head = _prism_solid(_hex_points(width), head_height)
    head.translate(FreeCAD.Vector(0.0, 0.0, length))
    return _single_solid(shank.fuse(head))


def _nut_shape(diameter: float, width: float, height: float) -> Any:
    """Hex nut: prism z=0..height with a through hole of the nominal diameter."""
    import FreeCAD
    import Part
    prism = _prism_solid(_hex_points(width), height)
    hole = Part.makeCylinder(diameter / 2.0, height + 2.0,
                             FreeCAD.Vector(0.0, 0.0, -1.0))
    return _single_solid(prism.cut(hole))


def _washer_shape(inner_diameter: float, outer_diameter: float,
                  thickness: float) -> Any:
    """Plain washer ring, z=0..thickness."""
    import FreeCAD
    import Part
    ring = Part.makeCylinder(outer_diameter / 2.0, thickness)
    hole = Part.makeCylinder(inner_diameter / 2.0, thickness + 2.0,
                             FreeCAD.Vector(0.0, 0.0, -1.0))
    return _single_solid(ring.cut(hole))


def _gear_shape(module: float, teeth: int, width: float,
                pressure_angle: float, bore: float) -> Any:
    """Involute spur gear, z=0..width, optional central bore."""
    import FreeCAD
    import Part
    points = _gear_profile_points(module, teeth, pressure_angle)
    solid = _prism_solid(points, width)
    if bore > 0.0:
        hole = Part.makeCylinder(bore / 2.0, width + 2.0,
                                 FreeCAD.Vector(0.0, 0.0, -1.0))
        solid = _single_solid(solid.cut(hole))
    return solid


def _spring_shape(wire_diameter: float, coil_diameter: float,
                  free_length: float, active_coils: float) -> Any:
    """Helical compression spring: plain ends, overall length = free_length."""
    import FreeCAD
    import Part
    helix_height = free_length - wire_diameter
    pitch = helix_height / active_coils
    helix = Part.makeHelix(pitch, helix_height, coil_diameter / 2.0)
    profile = Part.Wire(Part.Circle(
        FreeCAD.Vector(coil_diameter / 2.0, 0.0, 0.0),
        FreeCAD.Vector(0.0, 1.0, 0.0),
        wire_diameter / 2.0).toShape())
    return Part.Wire(helix).makePipeShell([profile], True, True)


def _bearing_shape(bore: float, outer_diameter: float, width: float,
                   ball_count: int) -> Any:
    """Ball-bearing envelope: inner/outer rings plus ball spheres on the
    pitch circle. Rings run z=0..width like the other kinds; the balls
    sit on the mid-width plane."""
    import FreeCAD
    import Part
    inner_r = bore / 2.0
    outer_r = outer_diameter / 2.0
    pitch_r = (inner_r + outer_r) / 2.0
    ball_r = 0.3 * (outer_r - inner_r)
    parts = [
        _washer_shape(bore, 2.0 * (pitch_r - ball_r), width),
        _washer_shape(2.0 * (pitch_r + ball_r), outer_diameter, width),
    ]
    for index in range(ball_count):
        angle = 2.0 * math.pi * index / ball_count
        parts.append(Part.makeSphere(
            ball_r,
            FreeCAD.Vector(pitch_r * math.cos(angle),
                           pitch_r * math.sin(angle), width / 2.0)))
    return Part.makeCompound(parts)


def _beam_shape(height: float, flange_width: float, web_thickness: float,
                flange_thickness: float, length: float) -> Any:
    """I-beam: cross-section in XY extruded along +Z for ``length``."""
    return _prism_solid(
        _i_beam_points(height, flange_width, web_thickness,
                       flange_thickness),
        length)


def create_standard_part(
    doc: Any,
    kind: str,
    name: str = "StdPart",
    size: str | None = None,
    params: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Generate a standard part as a static ``Part::Feature`` in ``doc``.

    ``kind`` selects the generator (see ``KINDS``); ``size`` is an
    ``M5``..``M24`` designation for the fastener kinds, whose table values
    act as defaults that explicit ``params`` override; ``params`` holds
    the kind-specific dimensions listed in ``_PARAMS``. Parameter errors
    raise ``ValueError`` before any geometry work; geometry or
    object-creation failures come back as a ``success: False`` dictionary
    and a half-created object is removed again. On success the dictionary
    carries the created object's name, the resolved parameters, volume,
    solid count and bounding box.
    """
    resolved = _resolve_parameters(kind, size, params)
    if not isinstance(name, str) or not name.strip():
        raise ValueError(f"name must be a non-empty string, got {name!r}")

    builders = {
        "hex_bolt": lambda: _bolt_shape(
            resolved["diameter"], resolved["head_width"],
            resolved["head_height"], resolved["length"]),
        "hex_nut": lambda: _nut_shape(
            resolved["diameter"], resolved["width"], resolved["height"]),
        "washer": lambda: _washer_shape(
            resolved["inner_diameter"], resolved["outer_diameter"],
            resolved["thickness"]),
        "spur_gear": lambda: _gear_shape(
            resolved["module"], int(resolved["teeth"]), resolved["width"],
            resolved["pressure_angle"], resolved["bore"]),
        "coil_spring": lambda: _spring_shape(
            resolved["wire_diameter"], resolved["coil_diameter"],
            resolved["free_length"], resolved["active_coils"]),
        "ball_bearing": lambda: _bearing_shape(
            resolved["bore"], resolved["outer_diameter"], resolved["width"],
            int(resolved["ball_count"])),
        "i_beam": lambda: _beam_shape(
            resolved["height"], resolved["flange_width"],
            resolved["web_thickness"], resolved["flange_thickness"],
            resolved["length"]),
    }

    stage = "geometry"
    obj = None
    try:
        shape = builders[kind]()
        if shape.isNull() or not shape.isValid() or shape.Volume <= 0.0:
            raise ValueError(f"generated {kind} geometry is not a valid solid")

        stage = "object creation"
        obj = doc.addObject("Part::Feature", name.strip())
        obj.Shape = shape
        doc.recompute()

        import FreeCAD
        FreeCAD.Console.PrintMessage(
            f"Standard part '{obj.Name}' ({kind}) created via RPC.\n")
        box = shape.BoundBox
        return {
            "success": True,
            "mutation_outcome": "completed",
            "document": doc.Name,
            "object": obj.Name,
            "kind": kind,
            "size": (size.strip().upper()
                     if isinstance(size, str) and size.strip() else None),
            "parameters": {key: round(value, 4)
                           for key, value in resolved.items()},
            "volume_mm3": round(shape.Volume, 3),
            "solids": len(shape.Solids),
            "bounding_box_mm": {
                "x": round(box.XLength, 3),
                "y": round(box.YLength, 3),
                "z": round(box.ZLength, 3),
            },
        }
    except Exception as e:
        if obj is not None:
            try:
                doc.removeObject(obj.Name)
            except Exception:
                pass
        return {
            "success": False,
            "mutation_outcome": ("partial_or_unknown" if obj is not None
                                 else "not_started"),
            "error": (f"{kind} generation failed during {stage}: "
                      f"{type(e).__name__}: {e}"),
            "traceback": traceback.format_exc(),
        }