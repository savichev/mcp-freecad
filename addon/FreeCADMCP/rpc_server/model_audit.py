"""One-pass model quality audit.

``audit_model`` runs every read-only validator over a document in a single
pass -- shape diagnosis (without repair), mesh health, drawing design rules,
pairwise body interference and a model overview -- and aggregates the
results into one severity report. Errors are states that make the model
untrustworthy (invalid shapes, self-intersecting or non-manifold meshes,
interfering bodies, unusable drawing pages); warnings are suspicious but
legitimate states (open meshes and shells, drawing layout problems); info
carries the informational findings such as empty title-block fields.
Nothing is modified; a failing sub-check is reported instead of aborting.
"""

from __future__ import annotations

from typing import Any

from rpc_server.drawing_validation import validate_drawing
from rpc_server.heal_shape import _SHAPE_TYPE, _issues, _stats
from rpc_server.measurements import inspect_model
from rpc_server.mesh_repair import check_mesh

# Drawing issue kinds mapped to audit severity: a missing template makes the
# page unusable, layout and reference problems are warnings, and empty title
# fields are informational.
_DRAWING_SEVERITY = {
    "missing_template": "error",
    "orphan_view": "warning",
    "view_off_page": "warning",
    "overlapping_views": "warning",
    "stale_dimension": "warning",
    "bom_mismatch": "warning",
    "empty_title_field": "info",
}

# Mesh issue kinds: holes are suspicious rather than fatal (surface meshes
# are legitimate), while non-manifold facets and self-intersections are
# real defects.
_MESH_SEVERITY = {
    "open": "warning",
    "non_manifold": "error",
    "self_intersections": "error",
}


def _drawing_issue_message(issue: dict[str, Any]) -> str:
    kind = issue.get("kind", "issue")
    if kind == "missing_template":
        return "page has no template"
    if kind == "empty_title_field":
        return f"title block field '{issue.get('field')}' is empty"
    if kind == "orphan_view":
        return f"view '{issue.get('view')}' lost its source object"
    if kind == "view_off_page":
        return f"view '{issue.get('view')}' falls outside the page"
    if kind == "overlapping_views":
        return f"views {issue.get('views')} overlap"
    if kind == "stale_dimension":
        return (f"dimension '{issue.get('dimension')}' is stale: "
                f"{issue.get('reason', 'cannot be measured')}")
    if kind == "bom_mismatch":
        differences = issue.get("differences", [])
        return (f"BOM table '{issue.get('sheet')}' does not match the "
                f"document: {len(differences)} difference(s)")
    return kind.replace("_", " ")


def audit_model(doc: Any) -> dict[str, Any]:
    """Run every read-only validator over the document in one pass.

    The document is recomputed once so the checks see current geometry, then
    shape diagnosis, mesh health, drawing design rules, interference and the
    model overview are aggregated into findings with severities. The verdict
    is ``fail`` when any error was found, ``warn`` when only warnings or
    info remain, and ``pass`` when the document is clean.
    """
    findings: list[dict[str, Any]] = []

    def add(severity: str, check: str, message: str,
            obj: str | None = None) -> None:
        findings.append({"severity": severity, "check": check,
                         "object": obj, "message": message})

    try:
        doc.recompute()
    except Exception as exc:
        add("error", "model", f"recompute: {type(exc).__name__}: {exc}")

    # --- model overview and interference ---
    model: dict[str, Any] = {}
    try:
        model = inspect_model(doc)
    except Exception as exc:
        add("error", "model",
            f"inspection failed: {type(exc).__name__}: {exc}")
    for finding in model.get("interference", []):
        pair = " and ".join(finding.get("objects", []))
        if "error" in finding:
            add("warning", "interference",
                f"could not compare '{pair}': {finding['error']}")
        else:
            volume = round(float(finding.get("common_volume", 0.0)), 3)
            add("error", "interference",
                f"bodies '{pair}' overlap (common volume {volume} mm3)")

    # --- shape diagnosis (no repair) ---
    shapes_checked = 0
    shapes_healthy = 0
    for obj in doc.Objects:
        if getattr(obj, "TypeId", "") != _SHAPE_TYPE:
            continue
        shape = getattr(obj, "Shape", None)
        if shape is None or shape.isNull():
            continue
        shapes_checked += 1
        try:
            stats = _stats(shape)
            issues = _issues(stats)
        except Exception as exc:
            add("warning", "shape",
                f"diagnosis failed: {type(exc).__name__}: {exc}", obj.Name)
            continue
        if not issues:
            shapes_healthy += 1
        if "invalid" in issues:
            add("error", "shape", "shape is invalid (failed BRep check)",
                obj.Name)
        if "open_shell" in issues:
            add("warning", "shape",
                "solid has an open shell (not watertight)", obj.Name)

    # --- mesh health ---
    meshes_checked = 0
    meshes_healthy = 0
    try:
        mesh_report = check_mesh(doc)
    except Exception as exc:
        mesh_report = {}
        add("error", "mesh",
            f"mesh check failed: {type(exc).__name__}: {exc}")
    for entry in mesh_report.get("objects", []):
        meshes_checked += 1
        if entry.get("ok"):
            meshes_healthy += 1
            continue
        if "error" in entry:
            add("warning", "mesh", entry["error"], entry.get("name"))
            continue
        for issue in entry.get("issues", []):
            add(_MESH_SEVERITY.get(issue, "warning"), "mesh",
                f"mesh is {issue.replace('_', ' ')}", entry.get("name"))

    # --- drawing design rules ---
    pages_checked = 0
    pages_valid = 0
    try:
        drawing_report = validate_drawing(doc)
    except Exception as exc:
        drawing_report = {}
        add("error", "drawing",
            f"drawing validation failed: {type(exc).__name__}: {exc}")
    for page in drawing_report.get("pages", []):
        pages_checked += 1
        if not page.get("issues"):
            pages_valid += 1
        for issue in page.get("issues", []):
            severity = _DRAWING_SEVERITY.get(issue.get("kind"), "warning")
            add(severity, "drawing", _drawing_issue_message(issue),
                page.get("name"))
    for error in drawing_report.get("recompute_errors", []):
        add("error", "drawing", error)

    error_count = sum(1 for f in findings if f["severity"] == "error")
    warning_count = sum(1 for f in findings if f["severity"] == "warning")
    info_count = sum(1 for f in findings if f["severity"] == "info")
    if error_count:
        verdict = "fail"
    elif warning_count:
        verdict = "warn"
    else:
        verdict = "pass"

    return {
        "success": True,
        "document": doc.Name,
        "verdict": verdict,
        "ok": verdict == "pass",
        "error_count": error_count,
        "warning_count": warning_count,
        "info_count": info_count,
        "findings": findings,
        "checks": {
            "model": {
                "object_count": model.get("object_count", 0),
                "drawing_pages": len(model.get("drawing_pages", [])),
                "fem_analyses": len(model.get("fem_analyses", [])),
            },
            "shapes": {"checked": shapes_checked, "healthy": shapes_healthy},
            "meshes": {"checked": meshes_checked, "healthy": meshes_healthy},
            "drawings": {"checked": pages_checked, "valid": pages_valid},
            "interference": {
                "interfering_pairs": len(model.get("interference", [])),
            },
        },
    }