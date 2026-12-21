"""Compare two model states and report what changed between them.

``diff_models`` turns any two FreeCAD documents -- two open documents, or an
open document and a model loaded from a file -- into a structured report:

* objects present on both sides are compared geometrically (volume, bounding
  box, placement, validity, type);
* objects only on the current side are *added*, only on the reference side
  are *removed*;
* an added object whose geometry and type exactly match a removed one is
  reported as a *rename* instead, so a renamed object does not read as one
  deletion plus one creation.

The reference side is the "before" state: ``volume_before`` is measured on
the reference document and ``volume_after`` on the current one. Both
documents are recomputed first so the measurements reflect the current
parameters; neither document is otherwise modified.
"""

from __future__ import annotations

from typing import Any

# Tolerance for "same geometry" comparisons; OCCT volumes carry float noise
# well above exact equality (shared with the design-table module).
_COMPARE_TOLERANCE = 1e-6


def _snapshot(obj: Any) -> dict[str, Any]:
    """Capture the geometry-relevant state of one object."""
    snap: dict[str, Any] = {
        "type_id": obj.TypeId,
        "volume": None,
        "bbox": None,
        "valid": None,
        "placement": None,
    }
    shape = getattr(obj, "Shape", None)
    if shape is not None:
        try:
            box = shape.BoundBox
            snap["volume"] = shape.Volume
            snap["bbox"] = [box.XMin, box.YMin, box.ZMin,
                            box.XMax, box.YMax, box.ZMax]
            snap["valid"] = shape.isValid()
        except Exception:
            pass
    try:
        placement = obj.Placement
        rotation = placement.Rotation.Q
        snap["placement"] = [placement.Base.x, placement.Base.y, placement.Base.z,
                             rotation[0], rotation[1], rotation[2], rotation[3]]
    except Exception:
        pass
    return snap


def _numbers_close(before: Any, after: Any) -> bool:
    if before is None or after is None:
        return before is after
    if isinstance(before, (list, tuple)):
        return len(before) == len(after) and all(
            _numbers_close(a, b) for a, b in zip(before, after)
        )
    return abs(float(before) - float(after)) <= _COMPARE_TOLERANCE


def _geometry_close(left: dict[str, Any], right: dict[str, Any]) -> bool:
    return (_numbers_close(left.get("volume"), right.get("volume"))
            and _numbers_close(left.get("bbox"), right.get("bbox"))
            and _numbers_close(left.get("placement"), right.get("placement")))


def _select(doc: Any, names: list[str] | None) -> dict[str, Any]:
    """Pick the objects to compare, keyed by name."""
    if names is None:
        return {obj.Name: obj for obj in doc.Objects}
    by_name = {obj.Name: obj for obj in doc.Objects}
    return {name: by_name[name] for name in names if name in by_name}


def _match_renames(
    added: list[str], removed: list[str],
    current: dict[str, dict[str, Any]], reference: dict[str, dict[str, Any]],
) -> tuple[list[dict[str, str]], list[str], list[str]]:
    """Pair an added object with a removed one of identical geometry and type.

    A rename shows up as one object missing from the current side and another
    appearing on it; when the geometry matches exactly, reporting that pair as
    a rename is more useful than two structural changes. Matching is greedy
    and deterministic: each added name takes the first removed name it fits.
    """
    renamed: list[dict[str, str]] = []
    still_added: list[str] = []
    taken: set[str] = set()
    for name in added:
        match = None
        for other in removed:
            if other in taken:
                continue
            if (current[name].get("type_id") == reference[other].get("type_id")
                    and _geometry_close(current[name], reference[other])):
                match = other
                break
        if match is None:
            still_added.append(name)
        else:
            taken.add(match)
            renamed.append({"from": match, "to": name,
                            "type_id": current[name].get("type_id")})
    still_removed = [name for name in removed if name not in taken]
    return renamed, still_added, still_removed


def diff_models(
    doc: Any, other: Any, objects: list[str] | None = None,
) -> dict[str, Any]:
    """Compare document ``doc`` (current) against ``other`` (reference).

    ``objects`` optionally limits the comparison to named objects; a name
    must exist on at least one side. Returns per-object geometric deltas for
    the common objects plus the added/removed/renamed lists.
    """
    if doc is other or doc.Name == other.Name:
        raise ValueError("The two documents must differ.")
    if objects is not None:
        if not isinstance(objects, list) or not objects:
            raise ValueError("objects must be a non-empty list of names")
        if any(not isinstance(name, str) or not name for name in objects):
            raise ValueError("objects must contain non-empty names")
        known = ({obj.Name for obj in doc.Objects}
                 | {obj.Name for obj in other.Objects})
        unknown = [name for name in objects if name not in known]
        if unknown:
            raise ValueError(
                "Objects not found in either document: " + ", ".join(unknown)
            )

    recompute_errors: list[str] = []
    for side, document in ((doc.Name, doc), (other.Name, other)):
        try:
            document.recompute()
        except Exception as exc:
            recompute_errors.append(
                f"{side} recompute: {type(exc).__name__}: {exc}"
            )

    current_objs = _select(doc, objects)
    reference_objs = _select(other, objects)
    current = {name: _snapshot(obj) for name, obj in current_objs.items()}
    reference = {name: _snapshot(obj) for name, obj in reference_objs.items()}

    common = sorted(set(current) & set(reference))
    added = sorted(set(current) - set(reference))
    removed = sorted(set(reference) - set(current))
    renamed, added, removed = _match_renames(added, removed, current, reference)

    report: list[dict[str, Any]] = []
    changed_count = 0
    for name in common:
        now, before = current[name], reference[name]
        type_changed = now.get("type_id") != before.get("type_id")
        volume_before, volume_after = before.get("volume"), now.get("volume")
        delta = None
        if volume_before is not None and volume_after is not None:
            delta = volume_after - volume_before
        bbox_changed = not _numbers_close(before.get("bbox"), now.get("bbox"))
        placement_changed = not _numbers_close(
            before.get("placement"), now.get("placement"))
        valid_changed = before.get("valid") != now.get("valid")
        changed = bool(type_changed or bbox_changed or placement_changed
                       or valid_changed
                       or not _numbers_close(volume_before, volume_after))
        changed_count += int(changed)
        report.append({
            "name": name,
            "changed": changed,
            "type_id_before": before.get("type_id"),
            "type_id_after": now.get("type_id"),
            "type_changed": type_changed,
            "volume_before": volume_before,
            "volume_after": volume_after,
            "volume_delta": delta,
            "bbox_before": before.get("bbox"),
            "bbox_after": now.get("bbox"),
            "bbox_changed": bbox_changed,
            "placement_changed": placement_changed,
            "valid_before": before.get("valid"),
            "valid_after": now.get("valid"),
        })

    identical = not (changed_count or added or removed or renamed)
    return {
        "success": True,
        "document": doc.Name,
        "reference": {"kind": "document", "name": other.Name},
        "identical": identical,
        "summary": {
            "compared": len(common),
            "changed": changed_count,
            "added": len(added),
            "removed": len(removed),
            "renamed": len(renamed),
        },
        "objects": report,
        "added": added,
        "removed": removed,
        "renamed": renamed,
        "recompute_errors": recompute_errors,
    }