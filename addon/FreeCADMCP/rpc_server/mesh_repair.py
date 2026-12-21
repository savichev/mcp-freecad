"""Mesh validation and conservative repair for Mesh::Feature objects.

``check_mesh`` reports the health of the document's meshes: solidity,
non-manifold facets, self-intersections, connected components, volume and
bounding box. ``repair_mesh`` then fixes what it safely can -- structural
cleanup, non-manifold facet removal and hole filling -- in one transaction
and reports the before/after statistics.

Self-intersections are reported, not repaired: FreeCAD's
``fixSelfIntersections`` deletes every facet involved in an intersection,
which on overlapping bodies removes most of the mesh and leaves it open, so
the check report is the safe output there. ``fillupHoles`` takes the maximum
number of boundary edges a hole may have, so the repair threshold is a
parameter rather than a guess.
"""

from __future__ import annotations

from typing import Any

_MESH_TYPE = "Mesh::Feature"

# Structural cleanup stages, verified as no-ops on healthy meshes, so they
# run unconditionally before the conditional repairs.
_STRUCTURAL_STAGES = (
    "removeInvalidPoints",
    "removeDuplicatedPoints",
    "removeDuplicatedFacets",
    "fixIndices",
    "rebuildNeighbourHood",
    "fixDegenerations",
)

# Self-intersection pairs are heavy to list, so only a sample reaches the
# report; the count is exact.
_SAMPLE_LIMIT = 5


def _stats(mesh: Any) -> dict[str, Any]:
    """Capture the health statistics of one mesh."""
    box = mesh.BoundBox
    try:
        pairs = mesh.getSelfIntersections()
    except Exception:
        pairs = []
    return {
        "points": mesh.CountPoints,
        "facets": mesh.CountFacets,
        "is_solid": bool(mesh.isSolid()),
        "non_manifold": bool(mesh.hasNonManifolds()),
        "self_intersections": len(pairs),
        "self_intersection_samples": [[pair[0], pair[1]]
                                      for pair in pairs[:_SAMPLE_LIMIT]],
        "components": mesh.countComponents(),
        "volume": mesh.Volume,
        "bbox": [box.XMin, box.YMin, box.ZMin, box.XMax, box.YMax, box.ZMax],
    }


def _issues(stats: dict[str, Any]) -> list[str]:
    issues: list[str] = []
    if not stats["is_solid"]:
        issues.append("open")
    if stats["non_manifold"]:
        issues.append("non_manifold")
    if stats["self_intersections"]:
        issues.append("self_intersections")
    return issues


def _select(doc: Any, mesh_name: str | None) -> list[Any]:
    meshes = [obj for obj in doc.Objects
              if getattr(obj, "TypeId", "") == _MESH_TYPE]
    if mesh_name is None:
        return meshes
    obj = doc.getObject(mesh_name)
    if obj is None or getattr(obj, "TypeId", "") != _MESH_TYPE:
        raise ValueError(f"Mesh object '{mesh_name}' not found.")
    return [obj]


def check_mesh(doc: Any, mesh_name: str | None = None) -> dict[str, Any]:
    """Report the health of every mesh (or one) in the document.

    A mesh is healthy when it is solid (no holes), has no non-manifold facets
    and no self-intersections. Multiple connected components are reported but
    are not a defect -- an assembly mesh legitimately has them.
    """
    meshes = _select(doc, mesh_name)
    recompute_errors: list[str] = []
    try:
        doc.recompute()
    except Exception as exc:
        recompute_errors.append(f"recompute: {type(exc).__name__}: {exc}")

    objects: list[dict[str, Any]] = []
    for obj in meshes:
        mesh = getattr(obj, "Mesh", None)
        if mesh is None:
            objects.append({"name": obj.Name, "ok": False,
                            "error": "object carries no mesh"})
            continue
        try:
            stats = _stats(mesh)
        except Exception as exc:
            objects.append({"name": obj.Name, "ok": False,
                            "error": f"{type(exc).__name__}: {exc}"})
            continue
        issues = _issues(stats)
        objects.append({"name": obj.Name, **stats, "issues": issues,
                        "ok": not issues})

    return {
        "success": True,
        "document": doc.Name,
        "objects_checked": len(objects),
        "ok": (all(entry["ok"] for entry in objects)
               and not recompute_errors),
        "objects": objects,
        "recompute_errors": recompute_errors,
    }


def repair_mesh(doc: Any, mesh_name: str | None = None,
                max_hole_edges: int = 1000) -> dict[str, Any]:
    """Conservatively repair the document's meshes in one transaction.

    Structural cleanup always runs (no-ops on healthy meshes); non-manifold
    facets are removed when present and holes with at most ``max_hole_edges``
    boundary edges are filled when the mesh is open. Self-intersections are
    left alone and reported. Each repaired object's before/after statistics
    are returned; an object whose repair raises is reported, not raised.
    """
    meshes = _select(doc, mesh_name)
    if (not isinstance(max_hole_edges, int) or isinstance(max_hole_edges, bool)
            or max_hole_edges < 1):
        raise ValueError("max_hole_edges must be a positive integer")

    from rpc_server.transaction import run_modification

    repaired: list[dict[str, Any]] = []

    def apply() -> None:
        for obj in meshes:
            mesh = getattr(obj, "Mesh", None)
            if mesh is None:
                repaired.append({"name": obj.Name, "fixed": False,
                                 "error": "object carries no mesh"})
                continue
            try:
                before = _stats(mesh)
                fixed = mesh.copy()
                for stage in _STRUCTURAL_STAGES:
                    getattr(fixed, stage)()
                applied = ["structural_cleanup"]
                if fixed.hasNonManifolds():
                    fixed.removeNonManifolds()
                    applied.append("removeNonManifolds")
                if not fixed.isSolid():
                    fixed.fillupHoles(max_hole_edges)
                    applied.append("fillupHoles")
                after = _stats(fixed)
                obj.Mesh = fixed
                repaired.append({
                    "name": obj.Name,
                    "before": before,
                    "after": after,
                    "applied": applied,
                    "issues_before": _issues(before),
                    "issues_after": _issues(after),
                    "fixed": not _issues(after),
                })
            except Exception as exc:
                repaired.append({"name": obj.Name, "fixed": False,
                                 "error": f"{type(exc).__name__}: {exc}"})

    run_modification(doc, "Repair meshes", apply)
    return {
        "success": True,
        "document": doc.Name,
        "objects_repaired": len(repaired),
        "fixed": all(entry.get("fixed", False) for entry in repaired),
        "meshes": repaired,
    }