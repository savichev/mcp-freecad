"""Native shape-healing checks against real FreeCAD (headless).

Drives heal_shape through a healthy box, an unrepairable solid (the guard
must reject the destructive fix and keep the original), a hollow solid with
a closed internal cavity, and the selection and error paths.
"""

import sys
from pathlib import Path

import FreeCAD as App
import Part

if str(Path(ADDON_PATH)) not in sys.path:
    sys.path.insert(0, str(ADDON_PATH))

from rpc_server.heal_shape import heal_shape  # noqa: E402

doc = App.newDocument("native_heal_shape")
try:
    box_shape = Part.makeBox(20, 10, 5)

    # --- healthy static shape: diagnosed clean, nothing replaced ---
    obj = doc.addObject("Part::Feature", "Box")
    obj.Shape = box_shape
    doc.recompute()

    result = heal_shape(doc, shape_name="Box")
    assert result["healed"] is True, result
    entry = result["shapes"][0]
    assert entry["issues_before"] == [], entry
    assert entry["applied"] == [] and entry["rejected"] == [], entry
    assert entry["before"]["valid"] is True and entry["before"]["closed"] is True

    # --- unrepairable solid: fix collapses it, so the guard rejects it ---
    broken = doc.addObject("Part::Feature", "Broken")
    broken.Shape = Part.makeSolid(Part.makeShell(box_shape.Faces[:5]))
    doc.recompute()
    assert broken.Shape.isValid() is False

    result = heal_shape(doc, shape_name="Broken")
    entry = result["shapes"][0]
    # The solid is invalid and its shell is open: both defects are reported.
    assert entry["issues_before"] == ["invalid", "open_shell"], entry
    assert entry["rejected"] == ["fix"], entry
    assert entry["applied"] == [], entry
    assert entry["healed"] is False
    # The original shape was kept, not the collapsed repair.
    assert broken.Shape.isValid() is False
    assert len(broken.Shape.Faces) == 5

    # --- hollow solid: a closed internal cavity is healthy ---
    hollow = doc.addObject("Part::Feature", "Hollow")
    cavity = Part.makeSphere(2, App.Vector(10, 5, 2.5))
    hollow.Shape = box_shape.cut(cavity)
    doc.recompute()

    result = heal_shape(doc, shape_name="Hollow")
    assert result["healed"] is True, result
    entry = result["shapes"][0]
    assert entry["issues_before"] == [], entry
    assert entry["before"]["shells"] == 2, entry

    # --- selection and error paths ---
    try:
        heal_shape(doc, shape_name="Ghost")
    except ValueError as exc:
        assert "Ghost" in str(exc)
    else:
        raise AssertionError("expected ValueError for an unknown shape")

    print("NATIVE_HEAL_SHAPE_OK")
finally:
    App.closeDocument(doc.Name)