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