"""Read-only design-rule checks for TechDraw drawing pages.

``validate_drawing`` inspects drawing pages without modifying them and
reports the issues a draughtsman would catch by eye:

* views whose footprint falls outside the page;
* views whose footprints overlap;
* views whose source object is gone (an orphan left behind by a deletion);
* dimensions that no longer resolve or no longer measure;
* title-block fields that were never filled in;
* BOM tables that no longer match the document's solids.

The document is recomputed first so pending changes settle; nothing else is
touched. TechDraw view geometry is view-local, centred on the view origin,
with the scale and rotation already applied, so a view's page footprint is
the union of its visible-edge bounding boxes shifted by the view position.
Views without projected geometry (annotations, spreadsheet tables, failed
projections) fall back to a centre-point check, which is approximate by
necessity.
"""

from __future__ import annotations

import re
from typing import Any

from rpc_server.drawings import _collect_bom_rows

_PAGE_TYPE = "TechDraw::DrawPage"
_PART_VIEW_TYPE = "TechDraw::DrawViewPart"
_ANNOTATION_VIEW_TYPE = "TechDraw::DrawViewAnnotation"
_SHEET_VIEW_TYPE = "TechDraw::DrawViewSpreadsheet"
_DIMENSION_TYPE = "TechDraw::DrawViewDimension"
_SHEET_TYPE = "Spreadsheet::Sheet"

# Edge geometry carries float noise; treat sub-micron gaps as touching.
_EPS = 1e-6
# Auto-collected BOM volumes are rounded to 3 decimals before they reach the
# sheet, so compare at that resolution.
_BOM_VOLUME_TOLERANCE = 0.001


def _view_footprint(view: Any) -> list[float] | None:
    """Page-space footprint ``[xmin, ymin, xmax, ymax]``, or ``None``.

    ``None`` means the view projects no geometry (an annotation, a spreadsheet
    table, or a failed projection), and the caller falls back to checking the
    view position alone.
    """
    get_edges = getattr(view, "getVisibleEdges", None)
    if get_edges is None:
        return None
    try:
        edges = get_edges()
    except Exception:
        return None
    if not edges:
        return None
    bounds = None
    for edge in edges:
        try:
            box = edge.BoundBox
        except Exception:
            continue
        if bounds is None:
            bounds = [box.XMin, box.YMin, box.XMax, box.YMax]
        else:
            bounds[0] = min(bounds[0], box.XMin)
            bounds[1] = min(bounds[1], box.YMin)
            bounds[2] = max(bounds[2], box.XMax)
            bounds[3] = max(bounds[3], box.YMax)
    if bounds is None:
        return None
    x = float(view.X)
    y = float(view.Y)
    return [x + bounds[0], y + bounds[1], x + bounds[2], y + bounds[3]]


def _outside_page(footprint: list[float], width: float, height: float) -> bool:
    xmin, ymin, xmax, ymax = footprint
    return (xmin < -_EPS or ymin < -_EPS
            or (width and xmax > width + _EPS)
            or (height and ymax > height + _EPS))


def _parse_cell(ref: Any) -> tuple[str, int]:
    match = re.fullmatch(r"([A-Za-z]+)(\d+)", str(ref).strip())
    if not match:
        raise ValueError(f"Invalid spreadsheet cell reference: {ref!r}")
    return match.group(1).upper(), int(match.group(2))


def _cell_text(sheet: Any, column: str, row: int) -> str:
    try:
        content = str(sheet.getContents(f"{column}{row}"))
    except Exception:
        return ""
    if content.startswith("'"):
        # FreeCAD marks forced text with a leading apostrophe the GUI hides.
        content = content[1:]
    return content.strip()


def _check_bom(doc: Any, view: Any) -> dict[str, Any] | None:
    """Compare one spreadsheet view's rows against the document's solids."""
    sheet = view.Source
    if sheet is None or getattr(sheet, "TypeId", "") != _SHEET_TYPE:
        return None
    try:
        _, start_row = _parse_cell(view.CellStart)
        _, end_row = _parse_cell(view.CellEnd)
    except ValueError:
        return None
    found: list[dict[str, Any]] = []
    for row in range(start_row + 1, end_row + 1):
        name = _cell_text(sheet, "B", row)
        quantity = _cell_text(sheet, "C", row)
        volume = _cell_text(sheet, "D", row)
        if not name and not quantity:
            continue
        found.append({"row": row, "name": name, "quantity": quantity,
                      "volume": volume})
    try:
        expected = _collect_bom_rows(doc, None)
    except ValueError:
        expected = []

    differences: list[str] = []
    if len(found) != len(expected):
        differences.append(
            f"the sheet has {len(found)} row(s), the document's solids give {len(expected)}"
        )
    for index, row in enumerate(expected):
        if index >= len(found):
            differences.append(f"row {index + 2}: missing '{row['name']}'")
            continue
        actual = found[index]
        if actual["name"] != str(row["name"]):
            differences.append(
                f"row {actual['row']}: name {actual['name']!r} != {row['name']!r}"
            )
        try:
            quantity_ok = abs(float(actual["quantity"]) - float(row["quantity"])) <= _EPS
        except ValueError:
            quantity_ok = False
        if not quantity_ok:
            differences.append(
                f"row {actual['row']}: quantity {actual['quantity']!r} != {row['quantity']}"
            )
        expected_volume = row.get("volume")
        if expected_volume is None:
            continue
        try:
            volume_ok = (abs(float(actual["volume"]) - float(expected_volume))
                         <= _BOM_VOLUME_TOLERANCE)
        except ValueError:
            volume_ok = False
        if not volume_ok:
            differences.append(
                f"row {actual['row']}: volume {actual['volume']!r} != {expected_volume}"
            )
    return {"sheet": sheet.Name, "rows": len(found),
            "matches": not differences, "differences": differences}


def _missing_references(view: Any, doc_names: set[str]) -> list[str]:
    """Names a dimension references that the document no longer holds."""
    missing: list[str] = []
    for prop in ("References2D", "References3D"):
        try:
            refs = getattr(view, prop, None) or ()
        except Exception:
            continue
        for entry in refs:
            try:
                name = entry[0].Name
            except Exception:
                missing.append("<deleted object>")
                continue
            if name not in doc_names:
                missing.append(name)
    return missing


def _check_page(doc: Any, page_obj: Any) -> dict[str, Any]:
    issues: list[dict[str, Any]] = []
    views = list(page_obj.Views)

    template = getattr(page_obj, "Template", None)
    width = float(page_obj.PageWidth or 0.0)
    height = float(page_obj.PageHeight or 0.0)
    if template is not None:
        if not width:
            width = float(template.Width)
        if not height:
            height = float(template.Height)

    if template is None:
        issues.append({"kind": "missing_template"})
    else:
        try:
            texts = template.EditableTexts
        except Exception:
            texts = {}
        for field in sorted(texts):
            if not str(texts[field]).strip():
                issues.append({"kind": "empty_title_field", "field": field})

    footprints: list[tuple[Any, list[float]]] = []
    for view in views:
        type_id = getattr(view, "TypeId", "")
        if type_id in (_PART_VIEW_TYPE, _SHEET_VIEW_TYPE) and not getattr(view, "Source", None):
            issues.append({"kind": "orphan_view", "view": view.Name,
                           "type_id": type_id})
        footprint = _view_footprint(view)
        if footprint is not None:
            footprints.append((view, footprint))
            if _outside_page(footprint, width, height):
                issues.append({"kind": "view_off_page", "view": view.Name,
                               "footprint": [round(v, 3) for v in footprint],
                               "page": [width, height]})
        elif type_id in (_PART_VIEW_TYPE, _ANNOTATION_VIEW_TYPE, _SHEET_VIEW_TYPE):
            x, y = float(view.X), float(view.Y)
            if not (0.0 <= x <= width and 0.0 <= y <= height):
                issues.append({"kind": "view_off_page", "view": view.Name,
                               "position": [x, y], "page": [width, height]})

    for index in range(len(footprints)):
        for other in range(index + 1, len(footprints)):
            (view_a, box_a), (view_b, box_b) = footprints[index], footprints[other]
            overlap = [max(box_a[0], box_b[0]), max(box_a[1], box_b[1]),
                       min(box_a[2], box_b[2]), min(box_a[3], box_b[3])]
            if (overlap[2] - overlap[0] > _EPS
                    and overlap[3] - overlap[1] > _EPS):
                issues.append({"kind": "overlapping_views",
                               "views": [view_a.Name, view_b.Name],
                               "overlap": [round(v, 3) for v in overlap]})

    doc_names = {obj.Name for obj in doc.Objects}
    for view in views:
        if getattr(view, "TypeId", "") != _DIMENSION_TYPE:
            continue
        if getattr(view, "Arbitrary", False):
            continue  # a hand-typed value is never re-measured
        missing = _missing_references(view, doc_names)
        if missing:
            issues.append({"kind": "stale_dimension", "dimension": view.Name,
                           "reason": "references missing objects: "
                                     + ", ".join(missing)})
            continue
        try:
            view.getRawValue()
        except Exception as exc:
            issues.append({"kind": "stale_dimension", "dimension": view.Name,
                           "reason": f"cannot be measured: "
                                     f"{type(exc).__name__}: {exc}"})

    for view in views:
        if getattr(view, "TypeId", "") != _SHEET_VIEW_TYPE:
            continue
        bom = _check_bom(doc, view)
        if bom is not None and not bom["matches"]:
            issues.append({"kind": "bom_mismatch", **bom})

    return {
        "name": page_obj.Name,
        "width_mm": width,
        "height_mm": height,
        "view_count": len(views),
        "issues": issues,
    }


def validate_drawing(doc: Any, page: str | None = None) -> dict[str, Any]:
    """Run the read-only drawing checks over one page or every page.

    ``page`` optionally names a ``TechDraw::DrawPage``; when omitted every
    page of the document is checked. Returns a per-page issue list plus a
    per-kind summary; nothing in the document is modified.
    """
    pages = [obj for obj in doc.Objects
             if getattr(obj, "TypeId", "") == _PAGE_TYPE]
    if page is not None:
        named = doc.getObject(page)
        if named is None or getattr(named, "TypeId", "") != _PAGE_TYPE:
            raise ValueError(f"Drawing page '{page}' not found.")
        pages = [named]

    recompute_errors: list[str] = []
    try:
        doc.recompute()
    except Exception as exc:
        recompute_errors.append(f"recompute: {type(exc).__name__}: {exc}")

    page_reports = [_check_page(doc, page_obj) for page_obj in pages]

    summary: dict[str, int] = {}
    for report in page_reports:
        for issue in report["issues"]:
            summary[issue["kind"]] = summary.get(issue["kind"], 0) + 1
    issue_count = sum(summary.values())
    return {
        "success": True,
        "document": doc.Name,
        "pages_checked": len(page_reports),
        "valid": issue_count == 0 and not recompute_errors,
        "issue_count": issue_count,
        "summary": summary,
        "pages": page_reports,
        "recompute_errors": recompute_errors,
    }