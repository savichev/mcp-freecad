"""Shape validation and guarded repair for static Part::Feature shapes.

``heal_shape`` diagnoses every shape (or one) in the document -- validity,
closedness, topology counts, volume and area -- and repairs what it safely
can. The only automatic repair is OCCT's ``fix``, and only when the repaired
copy passes a destruction guard: probing showed ``fix`` collapsing an
unrepairable solid from five faces to one (area 500 to 50, volume 800 to 0),
so a repair that loses most of the geometry is rejected and the original
shape is kept.

Parametric features (``Part::Box``, booleans, ...) are not healed: their
shapes are regenerated from parameters on recompute, so a replaced shape
would not stick. ``sewShape``, ``removeSplitter`` and ``removeInternalWires``
exist on shapes but are deliberately not applied automatically: sewing closed
no hole in the probed cases, and the other two change the representation or
delete holes rather than heal them.
"""

from __future__ import annotations

from typing import Any

_SHAPE_TYPE = "Part::Feature"

# OCCT ShapeFix working precision and the minimum/maximum tolerances it may
# produce.
_FIX_TOLERANCES = (1e-7, 1e-7, 1e-3)

# A repair that keeps less than half of the geometry is a collapse, not a
# fix.
_GUARD_FACTOR = 0.5


def _closed(shape: Any) -> bool:
    """Whether every shell of the shape is closed (solids need this)."""
    shells = shape.Shells
    if shells:
        return all(shell.isClosed() for shell in shells)
    return bool(shape.isClosed())


def _stats(shape: Any) -> dict[str, Any]:
    """Capture the health statistics of one shape."""
    return {
        "valid": bool(shape.isValid()),
        "closed": _closed(shape),
        "solids": len(shape.Solids),
        "shells": len(shape.Shells),
        "faces": len(shape.Faces),
        "edges": len(shape.Edges),
        "volume": shape.Volume,
        "area": shape.Area,
    }


def _issues(stats: dict[str, Any]) -> list[str]:
    issues: list[str] = []
    if not stats["valid"]:
        issues.append("invalid")
    # An open shell is only a defect inside a solid; a surface model made of
    # open shells is legitimate.
    if stats["solids"] and not stats["closed"]:
        issues.append("open_shell")
    return issues


def _destroyed(before: dict[str, Any], after: dict[str, Any]) -> bool:
    """True when a repair collapsed the geometry instead of fixing it."""
    if before["faces"] and after["faces"] * 2 < before["faces"]:
        return True
    if before["area"] > 0 and after["area"] < before["area"] * _GUARD_FACTOR:
        return True
    if (before["volume"] > 0
            and after["volume"] < before["volume"] * _GUARD_FACTOR):
        return True
    return False


def _select(doc: Any, shape_name: str | None) -> list[Any]:
    shapes = [obj for obj in doc.Objects
              if getattr(obj, "TypeId", "") == _SHAPE_TYPE
              and getattr(obj, "Shape", None) is not None
              and not obj.Shape.isNull()]
    if shape_name is None:
        return shapes
    obj = doc.getObject(shape_name)
    if (obj is None or getattr(obj, "TypeId", "") != _SHAPE_TYPE
            or getattr(obj, "Shape", None) is None or obj.Shape.isNull()):
        raise ValueError(f"Shape object '{shape_name}' not found.")
    return [obj]


def _heal(obj: Any) -> tuple[dict[str, Any], Any]:
    """Diagnose one shape object and repair it when that is safe.

    Returns the report entry and the replacement shape -- None when nothing
    was repaired or the repair was rejected by the destruction guard.
    """
    shape = obj.Shape
    before = _stats(shape)
    issues_before = _issues(before)
    applied: list[str] = []
    rejected: list[str] = []
    after, issues_after = before, issues_before
    replacement = None

    if "invalid" in issues_before:
        candidate = shape.copy()
        candidate.fix(*_FIX_TOLERANCES)
        candidate_stats = _stats(candidate)
        if _destroyed(before, candidate_stats):
            rejected.append("fix")
        else:
            applied.append("fix")
            after = candidate_stats
            issues_after = _issues(candidate_stats)
            replacement = candidate

    entry = {
        "name": obj.Name,
        "before": before,
        "after": after,
        "applied": applied,
        "rejected": rejected,
        "issues_before": issues_before,
        "issues_after": issues_after,
        "healed": not issues_after,
    }
    return entry, replacement


def heal_shape(doc: Any, shape_name: str | None = None) -> dict[str, Any]:
    """Diagnose and guarded-repair the document's static shapes.

    Every ``Part::Feature`` shape (or the one named) is diagnosed --
    validity, closedness, topology counts, volume and area. An invalid
    shape is offered OCCT's ``fix`` on a copy, accepted only when the repair
    keeps the geometry and rejected otherwise, in which case the original
    shape is kept and reported. Each object's entry carries before/after
    statistics, the applied and rejected steps, and whether it ended
    healthy; the whole pass runs in one transaction.
    """
    shapes = _select(doc, shape_name)

    from rpc_server.transaction import run_modification

    healed: list[dict[str, Any]] = []

    def apply() -> None:
        for obj in shapes:
            try:
                entry, replacement = _heal(obj)
                if replacement is not None:
                    obj.Shape = replacement
                healed.append(entry)
            except Exception as exc:
                healed.append({"name": obj.Name, "healed": False,
                               "error": f"{type(exc).__name__}: {exc}"})

    run_modification(doc, "Heal shapes", apply)
    return {
        "success": True,
        "document": doc.Name,
        "objects_healed": len(healed),
        "healed": all(entry.get("healed", False) for entry in healed),
        "shapes": healed,
    }