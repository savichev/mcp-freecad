"""Native drawing-validation checks against real FreeCAD (headless).

The validation helper only reads the page (plus a settling recompute), so this
script drives it through a clean baseline, a matching BOM, BOM drift after a
solid change, off-page and overlapping views, an orphaned view, and a
dimension that measures without false positives.
"""

import importlib.util
import os
import sys
from pathlib import Path

import FreeCAD as App

if str(Path(ADDON_PATH)) not in sys.path:
    sys.path.insert(0, str(ADDON_PATH))

from rpc_server import drawings as drawings_module  # noqa: E402

spec = importlib.util.spec_from_file_location(
    "native_drawing_validation",
    str(Path(ADDON_PATH) / "rpc_server/drawing_validation.py"))
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


def issues_of(result, kind):
    return [issue for page in result["pages"]
            for issue in page["issues"] if issue["kind"] == kind]


doc = App.newDocument("native_drawing_validation")
try:
    page = doc.addObject("TechDraw::DrawPage", "Page")
    template = doc.addObject("TechDraw::DrawSVGTemplate", "Template")
    template.Template = os.path.join(
        drawings_module.templates_dir(), "A3_Landscape_TD.svg")
    page.Template = template
    doc.recompute()

    box = doc.addObject("Part::Box", "Box")
    box.Length = 20
    box.Width = 10
    box.Height = 5
    doc.recompute()

    view = doc.addObject("TechDraw::DrawViewPart", "View")
    view.Source = [box]
    view.Direction = (0.0, 0.0, 1.0)
    page.addView(view)
    view.X = 100
    view.Y = 100
    doc.recompute()

    # --- clean baseline: the stock template has no empty fields ---
    result = module.validate_drawing(doc)
    assert result["valid"] is True, result
    assert result["pages"][0]["issues"] == [], result["pages"][0]["issues"]
    assert result["pages"][0]["width_mm"] == 420.0, result

    # --- a matching BOM adds no issue ---
    bom = drawings_module.add_bom(doc, "Page")
    assert bom["success"] is True, bom
    doc.recompute()
    result = module.validate_drawing(doc)
    assert issues_of(result, "bom_mismatch") == [], result["pages"][0]["issues"]

    # --- changing the solid makes the BOM drift ---
    box.Length = 40
    doc.recompute()
    result = module.validate_drawing(doc)
    mismatch = issues_of(result, "bom_mismatch")
    assert len(mismatch) == 1, result["pages"][0]["issues"]
    assert any("volume" in difference
               for difference in mismatch[0]["differences"]), mismatch

    # --- off-page and overlapping views ---
    view2 = doc.addObject("TechDraw::DrawViewPart", "View2")
    view2.Source = [box]
    view2.Direction = (0.0, 0.0, 1.0)
    page.addView(view2)
    view2.X = 415
    view2.Y = 290
    view3 = doc.addObject("TechDraw::DrawViewPart", "View3")
    view3.Source = [box]
    view3.Direction = (0.0, 0.0, 1.0)
    page.addView(view3)
    view3.X = 110
    view3.Y = 100
    doc.recompute()
    result = module.validate_drawing(doc)
    off_page = issues_of(result, "view_off_page")
    assert [issue["view"] for issue in off_page] == ["View2"], off_page
    overlap = issues_of(result, "overlapping_views")
    assert len(overlap) == 1 and overlap[0]["views"] == ["View", "View3"], overlap

    # --- deleting a source orphans the view ---
    box2 = doc.addObject("Part::Box", "Box2")
    box2.Length = 10
    box2.Width = 10
    box2.Height = 10
    doc.recompute()
    view4 = doc.addObject("TechDraw::DrawViewPart", "View4")
    view4.Source = [box2]
    view4.Direction = (0.0, 0.0, 1.0)
    page.addView(view4)
    view4.X = 200
    view4.Y = 200
    doc.recompute()
    doc.removeObject("Box2")
    doc.recompute()
    result = module.validate_drawing(doc)
    orphans = issues_of(result, "orphan_view")
    assert [issue["view"] for issue in orphans] == ["View4"], orphans

    # --- a dimension that measures adds no issue. TechDraw keeps the
    # projected geometry even after the source object is deleted and deletes
    # a dimension together with its view, so the stale-dimension path stays a
    # defensive net that the unit tests cover. ---
    dim = doc.addObject("TechDraw::DrawViewDimension", "Dim")
    dim.Type = "Distance"
    dim.References2D = [(view, "Edge0"), (view, "Edge1")]
    page.addView(dim)
    doc.recompute()
    result = module.validate_drawing(doc)
    assert issues_of(result, "stale_dimension") == [], result["pages"][0]["issues"]

    # --- page selection and unknown pages ---
    result = module.validate_drawing(doc, page="Page")
    assert result["pages_checked"] == 1, result
    try:
        module.validate_drawing(doc, page="Ghost")
    except ValueError as exc:
        assert "Ghost" in str(exc), exc
    else:
        raise AssertionError("unknown page should be rejected")
finally:
    for doc_name in list(App.listDocuments()):
        if doc_name.startswith("native_drawing_validation"):
            App.closeDocument(doc_name)

print("NATIVE_DRAWING_VALIDATION_OK")