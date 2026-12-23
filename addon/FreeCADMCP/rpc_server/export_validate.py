"""Round-trip export fidelity validation.

``export_validate`` writes each selected object to a temporary file (STEP or
BREP for shapes, STL/OBJ/3MF for meshes), imports it back into a scratch
document and compares the re-imported geometry against the original --
volume, solid count, bounding box and validity for CAD formats, volume for
mesh formats -- so an export pipeline can be trusted without a human opening
every file. The scratch document and the temporary files are cleaned up; the
original document is not modified (meshing a shape for export adds temporary
mesh objects that are removed again).

CAD files are read back with ``Part.insert`` rather than ``Import.insert``:
probing showed ``Import.insert`` rebuilding a multi-solid STEP compound into
an assembly tree whose features double-count the volume, while
``Part.insert`` reproduces it one-for-one. IGES is deliberately unsupported:
the format does not reliably preserve solids (a probed IGES round-trip
returns an open shell with zero volume), so every solid check would fail.
"""

from __future__ import annotations

import os
import shutil
import tempfile
from typing import Any

from rpc_server.file_transfer import classify_import, export_from

# STEP and BREP round-trips are exact to machine precision; 0.5% still
# catches real losses (a dropped solid, a lost fillet) while ignoring float
# noise.
_DEFAULT_CAD_TOLERANCE_PERCENT = 0.5

# STL/OBJ/3MF tessellation error grows for small curved parts (a 2.7% volume
# error on a 5 mm sphere at 0.1 mm deflection), so mesh checks get a looser
# default; pass an explicit tolerance for tighter requirements.
_DEFAULT_MESH_TOLERANCE_PERCENT = 5.0

# A round-trip runs one export/import per object and format; the cap keeps a
# huge document from spawning hundreds of files.
_MAX_OBJECTS = 20

_CAD_FORMATS = {"step", "stp", "brep"}
_MESH_FORMATS = {"stl", "obj", "3mf"}
_KNOWN_FORMATS = _CAD_FORMATS | _MESH_FORMATS


def _validate_formats(formats: Any) -> list[str]:
    if not isinstance(formats, list) or not formats:
        raise ValueError("formats must be a non-empty list")
    normalized: list[str] = []
    for fmt in formats:
        if not isinstance(fmt, str):
            raise ValueError(f"Format '{fmt!r}' must be a string")
        key = fmt.lower()
        if key in ("iges", "igs"):
            raise ValueError(
                "IGES is not supported by export_validate: the format does "
                "not reliably preserve solids, so a solid round-trip would "
                "always fail."
            )
        if key not in _KNOWN_FORMATS:
            raise ValueError(
                f"Unsupported format '{fmt}'; use one of: "
                f"{', '.join(sorted(_KNOWN_FORMATS))}."
            )
        normalized.append(key)
    return normalized


def _fmt_family(fmt: str) -> str:
    return "cad" if fmt in _CAD_FORMATS else "mesh"


def _before_measure(obj: Any) -> dict[str, Any]:
    """Measure the original object: shape geometry, or mesh volume."""
    shape = getattr(obj, "Shape", None)
    if shape is not None:
        box = shape.BoundBox
        return {
            "volume": shape.Volume,
            "solids": len(shape.Solids),
            "bbox": [box.XMin, box.YMin, box.ZMin,
                     box.XMax, box.YMax, box.ZMax],
            "valid": shape.isValid(),
        }
    mesh = getattr(obj, "Mesh", None)
    return {"volume": mesh.Volume, "solids": 0, "bbox": None, "valid": None}


def _after_measure(added: list[Any], family: str) -> dict[str, Any]:
    """Measure the re-imported objects: summed volume, solids, union bbox."""
    volume = 0.0
    solids = 0
    valid = True
    bboxes: list[list[float]] = []
    for obj in added:
        shape = getattr(obj, "Shape", None)
        if shape is not None:
            volume += shape.Volume
            solids += len(shape.Solids)
            valid = valid and shape.isValid()
            box = shape.BoundBox
            bboxes.append([box.XMin, box.YMin, box.ZMin,
                           box.XMax, box.YMax, box.ZMax])
            continue
        mesh = getattr(obj, "Mesh", None)
        if mesh is not None:
            volume += mesh.Volume
    bbox = None
    if family == "cad" and bboxes:
        bbox = ([min(b[i] for b in bboxes) for i in range(3)]
                + [max(b[i] for b in bboxes) for i in range(3, 6)])
    return {"volume": volume, "solids": solids, "bbox": bbox, "valid": valid}


def _import_back(path: str, scratch: Any) -> list[Any]:
    """Import a round-trip file into the scratch document.

    CAD files go through ``Part.insert`` (not ``Import.insert``) so a
    multi-solid compound comes back one-for-one instead of as an assembly
    tree with double-counted volumes.
    """
    family = classify_import(path)
    existing = {o.Name for o in scratch.Objects}
    if family == "cad":
        import Part
        Part.insert(path, scratch.Name)
    elif family == "mesh":
        import Mesh
        Mesh.insert(path, scratch.Name)
    else:
        raise ValueError(f"'{path}' is not a round-trip file")
    scratch.recompute()
    return [o for o in scratch.Objects if o.Name not in existing]


def _volume_ok(before: float, after: float, tolerance: float) -> bool:
    if abs(before) < 1e-12:
        return abs(after) < 1e-12
    return abs(after - before) / abs(before) * 100.0 <= tolerance


def _delta_percent(before: float, after: float) -> float | None:
    """Relative volume deviation, or None when it is not defined."""
    if abs(before) < 1e-12:
        return 0.0 if abs(after) < 1e-12 else None
    return abs(after - before) / abs(before) * 100.0


def _bbox_close(before: list[float] | None, after: list[float] | None) -> bool:
    if before is None or after is None:
        return before is after
    return all(abs(a - b) <= 1e-6 for a, b in zip(before, after))


def _round_trip(
    doc: Any, scratch: Any, workdir: str, index: int, obj: Any,
    fmt: str, family: str, tolerance: float,
) -> dict[str, Any]:
    """Export one object, import it back and compare against the original."""
    entry: dict[str, Any] = {
        "object": obj.Name,
        "format": fmt,
        "ok": False,
        "volume_before": None,
        "volume_after": None,
        "volume_delta_percent": None,
        "solids_before": None,
        "solids_after": None,
        "bbox_match": None,
        "valid": None,
        "imported": [],
        "error": None,
    }
    try:
        before = _before_measure(obj)
        entry["volume_before"] = before["volume"]
        if family == "cad":
            entry["solids_before"] = before["solids"]

        path = os.path.join(workdir, f"check{index}")
        exported = export_from(doc, [obj.Name], path, fmt)
        added = _import_back(exported["path"], scratch)
        entry["imported"] = [o.Name for o in added]

        after = _after_measure(added, family)
        entry["volume_after"] = after["volume"]
        entry["volume_delta_percent"] = _delta_percent(
            before["volume"], after["volume"])
        ok = _volume_ok(before["volume"], after["volume"], tolerance)
        if family == "cad":
            entry["solids_after"] = after["solids"]
            entry["bbox_match"] = _bbox_close(before["bbox"], after["bbox"])
            entry["valid"] = after["valid"]
            ok = (ok and entry["solids_before"] == entry["solids_after"]
                  and entry["bbox_match"] and entry["valid"])
        entry["ok"] = ok
    except Exception as exc:
        entry["error"] = f"{type(exc).__name__}: {exc}"
        entry["ok"] = False
    return entry


def export_validate(
    doc: Any,
    objects: list[str] | None = None,
    formats: list[str] | None = None,
    cad_tolerance_percent: float = _DEFAULT_CAD_TOLERANCE_PERCENT,
    mesh_tolerance_percent: float = _DEFAULT_MESH_TOLERANCE_PERCENT,
) -> dict[str, Any]:
    """Round-trip the selected objects through export and import.

    Every object is exported to a temporary file and imported back into a
    scratch document; the re-imported geometry is compared against the
    original -- volume, solid count, bounding box and validity for CAD
    formats (STEP/BREP), volume for mesh formats (STL/OBJ/3MF). A check is
    ok when the volume stays within its tolerance and the CAD structure
    (solid count, bounding box, validity) survives. ``objects`` defaults to
    every object with a shape or mesh (at most ``_MAX_OBJECTS``); ``formats``
    defaults to ``["step", "stl"]``, and a format that does not apply to an
    object is skipped (CAD export needs a Part shape). The scratch document
    and the temporary files are removed afterwards; the original document is
    not modified.
    """
    if objects is None:
        targets = [o for o in doc.Objects
                   if getattr(o, "Shape", None) is not None
                   or getattr(o, "Mesh", None) is not None]
        if not targets:
            raise ValueError(
                f"Document '{doc.Name}' has no objects with a shape or mesh.")
    else:
        if not isinstance(objects, list) or not objects:
            raise ValueError("objects must be a non-empty list of names")
        targets = []
        for name in objects:
            obj = doc.getObject(name)
            if obj is None:
                raise ValueError(
                    f"Object '{name}' not found in document '{doc.Name}'.")
            if (getattr(obj, "Shape", None) is None
                    and getattr(obj, "Mesh", None) is None):
                raise ValueError(
                    f"Object '{name}' has neither a Shape nor a Mesh; "
                    "export_validate works on geometry objects.")
            targets.append(obj)
    if len(targets) > _MAX_OBJECTS:
        raise ValueError(
            f"export_validate checks at most {_MAX_OBJECTS} objects, got "
            f"{len(targets)}; name a smaller set with 'objects'."
        )
    normalized = _validate_formats(
        ["step", "stl"] if formats is None else formats)

    workdir = tempfile.mkdtemp(prefix="mcp_export_validate_")
    try:
        import FreeCAD
        scratch = FreeCAD.newDocument(f"_mcp_export_validate_{os.getpid()}")
        try:
            checks: list[dict[str, Any]] = []
            for index, obj in enumerate(targets):
                has_shape = getattr(obj, "Shape", None) is not None
                for fmt in normalized:
                    family = _fmt_family(fmt)
                    if family == "cad" and not has_shape:
                        continue
                    tolerance = (cad_tolerance_percent if family == "cad"
                                 else mesh_tolerance_percent)
                    checks.append(_round_trip(doc, scratch, workdir, index,
                                              obj, fmt, family, tolerance))
        finally:
            try:
                FreeCAD.closeDocument(scratch.Name)
            except Exception:
                pass
    finally:
        shutil.rmtree(workdir, ignore_errors=True)

    return {
        "success": True,
        "document": doc.Name,
        "objects_checked": len(targets),
        "checks_run": len(checks),
        "ok": all(c["ok"] for c in checks),
        "checks": checks,
        "failures": [c for c in checks if not c["ok"]],
    }