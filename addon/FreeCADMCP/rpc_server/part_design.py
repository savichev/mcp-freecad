"""Part Design solid modelling for the RPC server (protocol 11).

Creates a ``PartDesign::Body`` and sketch-based features (``Pad``, ``Pocket``,
``Revolution``). A feature is added into the Body with ``body.addObject``, which
chains it automatically (``BaseFeature``/``Tip``) -- verified headless, so no
explicit chaining is needed. The profile of a feature is a
``Sketcher::SketchObject`` that lives inside the same Body (usually created by
``create_sketch`` with ``body_name``).

These are native C++ types, but Part Design is complex parametric modelling, so
the RPC layer marks the methods BLOCKED in restricted mode (like
``create_sketch``/``create_assembly``). FreeCAD is imported lazily so the
validators stay testable outside a running FreeCAD.
"""

from __future__ import annotations

import math
from typing import Any


def _resolve_body(doc: Any, body_name: Any) -> Any:
    if not isinstance(body_name, str) or not body_name:
        raise ValueError(f"body_name must be a non-empty string, got {body_name!r}")
    body = doc.getObject(body_name)
    if body is None:
        raise ValueError(f"Body '{body_name}' not found in document '{doc.Name}'.")
    if getattr(body, "TypeId", "") != "PartDesign::Body":
        raise ValueError(f"Object '{body_name}' is a {body.TypeId}, not a PartDesign::Body")
    return body


def _resolve_profile(doc: Any, body: Any, profile: Any) -> Any:
    """The feature profile: a Sketcher sketch that lives inside the same Body.

    Part Design features operate within the Body scope, so a profile sketch
    outside the Body is rejected with a clear pointer to ``create_sketch``.
    """
    if not isinstance(profile, str) or not profile:
        raise ValueError(f"profile must be a non-empty sketch name, got {profile!r}")
    sketch = doc.getObject(profile)
    if sketch is None:
        raise ValueError(f"Profile sketch '{profile}' not found in document '{doc.Name}'.")
    if getattr(sketch, "TypeId", "") != "Sketcher::SketchObject":
        raise ValueError(
            f"Profile '{profile}' is a {sketch.TypeId}, not a Sketcher::SketchObject"
        )
    group_names = [obj.Name for obj in body.Group]
    if sketch.Name not in group_names:
        raise ValueError(
            f"Profile sketch '{profile}' is not inside Body '{body.Name}'; create it "
            "with create_sketch(..., body_name=...) so it belongs to the Body"
        )
    return sketch


def _positive_number(value: Any, field: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{field} must be a number, got {value!r}")
    number = float(value)
    if not math.isfinite(number) or number <= 0:
        raise ValueError(f"{field} must be a positive finite number, got {value!r}")
    return number


def create_body(doc: Any, name: Any) -> dict[str, Any]:
    """Create an empty Part Design Body in one transaction."""
    import FreeCAD
    from rpc_server.transaction import run_transaction

    if not isinstance(name, str) or not name:
        raise ValueError("name must be a non-empty string")

    def build() -> dict[str, Any]:
        body = doc.addObject("PartDesign::Body", name)
        return {
            "success": True,
            "body_name": body.Name,
            "type_id": body.TypeId,
            "mutation_outcome": "completed",
        }

    result = run_transaction(doc, f"Create body {name}", build)
    FreeCAD.Console.PrintMessage(
        f"PartDesign Body '{result['body_name']}' created via RPC.\n"
    )
    return result


def _create_linear_feature(
    doc: Any, body_name: Any, profile: Any, feature_type: str, length: Any,
    reversed_: Any, midplane: Any, name: Any,
) -> dict[str, Any]:
    """Shared Pad/Pocket builder (both are Length-based extrusions)."""
    import FreeCAD
    from rpc_server.transaction import run_transaction

    body = _resolve_body(doc, body_name)
    sketch = _resolve_profile(doc, body, profile)
    length = _positive_number(length, "length")

    def build() -> dict[str, Any]:
        feat = doc.addObject(
            f"PartDesign::{feature_type}",
            name if isinstance(name, str) and name else f"{body.Name}_{feature_type}",
        )
        feat.Profile = sketch
        feat.Length = length
        feat.Reversed = bool(reversed_)
        feat.Midplane = bool(midplane)
        # Adds the feature to the Body and chains it from the current Tip.
        body.addObject(feat)
        return {
            "success": True,
            "feature_name": feat.Name,
            "type_id": feat.TypeId,
            "body_name": body.Name,
            "profile": sketch.Name,
            "length": length,
            "reversed": bool(reversed_),
            "midplane": bool(midplane),
            "mutation_outcome": "completed",
        }

    result = run_transaction(doc, f"Create {feature_type} on {body.Name}", build)
    FreeCAD.Console.PrintMessage(
        f"PartDesign {feature_type} '{result['feature_name']}' added to Body "
        f"'{body.Name}' via RPC.\n"
    )
    return result


def create_pad(
    doc: Any, body_name: Any, profile: Any, length: Any,
    reversed_: Any = False, midplane: Any = False, name: Any = None,
) -> dict[str, Any]:
    """Extrude a Body profile sketch into a solid Pad."""
    return _create_linear_feature(
        doc, body_name, profile, "Pad", length, reversed_, midplane, name)


def create_pocket(
    doc: Any, body_name: Any, profile: Any, length: Any,
    reversed_: Any = False, midplane: Any = False, name: Any = None,
) -> dict[str, Any]:
    """Cut a Body profile sketch out of the existing solid (Pocket).

    ``reversed``/``midplane`` choose the cutting direction: with the sketch on
    the profile plane and the material on one side, ``reversed=True`` cuts into
    the material (verified headless -- ``reversed=False`` may cut into empty
    space and leave the volume unchanged).
    """
    return _create_linear_feature(
        doc, body_name, profile, "Pocket", length, reversed_, midplane, name)


#: Sketch axes a revolution can use as its revolution axis. FreeCAD 1.1's
#: ``PartDesign::Revolution`` takes the axis from ``ReferenceAxis`` (a LinkSub
#: onto a sketch axis); a plain ``Axis`` vector is rejected with "Reference
#: axis is invalid".
_REVOLUTION_AXES = ("H_Axis", "V_Axis", "N_Axis")


def create_revolution(
    doc: Any, body_name: Any, profile: Any, axis_name: str = "V_Axis",
    angle: Any = 360.0, reversed_: Any = False, midplane: Any = False,
    name: Any = None,
) -> dict[str, Any]:
    """Revolve a Body profile sketch around a sketch axis into a solid.

    ``axis_name`` picks the revolution axis -- one of ``V_Axis`` (vertical),
    ``H_Axis`` (horizontal) or ``N_Axis`` (normal), defaulting to ``V_Axis`` --
    and is wired to ``ReferenceAxis``. ``angle`` is in degrees and must be in
    (0, 360]. The profile sketch must sit off the axis and in a plane that
    contains it (for a torus, rotate the sketch so its plane holds the axis).
    """
    import FreeCAD
    from rpc_server.transaction import run_transaction

    if not isinstance(axis_name, str) or axis_name not in _REVOLUTION_AXES:
        raise ValueError(
            f"axis_name must be one of: {', '.join(_REVOLUTION_AXES)}; "
            f"got {axis_name!r}"
        )
    body = _resolve_body(doc, body_name)
    sketch = _resolve_profile(doc, body, profile)
    if isinstance(angle, bool) or not isinstance(angle, (int, float)):
        raise ValueError(f"angle must be a number of degrees, got {angle!r}")
    angle = float(angle)
    if not math.isfinite(angle) or not 0 < angle <= 360:
        raise ValueError(
            f"angle must be a number of degrees in (0, 360], got {angle!r}"
        )

    def build() -> dict[str, Any]:
        rev = doc.addObject(
            "PartDesign::Revolution",
            name if isinstance(name, str) and name else f"{body.Name}_Revolution",
        )
        rev.Profile = sketch
        rev.ReferenceAxis = (sketch, [axis_name])
        rev.Angle = angle
        rev.Reversed = bool(reversed_)
        rev.Midplane = bool(midplane)
        body.addObject(rev)
        return {
            "success": True,
            "feature_name": rev.Name,
            "type_id": rev.TypeId,
            "body_name": body.Name,
            "profile": sketch.Name,
            "axis": axis_name,
            "angle": angle,
            "mutation_outcome": "completed",
        }

    result = run_transaction(doc, f"Create Revolution on {body.Name}", build)
    FreeCAD.Console.PrintMessage(
        f"PartDesign Revolution '{result['feature_name']}' added to Body "
        f"'{body.Name}' via RPC.\n"
    )
    return result


#: Pattern kinds ``create_pattern`` builds.
_PATTERN_TYPES = ("linear", "polar")


def _resolve_body_member(doc: Any, body: Any, name: Any, field: str) -> Any:
    """Resolve an object by name and require it to live inside the Body."""
    if not isinstance(name, str) or not name:
        raise ValueError(f"{field} must be a non-empty object name, got {name!r}")
    obj = doc.getObject(name)
    if obj is None:
        raise ValueError(f"{field} object '{name}' not found in document '{doc.Name}'.")
    if obj.Name not in [member.Name for member in body.Group]:
        raise ValueError(
            f"{field} object '{name}' is not inside Body '{body.Name}'; Part Design "
            "features and the sketches/axes they reference must belong to the Body."
        )
    return obj


def _resolve_linksub(doc: Any, body: Any, ref: Any, field: str) -> tuple[Any, list[str]]:
    """Resolve a ``{object, subelement}`` reference to a (obj, [sub]) LinkSub.

    Used for a pattern's direction (linear) or axis (polar); both point at a
    sketch edge or axis inside the Body, e.g. ``{"object": "BossSketch",
    "subelement": "H_Axis"}``.
    """
    if not isinstance(ref, dict):
        raise ValueError(
            f"{field} must be an object with 'object' and 'subelement' keys, got {ref!r}")
    sub = ref.get("subelement")
    if not isinstance(sub, str) or not sub:
        raise ValueError(f"{field}.subelement must be a non-empty string, got {sub!r}")
    obj = _resolve_body_member(doc, body, ref.get("object"), f"{field}.object")
    return (obj, [sub])


def create_pattern(
    doc: Any, body_name: Any, pattern_type: Any, originals: Any,
    direction: Any = None, axis: Any = None, length: Any = None, angle: Any = None,
    occurrences: Any = 2, reversed_: Any = False, name: Any = None,
) -> dict[str, Any]:
    """Repeat Body features as a ``PartDesign::LinearPattern`` or ``PolarPattern``.

    ``originals`` names the existing features inside ``body_name`` to repeat.
    A linear pattern needs ``direction`` (a ``{object, subelement}`` reference to
    a sketch edge/axis, e.g. ``H_Axis``) and a positive ``length`` (the total
    span; spacing is ``length / (occurrences - 1)``). A polar pattern needs
    ``axis`` (a ``{object, subelement}`` reference, e.g. a sketch ``N_Axis``)
    and an ``angle`` in (0, 360]. ``occurrences`` is the total count (>= 2),
    including the original. The pattern is added into the Body, so it chains
    from the current Tip; patterned features that sit on the base solid keep it
    a single solid.
    """
    import FreeCAD
    from rpc_server.transaction import run_transaction

    if not isinstance(pattern_type, str):
        raise ValueError(f"pattern_type must be a string, got {pattern_type!r}")
    pattern_type = pattern_type.strip().lower()
    if pattern_type not in _PATTERN_TYPES:
        raise ValueError(
            f"pattern_type must be one of: {', '.join(_PATTERN_TYPES)}; "
            f"got {pattern_type!r}")

    body = _resolve_body(doc, body_name)

    if not isinstance(originals, (list, tuple)) or not originals:
        raise ValueError("originals must be a non-empty list of feature names")
    original_objs = [_resolve_body_member(doc, body, item, "originals")
                     for item in originals]

    if isinstance(occurrences, bool) or not isinstance(occurrences, int) \
            or occurrences < 2:
        raise ValueError(f"occurrences must be an integer >= 2, got {occurrences!r}")

    dir_link = None
    axis_link = None
    if pattern_type == "linear":
        if direction is None:
            raise ValueError("linear patterns require 'direction' ({object, subelement})")
        dir_link = _resolve_linksub(doc, body, direction, "direction")
        length = _positive_number(length, "length")
    else:
        if axis is None:
            raise ValueError("polar patterns require 'axis' ({object, subelement})")
        axis_link = _resolve_linksub(doc, body, axis, "axis")
        if isinstance(angle, bool) or not isinstance(angle, (int, float)):
            raise ValueError(f"angle must be a number of degrees, got {angle!r}")
        angle = float(angle)
        if not math.isfinite(angle) or not 0 < angle <= 360:
            raise ValueError(
                f"angle must be a number of degrees in (0, 360], got {angle!r}")

    def build() -> dict[str, Any]:
        type_id = ("PartDesign::LinearPattern" if pattern_type == "linear"
                   else "PartDesign::PolarPattern")
        feat = doc.addObject(
            type_id,
            name if isinstance(name, str) and name
            else f"{body.Name}_{pattern_type.capitalize()}Pattern",
        )
        feat.Originals = original_objs
        if pattern_type == "linear":
            feat.Direction = dir_link
            feat.Length = length
        else:
            feat.Axis = axis_link
            feat.Angle = angle
        feat.Occurrences = occurrences
        feat.Reversed = bool(reversed_)
        # Adds the pattern to the Body and chains it from the current Tip.
        body.addObject(feat)
        payload: dict[str, Any] = {
            "success": True,
            "feature_name": feat.Name,
            "type_id": feat.TypeId,
            "body_name": body.Name,
            "pattern_type": pattern_type,
            "originals": [obj.Name for obj in original_objs],
            "occurrences": occurrences,
            "reversed": bool(reversed_),
            "mutation_outcome": "completed",
        }
        if pattern_type == "linear":
            payload["length"] = length
        else:
            payload["angle"] = angle
        return payload

    result = run_transaction(doc, f"Create {pattern_type} pattern on {body.Name}", build)
    FreeCAD.Console.PrintMessage(
        f"PartDesign {pattern_type} pattern '{result['feature_name']}' added to "
        f"Body '{body.Name}' via RPC.\n"
    )
    return result