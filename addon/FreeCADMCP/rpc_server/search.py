"""Object search and filtering for the ``find_objects`` RPC handler.

Pure filtering over ``doc.Objects``; only objects exposing a ``Shape``
contribute a volume, and volume filters skip objects without one. No GUI and
no geometry evaluation beyond reading ``Shape.Volume``.
"""

from __future__ import annotations

from typing import Any


def filter_objects(
    doc: Any,
    type_id: str | None = None,
    name_contains: str | None = None,
    has_shape: bool | None = None,
    volume_min: float | None = None,
    volume_max: float | None = None,
    limit: int = 100,
) -> dict[str, Any]:
    """Return objects matching every provided filter, capped at ``limit``.

    ``name_contains`` matches the object's internal ``Name``. Each match is
    ``{name, type_id, label}`` plus ``volume`` when the object has a Shape.
    ``count`` is the total number of matches before truncation and
    ``truncated`` reports whether ``limit`` cut any off.
    """
    if isinstance(limit, bool) or not isinstance(limit, int) or limit < 1:
        raise ValueError(f"limit must be a positive integer, got {limit!r}")

    matched: list[dict[str, Any]] = []
    for obj in doc.Objects:
        if type_id is not None and obj.TypeId != type_id:
            continue
        if name_contains is not None and name_contains not in obj.Name:
            continue
        shape = getattr(obj, "Shape", None)
        if has_shape is True and shape is None:
            continue
        if has_shape is False and shape is not None:
            continue
        volume = None
        if shape is not None:
            try:
                volume = float(shape.Volume)
            except Exception:
                volume = None
        if volume_min is not None or volume_max is not None:
            # A volume filter requires a computable volume in range.
            if volume is None:
                continue
            if volume_min is not None and volume < volume_min:
                continue
            if volume_max is not None and volume > volume_max:
                continue
        entry: dict[str, Any] = {"name": obj.Name, "type_id": obj.TypeId, "label": obj.Label}
        if volume is not None:
            entry["volume"] = volume
        matched.append(entry)

    truncated = len(matched) > limit
    return {"matches": matched[:limit], "count": len(matched), "truncated": truncated}