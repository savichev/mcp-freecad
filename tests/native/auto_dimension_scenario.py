"""Native auto-dimensioning check against real FreeCAD (headless)."""

import glob
import os
import sys

import FreeCAD as App
import Part

sys.path.insert(0, ADDON_PATH)
from rpc_server.drawing_dimensions import auto_dimension

template_dir = os.path.join(App.getResourceDir(), "Mod", "TechDraw", "Templates")
if not glob.glob(os.path.join(template_dir, "*.svg")):
    print("NATIVE_DXF_TEMPLATES_MISSING", flush=True)
    raise SystemExit(0)

doc = App.newDocument("native_auto_dimension")
try:
    plate = doc.addObject("Part::Feature", "Plate")
    plate.Shape = Part.makeBox(60, 40, 10).cut(
        Part.makeCylinder(5, 10, App.Vector(15, 20, 0))).cut(
        Part.makeCylinder(3, 10, App.Vector(45, 20, 0)))
    doc.recompute()

    page = doc.addObject("TechDraw::DrawPage", "Page")
    templates = sorted(glob.glob(os.path.join(template_dir, "*.svg")))
    tmpl = doc.addObject("TechDraw::DrawSVGTemplate", "Template")
    tmpl.Template = templates[0]
    page.Template = tmpl
    view = doc.addObject("TechDraw::DrawViewPart", "View")
    page.addView(view)
    view.Source = [plate]
    view.Direction = (0, 0, 1)
    doc.recompute()

    # Full automatic dimensioning of the holed plate.
    result = auto_dimension(doc, "Page", "View")
    assert result["success"], result
    assert result["mutation_outcome"] == "completed", result
    assert result["page_name"] == "Page" and result["view_name"] == "View"
    assert result["scale"] == 1.0, result
    assert result["skipped"] == [], result

    dimensions = result["dimensions"]
    assert len(dimensions) == 5, dimensions  # 2 diameters + 2 overall + 1 centre
    diameters = sorted(d["value"] for d in dimensions if d["type"] == "Diameter")
    assert diameters == [6.0, 10.0], diameters

    by_type = {d["type"]: d for d in dimensions}
    assert abs(by_type["DistanceX"]["value"] - 60.0) < 1e-6, by_type
    assert abs(by_type["DistanceY"]["value"] - 40.0) < 1e-6, by_type
    assert abs(by_type["Distance"]["value"] - 30.0) < 1e-6, by_type

    # Every dimension is a page child and every label has a placement.
    page_children = {child.Name for child in page.Views}
    assert {d["name"] for d in dimensions} <= page_children, dimensions
    for dim in dimensions:
        assert dim["x"] is not None and dim["y"] is not None, dim

    # A repeated call is idempotent: nothing new, everything skipped.
    rerun = auto_dimension(doc, "Page", "View")
    assert rerun["success"], rerun
    assert rerun["dimensions"] == [], rerun
    assert len(rerun["skipped"]) == 5, rerun
    assert all(entry["reason"] == "an identical dimension already exists"
               for entry in rerun["skipped"]), rerun

    # Half-scale view: geometry halves, but the reported (true) values do not.
    scaled_view = doc.addObject("TechDraw::DrawViewPart", "ScaledView")
    page.addView(scaled_view)
    scaled_view.Source = [plate]
    scaled_view.Direction = (0, 0, 1)
    scaled_view.ScaleType = "Custom"
    scaled_view.Scale = 0.5
    doc.recompute()
    scaled = auto_dimension(doc, "Page", "ScaledView")
    assert scaled["success"], scaled
    assert scaled["scale"] == 0.5, scaled
    scaled_diameters = sorted(d["value"] for d in scaled["dimensions"]
                              if d["type"] == "Diameter")
    assert scaled_diameters == [6.0, 10.0], scaled_diameters
    scaled_by_type = {d["type"]: d for d in scaled["dimensions"]}
    assert abs(scaled_by_type["DistanceX"]["value"] - 60.0) < 1e-6, scaled
    assert abs(scaled_by_type["Distance"]["value"] - 30.0) < 1e-6, scaled

    # A lone circle: the overall group must skip (extremes are not vertices)
    # while the diameter is still planned.
    cylinder = doc.addObject("Part::Feature", "Cylinder")
    cylinder.Shape = Part.makeCylinder(20, 30)
    doc.recompute()
    round_view = doc.addObject("TechDraw::DrawViewPart", "RoundView")
    page.addView(round_view)
    round_view.Source = [cylinder]
    round_view.Direction = (0, 0, 1)
    doc.recompute()
    round_result = auto_dimension(doc, "Page", "RoundView", centers=False)
    assert round_result["success"], round_result
    overall_skips = [entry for entry in round_result["skipped"]
                     if entry["group"] == "overall"]
    assert len(overall_skips) == 1, round_result
    assert "not vertices" in overall_skips[0]["reason"], round_result
    round_diameters = [d for d in round_result["dimensions"]
                       if d["type"] == "Diameter"]
    assert len(round_diameters) == 1, round_result
    assert abs(round_diameters[0]["value"] - 40.0) < 1e-6, round_result

    # Group toggles: only the centre distance on a fresh view.
    centres_view = doc.addObject("TechDraw::DrawViewPart", "CentresView")
    page.addView(centres_view)
    centres_view.Source = [plate]
    centres_view.Direction = (0, 0, 1)
    doc.recompute()
    centres = auto_dimension(doc, "Page", "CentresView",
                             overall=False, diameters=False)
    assert centres["success"], centres
    assert [d["type"] for d in centres["dimensions"]] == ["Distance"], centres
    assert abs(centres["dimensions"][0]["value"] - 30.0) < 1e-6, centres
    assert centres["skipped"] == [], centres

    # Input validation fails fast.
    try:
        auto_dimension(doc, "Page", "View", overall="yes")
        raise AssertionError("expected ValueError for a non-boolean flag")
    except ValueError as exc:
        assert "overall must be a boolean" in str(exc), exc
    try:
        auto_dimension(doc, "Nope", "View")
        raise AssertionError("expected ValueError for a missing page")
    except ValueError as exc:
        assert "Nope" in str(exc), exc

    print("NATIVE_AUTO_DIMENSION_OK", flush=True)
finally:
    App.closeDocument(doc.Name)