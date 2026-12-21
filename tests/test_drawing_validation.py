"""Unit tests for the protocol-22 drawing validation helper (FreeCAD stubbed)."""

import sys
import types
from pathlib import Path
from typing import Any

import pytest

ADDON_DIR = Path(__file__).resolve().parents[1] / "addon" / "FreeCADMCP"
if str(ADDON_DIR) not in sys.path:
    sys.path.insert(0, str(ADDON_DIR))

# drawing_validation imports rpc_server.drawings, which imports FreeCAD at the
# top level; stub it just for the import so these tests stay FreeCAD-free.
_missing = object()
_saved = sys.modules.get("FreeCAD", _missing)
sys.modules["FreeCAD"] = types.ModuleType("FreeCAD")
try:
    from rpc_server.drawing_validation import validate_drawing  # noqa: E402
finally:
    if _saved is _missing:
        sys.modules.pop("FreeCAD", None)
    else:
        sys.modules["FreeCAD"] = _saved


class FakeBoundBox:
    def __init__(self, xmin: float, ymin: float, xmax: float, ymax: float) -> None:
        self.XMin, self.YMin = xmin, ymin
        self.XMax, self.YMax = xmax, ymax


class FakeEdge:
    def __init__(self, xmin: float, ymin: float, xmax: float, ymax: float) -> None:
        self.BoundBox = FakeBoundBox(xmin, ymin, xmax, ymax)


class FakeViewPart:
    def __init__(self, name: str, x: float = 0.0, y: float = 0.0,
                 source: list[Any] | None = None, edges: list[Any] | None = None):
        self.Name = name
        self.TypeId = "TechDraw::DrawViewPart"
        self.X = x
        self.Y = y
        self.Source = source if source is not None else ["Box"]
        self._edges = edges if edges is not None else [FakeEdge(-10.0, -5.0, 10.0, 5.0)]

    def getVisibleEdges(self):
        return self._edges


class FakeAnnotation:
    def __init__(self, name: str, x: float = 0.0, y: float = 0.0) -> None:
        self.Name = name
        self.TypeId = "TechDraw::DrawViewAnnotation"
        self.X = x
        self.Y = y


class FakeSheet:
    def __init__(self, name: str, contents: dict[str, str] | None = None) -> None:
        self.Name = name
        self.TypeId = "Spreadsheet::Sheet"
        self._contents = contents or {}

    def getContents(self, address: str) -> str:
        return self._contents.get(address, "")


class FakeSheetView:
    def __init__(self, name: str, sheet: Any, cell_start: str = "A1",
                 cell_end: str = "D1", x: float = 0.0, y: float = 0.0) -> None:
        self.Name = name
        self.TypeId = "TechDraw::DrawViewSpreadsheet"
        self.Source = sheet
        self.CellStart = cell_start
        self.CellEnd = cell_end
        self.X = x
        self.Y = y


class FakeDimension:
    def __init__(self, name: str, refs2d: list[Any] | None = None,
                 refs3d: list[Any] | None = None, arbitrary: bool = False,
                 value: Any = None, error: BaseException | None = None) -> None:
        self.Name = name
        self.TypeId = "TechDraw::DrawViewDimension"
        self.References2D = list(refs2d or [])
        self.References3D = list(refs3d or [])
        self.Arbitrary = arbitrary
        self._value = value
        self._error = error

    def getRawValue(self):
        if self._error is not None:
            raise self._error
        return self._value


class FakeTemplate:
    def __init__(self, texts: dict[str, str] | None = None,
                 width: float = 420.0, height: float = 297.0) -> None:
        self.TypeId = "TechDraw::DrawSVGTemplate"
        self.Width = width
        self.Height = height
        self.EditableTexts = texts if texts is not None else {"AuthorName": "A", "scale": "1:1"}


class FakePage:
    def __init__(self, name: str = "Page", views: list[Any] | None = None,
                 template: Any = "default", width: float = 420.0,
                 height: float = 297.0) -> None:
        self.Name = name
        self.TypeId = "TechDraw::DrawPage"
        self.Views = list(views or [])
        if template == "default":
            template = FakeTemplate()
        self.Template = template
        self.PageWidth = width
        self.PageHeight = height


class FakeObj:
    def __init__(self, name: str, type_id: str = "Part::Box") -> None:
        self.Name = name
        self.TypeId = type_id


class FakeShape:
    def __init__(self, volume: float) -> None:
        self.Volume = volume
        self.Solids = [object()]

    def isNull(self) -> bool:
        return False


class FakeSolid:
    def __init__(self, name: str, label: str, volume: float) -> None:
        self.Name = name
        self.Label = label
        self.Shape = FakeShape(volume)


class FakeDoc:
    def __init__(self, name: str = "Doc", objects: list[Any] | None = None,
                 recompute_error: BaseException | None = None) -> None:
        self.Name = name
        self.Objects = list(objects or [])
        self._recompute_error = recompute_error
        self.recompute_calls = 0

    def getObject(self, name: str):
        return next((obj for obj in self.Objects if obj.Name == name), None)

    def recompute(self):
        self.recompute_calls += 1
        if self._recompute_error is not None:
            raise self._recompute_error
        return 0


def make_doc(views: list[Any], template: Any = "default",
             extra_objects: list[Any] | None = None) -> FakeDoc:
    """A document whose only page holds ``views`` (the views live in it too)."""
    page = FakePage(views=views, template=template)
    return FakeDoc(objects=list(extra_objects or []) + list(views) + [page])


def issues_of(result: dict, kind: str) -> list[dict]:
    return [issue for page in result["pages"]
            for issue in page["issues"] if issue["kind"] == kind]


def test_clean_page_reports_no_issues() -> None:
    view = FakeViewPart("View", 100.0, 100.0)
    doc = make_doc([view])
    result = validate_drawing(doc)
    assert result["success"] is True
    assert result["valid"] is True
    assert result["pages_checked"] == 1
    assert result["issue_count"] == 0
    assert result["pages"][0]["issues"] == []
    assert result["pages"][0]["width_mm"] == 420.0
    assert result["recompute_errors"] == []
    assert doc.recompute_calls == 1


def test_view_outside_page_is_reported() -> None:
    view = FakeViewPart("View", 415.0, 290.0)  # footprint [405, 285, 425, 295]
    doc = make_doc([view])
    result = validate_drawing(doc)
    off_page = issues_of(result, "view_off_page")
    assert len(off_page) == 1
    assert off_page[0]["view"] == "View"
    assert off_page[0]["footprint"] == [405.0, 285.0, 425.0, 295.0]
    assert result["valid"] is False
    assert result["summary"] == {"view_off_page": 1}


def test_footprint_uses_pre_scaled_edge_geometry() -> None:
    # Real TechDraw geometry already carries scale and rotation, so the module
    # only shifts the local bounding box by the view position.
    view = FakeViewPart("View", 100.0, 100.0,
                        edges=[FakeEdge(-20.0, -10.0, 20.0, 10.0)])
    result = validate_drawing(make_doc([view]))
    assert result["valid"] is True
    assert result["pages"][0]["issues"] == []


def test_overlapping_views_are_reported() -> None:
    view_a = FakeViewPart("A", 100.0, 100.0)   # [90, 95, 110, 105]
    view_b = FakeViewPart("B", 115.0, 100.0)   # [105, 95, 125, 105]
    result = validate_drawing(make_doc([view_a, view_b]))
    overlap = issues_of(result, "overlapping_views")
    assert len(overlap) == 1
    assert overlap[0]["views"] == ["A", "B"]
    assert overlap[0]["overlap"] == [105.0, 95.0, 110.0, 105.0]


def test_views_that_only_touch_are_not_overlapping() -> None:
    view_a = FakeViewPart("A", 100.0, 100.0)   # xmax 110
    view_b = FakeViewPart("B", 120.0, 100.0)   # xmin 110
    result = validate_drawing(make_doc([view_a, view_b]))
    assert result["valid"] is True


def test_orphan_views_are_reported() -> None:
    part = FakeViewPart("View", 100.0, 100.0, source=[])
    sheet_view = FakeSheetView("BOMView", None)
    result = validate_drawing(make_doc([part, sheet_view]))
    orphans = issues_of(result, "orphan_view")
    assert {"kind": "orphan_view", "view": "View",
            "type_id": "TechDraw::DrawViewPart"} in orphans
    assert {"kind": "orphan_view", "view": "BOMView",
            "type_id": "TechDraw::DrawViewSpreadsheet"} in orphans


def test_stale_dimension_missing_reference() -> None:
    view = FakeViewPart("View", 100.0, 100.0)
    dim = FakeDimension("Dim", refs2d=[(FakeObj("Ghost"), ("Edge0",))])
    result = validate_drawing(make_doc([view, dim]))
    stale = issues_of(result, "stale_dimension")
    assert len(stale) == 1
    assert stale[0]["dimension"] == "Dim"
    assert "Ghost" in stale[0]["reason"]


def test_stale_dimension_deleted_object() -> None:
    view = FakeViewPart("View", 100.0, 100.0)
    dim = FakeDimension("Dim", refs2d=[("not-an-object", ("Edge0",))])
    result = validate_drawing(make_doc([view, dim]))
    stale = issues_of(result, "stale_dimension")
    assert "<deleted object>" in stale[0]["reason"]


def test_stale_dimension_that_cannot_measure() -> None:
    view = FakeViewPart("View", 100.0, 100.0)
    dim = FakeDimension("Dim", refs2d=[(view, ("Edge0",))],
                        error=ValueError("no such edge"))
    result = validate_drawing(make_doc([view, dim]))
    stale = issues_of(result, "stale_dimension")
    assert "cannot be measured" in stale[0]["reason"]


def test_measuring_dimension_is_fine() -> None:
    view = FakeViewPart("View", 100.0, 100.0)
    dim = FakeDimension("Dim", refs2d=[(view, ("Edge0", "Edge1"))], value=20.0)
    result = validate_drawing(make_doc([view, dim]))
    assert issues_of(result, "stale_dimension") == []


def test_arbitrary_dimension_is_skipped() -> None:
    view = FakeViewPart("View", 100.0, 100.0)
    dim = FakeDimension("Dim", refs2d=[(FakeObj("Ghost"), ())],
                        arbitrary=True, error=ValueError("never measured"))
    result = validate_drawing(make_doc([view, dim]))
    assert issues_of(result, "stale_dimension") == []


def test_empty_title_fields_are_reported() -> None:
    template = FakeTemplate(texts={"AuthorName": "", "scale": "1:1", "Weight": "  "})
    view = FakeViewPart("View", 100.0, 100.0)
    result = validate_drawing(make_doc([view], template=template))
    fields = [issue["field"] for issue in issues_of(result, "empty_title_field")]
    assert fields == ["AuthorName", "Weight"]


def test_missing_template_is_reported() -> None:
    view = FakeViewPart("View", 100.0, 100.0)
    result = validate_drawing(make_doc([view], template=None))
    assert issues_of(result, "missing_template") == [{"kind": "missing_template"}]
    # The page size still comes from the page properties.
    assert result["pages"][0]["width_mm"] == 420.0


def test_annotation_off_page_uses_position() -> None:
    note = FakeAnnotation("Note", 500.0, 100.0)
    result = validate_drawing(make_doc([note]))
    off_page = issues_of(result, "view_off_page")
    assert len(off_page) == 1
    assert off_page[0]["position"] == [500.0, 100.0]


def bom_doc(cell_end: str = "D2", quantity: str = "2") -> FakeDoc:
    sheet = FakeSheet("Page_BOM", {
        "A1": "Pos", "B1": "Name", "C1": "Qty", "D1": "Volume (mm3)",
        "A2": "1", "B2": "'Box", "C2": quantity, "D2": "200.0",
    })
    sheet_view = FakeSheetView("Page_BOMView", sheet, cell_end=cell_end)
    solids = [FakeSolid("Box", "Box", 100.0), FakeSolid("Box001", "Box", 100.0)]
    return make_doc([sheet_view], extra_objects=solids)


def test_bom_match_reports_no_issue() -> None:
    result = validate_drawing(bom_doc())
    assert result["valid"] is True, result["pages"][0]["issues"]


def test_bom_mismatch_reports_differences() -> None:
    result = validate_drawing(bom_doc(quantity="3"))
    mismatch = issues_of(result, "bom_mismatch")
    assert len(mismatch) == 1
    assert mismatch[0]["sheet"] == "Page_BOM"
    assert any("quantity" in difference for difference in mismatch[0]["differences"])


def test_bom_missing_row_is_reported() -> None:
    sheet = FakeSheet("Page_BOM", {
        "A1": "Pos", "B1": "Name", "C1": "Qty", "D1": "Volume (mm3)",
        "A2": "1", "B2": "'Box", "C2": "1", "D2": "100.0",
    })
    sheet_view = FakeSheetView("Page_BOMView", sheet, cell_end="D2")
    solids = [FakeSolid("Box", "Box", 100.0), FakeSolid("Plate", "Plate", 50.0)]
    result = validate_drawing(make_doc([sheet_view], extra_objects=solids))
    mismatch = issues_of(result, "bom_mismatch")
    assert len(mismatch) == 1
    differences = mismatch[0]["differences"]
    assert any("Plate" in difference for difference in differences), differences


def test_unknown_page_is_rejected() -> None:
    doc = FakeDoc(objects=[FakeObj("Box")])
    with pytest.raises(ValueError, match="not found"):
        validate_drawing(doc, page="Ghost")
    with pytest.raises(ValueError, match="not found"):
        validate_drawing(doc, page="Box")  # exists, but is not a drawing page


def test_recompute_error_is_recorded() -> None:
    doc = FakeDoc(objects=[], recompute_error=RuntimeError("boom"))
    result = validate_drawing(doc)
    assert result["success"] is True
    assert result["valid"] is False
    assert any("boom" in note for note in result["recompute_errors"])


def test_no_pages_is_valid() -> None:
    result = validate_drawing(FakeDoc(objects=[]))
    assert result["pages_checked"] == 0
    assert result["valid"] is True
    assert result["issue_count"] == 0