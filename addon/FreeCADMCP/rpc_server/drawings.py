"""TechDraw page creation and export for the RPC server.

A page is a ``TechDraw::DrawPage`` with a ``TechDraw::DrawSVGTemplate`` and
one or more ``TechDraw::DrawViewPart`` views projected from existing
document objects. DXF export goes through ``TechDraw.writeDXFPage``, which
also works in headless ``freecadcmd``; SVG and PDF export go through
``TechDrawGui``, which only loads inside the FreeCAD GUI.
"""

from __future__ import annotations

import glob
import os
import tempfile
from typing import Any

import FreeCAD

#: View-spec keys accepted by ``create_drawing_page``; anything else is a
#: caller mistake worth reporting instead of passing through to TechDraw.
_VIEW_KEYS = {
    "object_name", "direction", "x_direction", "x", "y",
    "scale", "rotation", "caption",
}


def templates_dir() -> str:
    return os.path.join(FreeCAD.getResourceDir(), "Mod", "TechDraw", "Templates")


def list_templates() -> list[str]:
    return sorted(os.path.basename(p) for p in glob.glob(os.path.join(templates_dir(), "*.svg")))


def pick_template_path(template: str | None) -> tuple[str, str]:
    """Resolve a template request to ``(name, absolute path)``.

    ``None`` picks the first template in alphabetical order so the choice is
    deterministic across machines; the caller sees the resolved name in the
    reply and can ask for a specific one afterwards.
    """
    templates = list_templates()
    if not templates:
        raise ValueError(
            "No TechDraw SVG templates are installed; install the TechDraw "
            "templates or copy .svg files into TechDraw's Templates directory."
        )
    if template is None:
        name = templates[0]
        return name, os.path.join(templates_dir(), name)
    if os.path.isabs(template) and os.path.isfile(template):
        return os.path.basename(template), template
    name = os.path.basename(template)
    if name in templates:
        return name, os.path.join(templates_dir(), name)
    raise ValueError(
        f"Template '{template}' is not one of the {len(templates)} installed "
        f"TechDraw templates (first few: {', '.join(templates[:3])}). "
        "Pass a template file name or an absolute path to an .svg file."
    )


def parse_vector(value: Any, field: str) -> "FreeCAD.Vector":
    """Accept a {"x","y","z"} dict or a 2-3 element sequence as a vector."""
    if isinstance(value, dict):
        if set(value) - {"x", "y", "z"}:
            raise ValueError(f"'{field}' may only contain x, y and z keys")
        return FreeCAD.Vector(
            float(value.get("x", 0)), float(value.get("y", 0)), float(value.get("z", 0))
        )
    if isinstance(value, (list, tuple)) and 2 <= len(value) <= 3:
        return FreeCAD.Vector(*(list(value) + [0])[:3])
    raise ValueError(
        f"'{field}' must be an {{x, y, z}} dict or a list of 2-3 numbers, got {value!r}"
    )


def normalize_view_spec(spec: Any, doc: "FreeCAD.Document", index: int) -> dict[str, Any]:
    """Validate one requested view and resolve its source object."""
    if not isinstance(spec, dict):
        raise ValueError(f"views[{index}] must be an object with keys like object_name/direction")
    unknown = set(spec) - _VIEW_KEYS
    if unknown:
        raise ValueError(f"views[{index}] has unsupported keys: {', '.join(sorted(unknown))}")
    source_name = spec.get("object_name")
    if not isinstance(source_name, str) or not source_name:
        raise ValueError(f"views[{index}] requires a non-empty 'object_name'")
    source = doc.getObject(source_name)
    if source is None:
        raise ValueError(f"views[{index}] references object '{source_name}' which is not in the document")
    if getattr(source, "Shape", None) is None:
        raise ValueError(
            f"views[{index}] source '{source_name}' ({source.TypeId}) has no Shape; "
            "TechDraw projects shapes only"
        )
    normalized: dict[str, Any] = {"source": source}
    for field in ("direction", "x_direction"):
        if field in spec and spec[field] is not None:
            normalized[field] = parse_vector(spec[field], f"views[{index}].{field}")
    for field in ("x", "y", "rotation"):
        if field in spec and spec[field] is not None:
            normalized[field] = float(spec[field])
    if "scale" in spec and spec["scale"] is not None:
        scale = float(spec["scale"])
        if not scale > 0:
            raise ValueError(f"views[{index}].scale must be positive, got {scale}")
        normalized["scale"] = scale
    if "caption" in spec and spec["caption"] is not None:
        normalized["caption"] = str(spec["caption"])
    return normalized


def create_page(
    doc: "FreeCAD.Document",
    page_name: str,
    template: str | None,
    views: list[Any] | None,
) -> dict[str, Any]:
    """Create a drawing page with projected views in one transaction.

    Returns the actual names FreeCAD assigned (it sanitises and
    de-duplicates requested names), plus the resolved template. On failure
    the transaction is aborted and objects created by this call are removed,
    mirroring ``object_factory.create_object_gui``.
    """
    import TechDraw

    template_name, template_path = pick_template_path(template)
    specs = [normalize_view_spec(view, doc, i) for i, view in enumerate(views or [])]
    if not specs:
        raise ValueError("views must contain at least one entry")

    existing = {o.Name for o in doc.Objects}
    undo_mode = doc.UndoMode
    created: list[str] = []
    try:
        if not undo_mode:
            doc.UndoMode = 1
        doc.openTransaction(f"Create drawing page {page_name}")
        try:
            page = doc.addObject("TechDraw::DrawPage", page_name)
            created.append(page.Name)
            tmpl = doc.addObject("TechDraw::DrawSVGTemplate", f"{page.Name}_Template")
            created.append(tmpl.Name)
            tmpl.Template = template_path
            page.Template = tmpl
            view_names: list[str] = []
            for spec in specs:
                view = doc.addObject("TechDraw::DrawViewPart", f"{page.Name}_View")
                created.append(view.Name)
                page.addView(view)
                view.Source = [spec["source"]]
                if "direction" in spec:
                    view.Direction = spec["direction"]
                if "x_direction" in spec:
                    view.XDirection = spec["x_direction"]
                if "scale" in spec:
                    view.Scale = spec["scale"]
                    view.ScaleType = "Custom"
                if "rotation" in spec:
                    view.Rotation = spec["rotation"]
                if "caption" in spec:
                    view.Caption = spec["caption"]
                view_names.append(view.Name)
            doc.recompute()
            doc.commitTransaction()
        except BaseException:
            doc.abortTransaction()
            raise
        finally:
            if not undo_mode:
                try:
                    doc.UndoMode = undo_mode
                except Exception:
                    pass
    except BaseException as exc:
        # A failed page build must not leave partial TechDraw objects behind.
        for name in reversed(created):
            obj = doc.getObject(name)
            if obj is not None and obj.Name not in existing:
                try:
                    doc.removeObject(name)
                except Exception:
                    pass
        doc.recompute()
        raise ValueError(f"Failed to create drawing page: {exc}") from exc

    FreeCAD.Console.PrintMessage(
        f"Drawing page '{page.Name}' created in '{doc.Name}' via RPC.\n"
    )
    return {
        "success": True,
        "page_name": page.Name,
        "template": template_name,
        "views": view_names,
        "mutation_outcome": "completed",
    }


def resolve_export_path(raw: str | None, doc: "FreeCAD.Document | None", suffix: str) -> str:
    """Resolve the export destination.

    Relative paths anchor at the document's saved directory, so a client
    working with one project directory can pass bare file names. An unsaved
    document has no anchor and must be given an absolute path. ``None``
    writes into a temporary file whose path is reported back.
    """
    if raw is None:
        fd, path = tempfile.mkstemp(prefix="freecad-mcp-drawing-", suffix=suffix)
        os.close(fd)
        return path
    if os.path.isabs(raw):
        return raw
    file_name = getattr(doc, "FileName", "") if doc is not None else ""
    if not file_name:
        raise ValueError(
            f"Relative path '{raw}' needs an anchor: the document is not saved "
            "yet, so pass an absolute path (or save the document first)."
        )
    return os.path.normpath(os.path.join(os.path.dirname(file_name), raw))


_EXPORT_FORMATS = {"dxf": ".dxf", "svg": ".svg", "pdf": ".pdf"}


def export_page(page: Any, fmt: str, path: str | None, doc: Any = None) -> dict[str, Any]:
    """Export a drawing page to DXF, SVG or PDF and report the written file.

    DXF uses ``TechDraw.writeDXFPage``; SVG and PDF need ``TechDrawGui`` and
    therefore the GUI process. Paths are on the machine running FreeCAD.
    """
    fmt = fmt.lower()
    if fmt not in _EXPORT_FORMATS:
        raise ValueError(f"Unsupported format '{fmt}'; use one of: {', '.join(sorted(_EXPORT_FORMATS))}")
    target = resolve_export_path(path, doc, _EXPORT_FORMATS[fmt])
    if fmt == "dxf":
        import TechDraw
        TechDraw.writeDXFPage(page, target)
    else:
        try:
            import TechDrawGui
        except ImportError as exc:
            raise ValueError(
                f"{fmt.upper()} export needs the FreeCAD GUI (TechDrawGui is not "
                f"available in a console process); DXF export works headless. ({exc})"
            ) from exc
        exporter = getattr(TechDrawGui, "exportPageAsSvg" if fmt == "svg" else "exportPageAsPdf")
        exporter(page, target)
    size = os.path.getsize(target)
    if size == 0:
        raise ValueError(f"{fmt.upper()} export produced an empty file at {target}")
    FreeCAD.Console.PrintMessage(f"Drawing page '{page.Name}' exported to {target} via RPC.\n")
    return {
        "success": True,
        "format": fmt,
        "path": target,
        "size": size,
        "page_name": page.Name,
        "mutation_outcome": "completed",
    }


#: Dimension types a ``DrawViewDimension`` accepts (its ``Type`` enum).
_DIMENSION_TYPES = {
    "Distance", "DistanceX", "DistanceY", "DistanceZ",
    "Radius", "Diameter", "Angle",
}

#: How many view references each dimension type measures.
_DIMENSION_REFERENCE_COUNT = {
    "Distance": 2, "DistanceX": 2, "DistanceY": 2, "DistanceZ": 2,
    "Radius": 1, "Diameter": 1, "Angle": 2,
}


def _resolve_page_and_view(doc: "FreeCAD.Document", page_name: str, view_name: str):
    page = doc.getObject(page_name)
    if page is None:
        raise ValueError(f"Page '{page_name}' not found in document '{doc.Name}'.")
    if getattr(page, "TypeId", "") != "TechDraw::DrawPage":
        raise ValueError(f"Object '{page_name}' is a {page.TypeId}, not a TechDraw::DrawPage")
    view = doc.getObject(view_name)
    if view is None:
        raise ValueError(f"View '{view_name}' not found in document '{doc.Name}'.")
    if getattr(view, "TypeId", "") != "TechDraw::DrawViewPart":
        raise ValueError(f"Object '{view_name}' is a {view.TypeId}, not a TechDraw::DrawViewPart")
    return page, view


def add_dimension(
    doc: "FreeCAD.Document",
    page_name: str,
    view_name: str,
    dim_type: str,
    references: list[Any],
    format_spec: str | None = None,
    arbitrary: bool | None = None,
    x: float | None = None,
    y: float | None = None,
) -> dict[str, Any]:
    """Add a dimension to a drawing view and report the created object.

    ``references`` are sub-element names on the view (``"Vertex0"``,
    ``"Edge2"``); the count must match what ``dim_type`` measures. The computed
    value is rendered on the page and in DXF/SVG/PDF export but is not read
    back here (headless exposes no reliable getter).
    """
    from rpc_server.transaction import run_transaction

    page, view = _resolve_page_and_view(doc, page_name, view_name)
    if dim_type not in _DIMENSION_TYPES:
        raise ValueError(
            f"Unsupported dim_type '{dim_type}'; use one of: "
            f"{', '.join(sorted(_DIMENSION_TYPES))}."
        )
    if not isinstance(references, list) or not references:
        raise ValueError("references must be a non-empty list of view sub-element names")
    for ref in references:
        if not isinstance(ref, str) or not ref:
            raise ValueError(f"references entries must be non-empty strings, got {ref!r}")
    expected = _DIMENSION_REFERENCE_COUNT[dim_type]
    if len(references) != expected:
        raise ValueError(
            f"dim_type '{dim_type}' measures {expected} reference(s) but got {len(references)}"
        )
    refs = list(references)

    def build() -> dict[str, Any]:
        dim = doc.addObject("TechDraw::DrawViewDimension", f"{view.Name}_Dim")
        dim.Type = dim_type
        dim.References2D = [(view, ref) for ref in refs]
        if format_spec is not None:
            dim.FormatSpec = str(format_spec)
        if arbitrary is not None:
            dim.Arbitrary = bool(arbitrary)
        if x is not None:
            dim.X = float(x)
        if y is not None:
            dim.Y = float(y)
        page.addView(dim)
        return {
            "success": True,
            "dimension_name": dim.Name,
            "type": dim_type,
            "references": refs,
            "page_name": page.Name,
            "view_name": view.Name,
            "mutation_outcome": "completed",
        }

    result = run_transaction(doc, f"Add drawing dimension {dim_type}", build)
    FreeCAD.Console.PrintMessage(
        f"Drawing dimension '{result['dimension_name']}' added to '{view.Name}' via RPC.\n"
    )
    return result


def _annotation_lines(text: Any) -> list[str]:
    """Normalise annotation text to a list of single lines.

    DXF export keeps only the first line of a multi-line annotation, so the
    caller's text is split into one line per annotation instead.
    """
    if isinstance(text, str):
        raw = text.split("\n")
    elif isinstance(text, list):
        raw = []
        for item in text:
            if not isinstance(item, str):
                raise ValueError(f"annotation text lines must be strings, got {item!r}")
            raw.extend(item.split("\n"))
    else:
        raise ValueError(f"annotation text must be a string or a list of strings, got {text!r}")
    lines = [line for line in (part.strip() for part in raw) if line]
    if not lines:
        raise ValueError("annotation text must contain at least one non-empty line")
    return lines


def add_annotation(
    doc: "FreeCAD.Document",
    page_name: str,
    text: Any,
    x: float | None = None,
    y: float | None = None,
    text_size: float | None = None,
) -> dict[str, Any]:
    """Add note/label annotations to a drawing page and report their names.

    Multi-line text becomes one ``DrawViewAnnotation`` per line (DXF drops all
    but the first line of a multi-line annotation). When ``y`` is given for a
    multi-line note, lines stack downwards by 1.5x the text size.
    """
    from rpc_server.transaction import run_transaction

    page = doc.getObject(page_name)
    if page is None:
        raise ValueError(f"Page '{page_name}' not found in document '{doc.Name}'.")
    if getattr(page, "TypeId", "") != "TechDraw::DrawPage":
        raise ValueError(f"Object '{page_name}' is a {page.TypeId}, not a TechDraw::DrawPage")
    lines = _annotation_lines(text)
    size = float(text_size) if text_size is not None else 5.0
    if size <= 0:
        raise ValueError(f"text_size must be positive, got {text_size!r}")
    spacing = size * 1.5

    def build() -> dict[str, Any]:
        names: list[str] = []
        for index, line in enumerate(lines):
            ann = doc.addObject("TechDraw::DrawViewAnnotation", f"{page.Name}_Note")
            ann.Text = [line]
            ann.TextSize = size
            if x is not None:
                ann.X = float(x)
            if y is not None:
                ann.Y = float(y) - index * spacing
            page.addView(ann)
            names.append(ann.Name)
        return {
            "success": True,
            "annotation_names": names,
            "lines": lines,
            "page_name": page.Name,
            "mutation_outcome": "completed",
        }

    result = run_transaction(doc, f"Add drawing annotation ({len(lines)} line(s))", build)
    FreeCAD.Console.PrintMessage(
        f"Added {len(result['annotation_names'])} drawing annotation(s) to "
        f"'{page.Name}' via RPC.\n"
    )
    return result


#: Accepted values of ``TechDraw::DrawViewSection.SectionDirection`` (an enum).
_SECTION_DIRECTIONS = ("Right", "Left", "Up", "Down", "Aligned")


def _resolve_page(doc: "FreeCAD.Document", page_name: str) -> Any:
    page = doc.getObject(page_name)
    if page is None:
        raise ValueError(f"Page '{page_name}' not found in document '{doc.Name}'.")
    if getattr(page, "TypeId", "") != "TechDraw::DrawPage":
        raise ValueError(f"Object '{page_name}' is a {page.TypeId}, not a TechDraw::DrawPage")
    return page


def add_section_view(
    doc: "FreeCAD.Document",
    page_name: str,
    base_view_name: str,
    direction: Any,
    origin: Any,
    symbol: str | None = None,
    section_direction: str | None = None,
    x: float | None = None,
    y: float | None = None,
    scale: float | None = None,
) -> dict[str, Any]:
    """Add a ``TechDraw::DrawViewSection`` cut from an existing ``DrawViewPart``.

    ``direction`` is the cutting-plane normal and ``origin`` a point on the
    plane; both are 3D vectors. For a clean section the normal must not be
    parallel to the base view's ``XDirection`` (TechDraw then fails to build
    the section coordinate system); a normal perpendicular to both the view
    direction and ``XDirection`` is the safe choice. ``section_direction``
    optionally picks the section-arrow enum.
    """
    from rpc_server.transaction import run_transaction

    page = _resolve_page(doc, page_name)
    view = doc.getObject(base_view_name)
    if view is None:
        raise ValueError(f"View '{base_view_name}' not found in document '{doc.Name}'.")
    if getattr(view, "TypeId", "") != "TechDraw::DrawViewPart":
        raise ValueError(
            f"Object '{base_view_name}' is a {view.TypeId}, not a TechDraw::DrawViewPart"
        )
    normal = parse_vector(direction, "direction")
    point = parse_vector(origin, "origin")
    if section_direction is not None and (
        not isinstance(section_direction, str) or section_direction not in _SECTION_DIRECTIONS
    ):
        raise ValueError(
            f"section_direction must be one of: {', '.join(_SECTION_DIRECTIONS)}; "
            f"got {section_direction!r}"
        )

    def build() -> dict[str, Any]:
        sec = doc.addObject("TechDraw::DrawViewSection", f"{view.Name}_Section")
        sec.BaseView = view
        source = list(getattr(view, "Source", None) or [])
        if source:
            sec.Source = source
        sec.SectionNormal = normal
        sec.SectionOrigin = point
        if section_direction is not None:
            sec.SectionDirection = section_direction
        if symbol is not None:
            sec.SectionSymbol = str(symbol)
        if x is not None:
            sec.X = float(x)
        if y is not None:
            sec.Y = float(y)
        if scale is not None:
            custom_scale = float(scale)
            if not custom_scale > 0:
                raise ValueError(f"scale must be positive, got {scale!r}")
            sec.Scale = custom_scale
            sec.ScaleType = "Custom"
        page.addView(sec)
        return {
            "success": True,
            "section_name": sec.Name,
            "base_view": view.Name,
            "page_name": page.Name,
            "mutation_outcome": "completed",
        }

    result = run_transaction(doc, f"Add drawing section {base_view_name}", build)
    FreeCAD.Console.PrintMessage(
        f"Drawing section '{result['section_name']}' added to '{page.Name}' via RPC.\n"
    )
    return result


def _collect_bom_rows(doc: "FreeCAD.Document", items: Any) -> list[dict[str, Any]]:
    """Normalise explicit BOM rows, or collect them from the document's solids.

    Auto-collection groups solid-bearing objects by label and sums their
    volumes, so a document of a few distinct parts yields one BOM line each.
    """
    if items is not None:
        if not isinstance(items, list) or not items:
            raise ValueError("items must be a non-empty list of row objects")
        rows: list[dict[str, Any]] = []
        for index, item in enumerate(items):
            if not isinstance(item, dict):
                raise ValueError(f"items[{index}] must be an object, got {item!r}")
            rows.append({
                "position": item.get("position", index + 1),
                "name": str(item.get("name", "")),
                "quantity": item.get("quantity", 1),
                "volume": item.get("volume"),
            })
        return rows
    groups: dict[str, dict[str, Any]] = {}
    order: list[str] = []
    for obj in doc.Objects:
        shape = getattr(obj, "Shape", None)
        if shape is None or shape.isNull() or not getattr(shape, "Solids", None):
            continue
        label = obj.Label or obj.Name
        if label not in groups:
            groups[label] = {"quantity": 0, "volume": 0.0}
            order.append(label)
        groups[label]["quantity"] += 1
        try:
            groups[label]["volume"] += shape.Volume
        except Exception:
            pass
    rows = [{
        "position": index,
        "name": label,
        "quantity": groups[label]["quantity"],
        "volume": round(groups[label]["volume"], 3),
    } for index, label in enumerate(order, start=1)]
    if not rows:
        raise ValueError("No solid objects found in the document to build a BOM from")
    return rows


def add_bom(
    doc: "FreeCAD.Document",
    page_name: str,
    items: Any = None,
    x: float | None = None,
    y: float | None = None,
    sheet_name: str | None = None,
) -> dict[str, Any]:
    """Add a bill-of-materials table to a drawing page.

    A ``Spreadsheet::Sheet`` is filled with the rows and shown through a
    ``TechDraw::DrawViewSpreadsheet`` placed on the page. ``items`` is a list
    of row objects (``position``/``name``/``quantity``/``volume``); when it is
    omitted the rows are collected from the document's solid objects. The
    spreadsheet lives on the FreeCAD host, like every other drawing object.
    """
    from rpc_server.transaction import run_transaction

    page = _resolve_page(doc, page_name)
    rows = _collect_bom_rows(doc, items)
    headers = ["Pos", "Name", "Qty", "Volume (mm3)"]
    columns = "ABCD"

    def build() -> dict[str, Any]:
        sheet = doc.addObject("Spreadsheet::Sheet", sheet_name or f"{page.Name}_BOM")
        for column, header in zip(columns, headers):
            sheet.set(f"{column}1", header)
        for row_index, row in enumerate(rows, start=2):
            sheet.set(f"A{row_index}", str(row["position"]))
            sheet.set(f"B{row_index}", str(row["name"]))
            sheet.set(f"C{row_index}", str(row["quantity"]))
            volume = row.get("volume")
            sheet.set(f"D{row_index}", "" if volume is None else str(volume))
        sheet.recompute()
        view = doc.addObject("TechDraw::DrawViewSpreadsheet", f"{page.Name}_BOMView")
        view.Source = sheet
        view.CellStart = "A1"
        view.CellEnd = f"D{len(rows) + 1}"
        if x is not None:
            view.X = float(x)
        if y is not None:
            view.Y = float(y)
        page.addView(view)
        return {
            "success": True,
            "bom_view_name": view.Name,
            "sheet_name": sheet.Name,
            "rows": len(rows),
            "page_name": page.Name,
            "mutation_outcome": "completed",
        }

    result = run_transaction(doc, "Add drawing BOM", build)
    FreeCAD.Console.PrintMessage(
        f"Drawing BOM '{result['bom_view_name']}' ({result['rows']} row(s)) added "
        f"to '{page.Name}' via RPC.\n"
    )
    return result


#: Standard view presets: name -> projection direction (viewed from that side).
_VIEW_PRESETS = {
    "front": (0.0, -1.0, 0.0),
    "back": (0.0, 1.0, 0.0),
    "top": (0.0, 0.0, 1.0),
    "bottom": (0.0, 0.0, -1.0),
    "right": (1.0, 0.0, 0.0),
    "left": (-1.0, 0.0, 0.0),
    "isometric": (0.57735, -0.57735, 0.57735),
}

#: Proportional view placement per preset (fractions of page width/height),
#: so the layout works on any template paper size.
_VIEW_PLACE = {
    "front": (0.32, 0.42),
    "back": (0.78, 0.42),
    "top": (0.32, 0.75),
    "bottom": (0.32, 0.15),
    "right": (0.55, 0.42),
    "left": (0.10, 0.42),
    "isometric": (0.80, 0.75),
}

_DEFAULT_PACKAGE_VIEWS = ["front", "top", "right", "isometric"]


def create_drawing_package(
    doc: "FreeCAD.Document",
    source_object: str,
    page_name: str = "Package",
    views: list[str] | None = None,
    template: str | None = None,
    title_block: dict[str, str] | None = None,
    bom: bool = True,
    export_formats: list[str] | None = None,
    export_dir: str | None = None,
) -> dict[str, Any]:
    """Create a documented drawing package for one part in a single call.

    Builds a TechDraw page with the standard projected views of
    ``source_object`` (front/top/right/isometric by default), places them
    proportionally to the template size, fills the template's editable title
    block, adds a bill of materials collected from the document's solids and
    exports the page to the requested formats (PDF by default). PDF/SVG
    export needs the FreeCAD GUI; DXF works headless. On any failure after
    the page is created, every object of the package is removed again.
    """
    requested = views if views is not None else _DEFAULT_PACKAGE_VIEWS
    if not isinstance(requested, list) or not requested:
        raise ValueError("views must be a non-empty list of preset names")
    unknown_views = [v for v in requested if v not in _VIEW_PRESETS]
    if unknown_views:
        raise ValueError(
            f"Unknown view presets: {', '.join(map(str, unknown_views))}; "
            f"use one of: {', '.join(_VIEW_PRESETS)}"
        )
    formats = export_formats if export_formats is not None else ["pdf"]
    if not isinstance(formats, list) or not formats:
        raise ValueError("export_formats must be a non-empty list of formats")
    normalized_formats = []
    for fmt in formats:
        if not isinstance(fmt, str) or fmt.lower() not in _EXPORT_FORMATS:
            raise ValueError(
                f"Unsupported format '{fmt}'; "
                f"use one of: {', '.join(sorted(_EXPORT_FORMATS))}"
            )
        normalized_formats.append(fmt.lower())
        if fmt.lower() != "dxf":
            try:
                import TechDrawGui  # noqa: F401
            except ImportError as exc:
                raise ValueError(
                    f"{fmt.upper()} export needs the FreeCAD GUI (TechDrawGui is "
                    f"not available in a console process); DXF export works "
                    f"headless. ({exc})"
                ) from exc
    if title_block is not None and not isinstance(title_block, dict):
        raise ValueError("title_block must be an object of key/value strings")
    if export_dir is not None and (not isinstance(export_dir, str) or not export_dir):
        raise ValueError("export_dir must be a non-empty string or null")

    target = doc.getObject(source_object) if isinstance(source_object, str) and source_object else None
    if target is None:
        raise ValueError(f"Object '{source_object}' not found in document '{doc.Name}'.")
    if getattr(target, "Shape", None) is None:
        raise ValueError(
            f"Object '{source_object}' ({target.TypeId}) has no Shape; "
            "TechDraw projects shapes only"
        )

    page_result = create_page(doc, page_name, template, [
        {"object_name": source_object, "direction": _VIEW_PRESETS[name],
         "caption": str(name).upper()}
        for name in requested
    ])
    page = doc.getObject(page_result["page_name"])
    template_obj = page.Template
    width_mm = float(template_obj.Width)
    height_mm = float(template_obj.Height)

    cleanup_names = [page_result["page_name"], *page_result["views"]]
    # Bound before the try so the cleanup handler never hits an UnboundLocalError
    # if the failure happens before the BOM step.
    bom_result = None
    try:
        for name, view_name in zip(requested, page_result["views"]):
            view = doc.getObject(view_name)
            if view is None:
                continue
            fraction_x, fraction_y = _VIEW_PLACE[name]
            view.X = fraction_x * width_mm
            view.Y = fraction_y * height_mm

        applied_title: dict[str, str] = {}
        ignored_title_keys: list[str] = []
        if title_block:
            current = dict(template_obj.EditableTexts)
            # The default template's editable-text keys differ between
            # FreeCAD versions (1.1.4 on Windows has no "title"/"part_material"
            # on its default page), so unknown keys are ignored and reported
            # instead of failing the whole package.
            for key, value in title_block.items():
                if str(key) in current:
                    current[str(key)] = str(value)
                    applied_title[str(key)] = str(value)
                else:
                    ignored_title_keys.append(str(key))
            template_obj.EditableTexts = current

        doc.recompute()

        if bom:
            bom_result = add_bom(doc, page_result["page_name"])
            bom_view = doc.getObject(bom_result["bom_view_name"])
            if bom_view is not None:
                bom_view.X = 0.65 * width_mm
                bom_view.Y = 0.15 * height_mm
            doc.recompute()

        exports = []
        for fmt in normalized_formats:
            path = None
            if export_dir is not None:
                path = os.path.join(export_dir, f"{page.Name}.{_EXPORT_FORMATS[fmt]}")
            exports.append(export_page(page, fmt, path, doc))
    except BaseException:
        for name in cleanup_names:
            obj = doc.getObject(name)
            if obj is not None:
                try:
                    doc.removeObject(name)
                except Exception:
                    pass
        if bom_result is not None:
            for name in (bom_result.get("sheet_name"), bom_result.get("bom_view_name")):
                obj = doc.getObject(name) if name else None
                if obj is not None:
                    try:
                        doc.removeObject(name)
                    except Exception:
                        pass
        doc.recompute()
        raise

    FreeCAD.Console.PrintMessage(
        f"Drawing package '{page_result['page_name']}' created for "
        f"'{source_object}' via RPC.\n"
    )
    return {
        "success": True,
        "mutation_outcome": "completed",
        "page_name": page_result["page_name"],
        "template": page_result["template"],
        "source_object": target.Name,
        "views": [
            {"name": name, "object": target.Name, "direction": list(_VIEW_PRESETS[name])}
            for name in requested
        ],
        "view_names": page_result["views"],
        "title_block": applied_title,
        "ignored_title_keys": ignored_title_keys,
        "bom": bom_result,
        "exports": exports,
    }


def export_bom(doc: "FreeCAD.Document", path: str | None) -> dict[str, Any]:
    """Collect the document's solids into a bill of materials and write a CSV.

    Reuses the same automatic collection as the drawing BOM (solid-bearing
    objects grouped by label, volumes summed). ``path`` follows the usual
    rules: absolute, document-relative, or omitted for a temporary file whose
    path is reported back. The document is not modified.
    """
    rows = _collect_bom_rows(doc, None)

    def csv_field(value: Any) -> str:
        text = "" if value is None else str(value)
        return '"' + text.replace('"', '""') + '"'

    target = resolve_export_path(path, doc, ".csv")
    lines = ["Pos,Name,Qty,Volume_mm3"]
    for row in rows:
        lines.append(",".join([
            str(row["position"]),
            csv_field(row["name"]),
            str(row["quantity"]),
            csv_field(row.get("volume")),
        ]))
    with open(target, "w", encoding="utf-8", newline="") as handle:
        handle.write("\n".join(lines) + "\n")
    size = os.path.getsize(target)
    FreeCAD.Console.PrintMessage(
        f"BOM '{target}' ({len(rows)} row(s)) written via RPC.\n"
    )
    return {
        "success": True,
        "rows": len(rows),
        "csv": {"path": target, "size": size},
        "mutation_outcome": "completed",
    }