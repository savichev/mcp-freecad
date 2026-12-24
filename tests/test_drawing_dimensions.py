"""Unit tests for the addon TechDraw auto-dimensioning module.

The planning helpers are pure Python over geometry doubles; the
``auto_dimension`` flow test stubs ``rpc_server.drawings``,
``rpc_server.transaction`` and ``FreeCAD`` the same way the drawings tests
stub their dependencies.
"""

import importlib.util
from pathlib import Path
import sys
import types

import pytest


MODULE_PATH = (
    Path(__file__).resolve().parents[1]
    / "addon" / "FreeCADMCP" / "rpc_server" / "drawing_dimensions.py"
)


def load_drawing_dimensions() -> types.ModuleType:
    spec = importlib.util.spec_from_file_location("_drawing_dimensions_test", MODULE_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


dd = load_drawing_dimensions()


class FakeVector:
    def __init__(self, x=0.0, y=0.0, z=0.0):
        self.x, self.y, self.z = float(x), float(y), float(z)


class FakeVertexObject:
    """A vertex double exposing ``.Point`` instead of plain coordinates."""

    def __init__(self, x, y):
        self.Point = FakeVector(x, y)


class FakeBox:
    def __init__(self, xmin, ymin, xmax, ymax):
        self.XMin, self.YMin, self.XMax, self.YMax = xmin, ymin, xmax, ymax


class FakeCurve:
    def __init__(self, type_id, radius=None, centre=None):
        self.TypeId = type_id
        self.Radius = radius
        self.Center = centre


class FakeEdge:
    def __init__(self, curve=None, bounds=None, closed=True):
        self.Curve = curve
        self.BoundBox = bounds
        self._closed = closed

    def isClosed(self):
        return self._closed


class FakeView:
    def __init__(self, edges=(), vertices=(), scale=1.0):
        self.Name = "View"
        self.TypeId = "TechDraw::DrawViewPart"
        self.Scale = scale
        self._edges = list(edges)
        # getVisibleVertexes yields plain vectors in real FreeCAD.
        self._vertices = [FakeVector(x, y) for x, y in vertices]

    def getVisibleEdges(self):
        return list(self._edges)

    def getVisibleVertexes(self):
        return list(self._vertices)


class RaisingView(FakeView):
    def getVisibleEdges(self):
        raise RuntimeError("boom")

    def getVisibleVertexes(self):
        raise RuntimeError("boom")


def plate_edges() -> list[FakeEdge]:
    """The probe plate: 60x40 rectangle plus Ø10 and Ø6 hole circles."""
    rect = [(-30, -20, 30, -20), (30, -20, 30, 20), (30, 20, -30, 20),
            (-30, 20, -30, -20)]
    edges = [FakeEdge(FakeCurve("Part::GeomLine"), FakeBox(x0, y0, x1, y1))
             for x0, y0, x1, y1 in rect]
    edges.append(FakeEdge(FakeCurve("Part::GeomCircle", 5.0, FakeVector(-15, 0)),
                          FakeBox(-20, -5, -10, 5)))
    edges.append(FakeEdge(FakeCurve("Part::GeomCircle", 3.0, FakeVector(15, 0)),
                          FakeBox(12, -3, 18, 3)))
    return edges


#: Probe vertex order: 4 corners, then per hole the seam point twice and the
#: centre vertex once (TechDraw creates a vertex at every circle centre).
PLATE_POINTS = [
    (-30.0, -20.0),  # Vertex0
    (30.0, -20.0),   # Vertex1
    (30.0, 20.0),    # Vertex2
    (-30.0, 20.0),   # Vertex3
    (-10.0, 0.0),    # Vertex4 hole1 seam
    (-10.0, 0.0),    # Vertex5 hole1 seam duplicate
    (-15.0, 0.0),    # Vertex6 hole1 centre
    (18.0, 0.0),     # Vertex7 hole2 seam
    (18.0, 0.0),     # Vertex8 hole2 seam duplicate
    (15.0, 0.0),     # Vertex9 hole2 centre
]


def plan(points=PLATE_POINTS, edges=None, **flags):
    options = {"overall": True, "diameters": True, "centers": True}
    options.update(flags)
    edges = plate_edges() if edges is None else edges
    circles = dd._collect_circles(edges)
    bounds = dd._edge_bounds(edges)
    return dd._plan_dimensions(points, circles, bounds, **options)


# ---- planning helpers ----

def test_plan_full_plate() -> None:
    candidates, skipped = plan()
    assert skipped == []
    assert len(candidates) == 5  # 2 diameters + DistanceX + DistanceY + 1 Distance

    dia4 = next(c for c in candidates if c["references"] == ["Edge4"])
    assert dia4["type"] == "Diameter"
    assert dia4["expected"] == 10.0
    # Label offset: centre + radius + half margin (0.08 * 60 = 4.8).
    assert dia4["x"] == pytest.approx(-15 + 5 + 2.4)
    assert dia4["y"] == pytest.approx(0 + 5 + 2.4)

    dia5 = next(c for c in candidates if c["references"] == ["Edge5"])
    assert dia5["expected"] == 6.0
    assert dia5["x"] == pytest.approx(15 + 3 + 2.4)

    dist_x = next(c for c in candidates if c["type"] == "DistanceX")
    assert dist_x["references"] == ["Vertex0", "Vertex1"]
    assert dist_x["expected"] == 60.0
    assert dist_x["y"] == pytest.approx(-20 - 4.8)

    dist_y = next(c for c in candidates if c["type"] == "DistanceY")
    assert dist_y["references"] == ["Vertex0", "Vertex2"]
    assert dist_y["expected"] == 40.0
    assert dist_y["x"] == pytest.approx(-30 - 4.8)

    centre = next(c for c in candidates if c["type"] == "Distance")
    assert centre["references"] == ["Vertex6", "Vertex9"]
    assert centre["expected"] == 30.0
    # Label sits on the perpendicular bisector of the centre line.
    assert centre["x"] == pytest.approx(0.0)
    assert centre["y"] == pytest.approx(0.6 * 4.8)


def test_plan_group_toggles() -> None:
    only_overall, _ = plan(diameters=False, centers=False)
    assert [c["type"] for c in only_overall] == ["DistanceX", "DistanceY"]

    only_diameters, _ = plan(overall=False, centers=False)
    assert [c["type"] for c in only_diameters] == ["Diameter", "Diameter"]

    only_centers, _ = plan(overall=False, diameters=False)
    assert [c["type"] for c in only_centers] == ["Distance"]


def test_plan_rectangle_without_holes() -> None:
    rect = [(-30, -20, 30, -20), (30, -20, 30, 20), (30, 20, -30, 20),
            (-30, 20, -30, -20)]
    edges = [FakeEdge(FakeCurve("Part::GeomLine"), FakeBox(x0, y0, x1, y1))
             for x0, y0, x1, y1 in rect]
    corners = [(-30.0, -20.0), (30.0, -20.0), (30.0, 20.0), (-30.0, 20.0)]
    candidates, skipped = plan(points=corners, edges=edges)
    assert {c["type"] for c in candidates} == {"DistanceX", "DistanceY"}
    reasons = {(entry["group"], entry["reason"]) for entry in skipped}
    assert ("diameters", "the view projects no full circles") in reasons
    assert ("centers", "fewer than two full circles to dimension") in reasons


def test_plan_curved_silhouette_skips_overall() -> None:
    # A lone circle: the seam vertices sit at the rightmost point only, so
    # the outline extremes are not vertices and the overall group must skip.
    edges = [FakeEdge(FakeCurve("Part::GeomCircle", 20.0, FakeVector(0, 0)),
                      FakeBox(-20, -20, 20, 20))]
    points = [(20.0, 0.0), (20.0, 0.0), (0.0, 0.0)]
    candidates, skipped = plan(points=points, edges=edges, centers=False)
    assert [(c["type"], c["expected"]) for c in candidates] == [("Diameter", 40.0)]
    overall = [entry for entry in skipped if entry["group"] == "overall"]
    assert len(overall) == 1
    assert "not vertices" in overall[0]["reason"]


def test_plan_degenerate_extent() -> None:
    edges = [FakeEdge(FakeCurve("Part::GeomLine"), FakeBox(0, -20, 0, 20))]
    candidates, skipped = plan(points=[(0.0, -20.0), (0.0, 20.0)], edges=edges,
                               diameters=False, centers=False)
    assert candidates == []
    assert skipped == [{"group": "overall", "reason": "degenerate view extent"}]


def test_plan_concentric_circles_share_centre_vertex() -> None:
    edges = [
        FakeEdge(FakeCurve("Part::GeomCircle", 5.0, FakeVector(-15, 0)),
                 FakeBox(-20, -5, -10, 5)),
        FakeEdge(FakeCurve("Part::GeomCircle", 3.0, FakeVector(-15, 0)),
                 FakeBox(-18, -3, -12, 3)),
    ]
    candidates, skipped = plan(points=[(-15.0, 0.0)], edges=edges,
                               overall=False)
    assert [c["type"] for c in candidates] == ["Diameter", "Diameter"]
    centre = [entry for entry in skipped if entry["group"] == "centers"]
    assert len(centre) == 1
    assert "concentric" in centre[0]["reason"]


def test_collect_circles_deduplicates_and_skips_arcs() -> None:
    circle = FakeCurve("Part::GeomCircle", 5.0, FakeVector(-15, 0))
    edges = [
        FakeEdge(circle, FakeBox(-20, -5, -10, 5)),
        FakeEdge(circle, FakeBox(-20, -5, -10, 5)),  # coincident duplicate
        FakeEdge(circle, FakeBox(-20, -5, -10, 5), closed=False),  # arc
        FakeEdge(FakeCurve("Part::GeomLine"), FakeBox(0, 0, 1, 1)),
    ]
    circles = dd._collect_circles(edges)
    assert circles == [{"edge": "Edge0", "centre": (-15.0, 0.0), "radius": 5.0}]


def test_vertex_points_accepts_vectors_and_vertices() -> None:
    class MixedView(FakeView):
        def getVisibleVertexes(self):
            return [FakeVector(1, 2), FakeVertexObject(3, 4), "junk"]

    points = dd._vertex_points(MixedView())
    assert points == [(1.0, 2.0), (3.0, 4.0)]


def test_visible_geometry_fallbacks() -> None:
    assert dd._visible_edges(RaisingView()) == []
    assert dd._vertex_points(RaisingView()) == []
    assert dd._edge_bounds([]) is None
    assert dd._edge_bounds([FakeEdge(bounds=None)]) is None


def test_edge_bounds_unions_boxes() -> None:
    edges = [FakeEdge(bounds=FakeBox(-30, -20, 30, 20)),
             FakeEdge(bounds=FakeBox(-20, -5, -10, 5)),
             FakeEdge(bounds=None)]
    assert dd._edge_bounds(edges) == [-30.0, -20.0, 30.0, 20.0]


@pytest.mark.parametrize("extent,expected", [(60.0, 4.8), (10.0, 2.0), (1000.0, 20.0)])
def test_label_margin_clamps(extent: float, expected: float) -> None:
    bounds = [-extent / 2, -extent / 2, extent / 2, extent / 2]
    assert dd._label_margin(bounds) == pytest.approx(expected)


def test_view_scale_fallbacks() -> None:
    assert dd._view_scale(FakeView(scale=0.5)) == 0.5

    scaleless = FakeView()
    del scaleless.Scale
    assert dd._view_scale(scaleless) == 1.0
    assert dd._view_scale(FakeView(scale=0.0)) == 1.0
    assert dd._view_scale(FakeView(scale=float("nan"))) == 1.0


def test_existing_keys_groups_reference_forms() -> None:
    view = FakeView()
    other = FakeView()
    other.Name = "Other"
    dims = [
        types.SimpleNamespace(TypeId="TechDraw::DrawViewDimension", Type="Diameter",
                              References2D=[(view, ("Edge4",))]),
        types.SimpleNamespace(TypeId="TechDraw::DrawViewDimension", Type="DistanceX",
                              References2D=[(view, "Vertex0"), (view, "Vertex1")]),
        types.SimpleNamespace(TypeId="TechDraw::DrawViewDimension", Type="Distance",
                              References2D=[(other, "Vertex0")]),
        types.SimpleNamespace(TypeId="Part::Feature", Name="Box"),
    ]
    doc = types.SimpleNamespace(Objects=dims)
    keys = dd._existing_keys(doc, view)
    assert keys == {("Diameter", frozenset({"Edge4"})),
                    ("DistanceX", frozenset({"Vertex0", "Vertex1"}))}


def test_matches_relative_tolerance() -> None:
    assert dd._matches(60.0, 60.0)
    assert dd._matches(60.0 + 5e-6, 60.0)
    assert not dd._matches(60.001, 60.0)


# ---- auto_dimension flow (FreeCAD/transaction stubbed) ----

#: True (unscaled) measured values the fake getRawValue reports per dimension.
RAW_VALUES = {
    ("Diameter", ("Edge4",)): 10.0,
    ("Diameter", ("Edge5",)): 6.0,
    ("DistanceX", ("Vertex0", "Vertex1")): 60.0,
    ("DistanceY", ("Vertex0", "Vertex2")): 40.0,
    ("Distance", ("Vertex6", "Vertex9")): 30.0,
}


def reference_raw(dim) -> float:
    refs = []
    for entry in dim.References2D:
        names = entry[1]
        refs.extend(names if isinstance(names, (tuple, list)) else [names])
    key = (dim.Type, tuple(refs))
    if key not in RAW_VALUES:
        raise AssertionError(f"unexpected dimension {key}")
    return RAW_VALUES[key]


class FakePage:
    Name = "Page"

    def __init__(self):
        self.views = []

    def addView(self, view):
        self.views.append(view)


class FakeDimDoc:
    def __init__(self, raw_hook=reference_raw):
        self.Name = "Doc"
        self.objects: dict[str, types.SimpleNamespace] = {}
        self.removed: list[str] = []
        self.recomputed = 0
        self.raw_hook = raw_hook

    def addObject(self, type_id, name):
        candidate = name
        suffix = 1
        while candidate in self.objects:
            candidate = f"{name}{suffix:03d}"
            suffix += 1
        obj = types.SimpleNamespace(Name=candidate, TypeId=type_id,
                                    Type=None, References2D=[], X=None, Y=None)
        obj.getRawValue = lambda: self.raw_hook(obj)
        self.objects[candidate] = obj
        return obj

    def getObject(self, name):
        return self.objects.get(name)

    def removeObject(self, name):
        self.removed.append(name)
        self.objects.pop(name, None)

    @property
    def Objects(self):
        return list(self.objects.values())

    def recompute(self):
        self.recomputed += 1


def stub_flow(monkeypatch: pytest.MonkeyPatch, page, view):
    """Stub the lazy imports of ``auto_dimension`` with the given page/view."""
    package = types.ModuleType("rpc_server")
    package.__path__ = []
    drawings = types.ModuleType("rpc_server.drawings")
    transaction = types.ModuleType("rpc_server.transaction")
    freecad = types.ModuleType("FreeCAD")
    freecad.Console = types.SimpleNamespace(PrintMessage=lambda _message: None)
    drawings._resolve_page_and_view = lambda _doc, _page, _view: (page, view)
    transaction.run_transaction = lambda _doc, _label, build: build()
    monkeypatch.setitem(sys.modules, "rpc_server", package)
    monkeypatch.setitem(sys.modules, "rpc_server.drawings", drawings)
    monkeypatch.setitem(sys.modules, "rpc_server.transaction", transaction)
    monkeypatch.setitem(sys.modules, "FreeCAD", freecad)


def test_auto_dimension_full_flow(monkeypatch) -> None:
    page, view = FakePage(), FakeView(plate_edges(), PLATE_POINTS)
    stub_flow(monkeypatch, page, view)
    doc = FakeDimDoc()

    result = dd.auto_dimension(doc, "Page", "View")
    assert result["success"] is True
    assert result["mutation_outcome"] == "completed"
    assert result["page_name"] == "Page"
    assert result["view_name"] == "View"
    assert result["scale"] == 1.0
    assert result["skipped"] == []
    assert len(result["dimensions"]) == 5
    assert doc.removed == []
    assert doc.recomputed == 1

    by_refs = {tuple(dim["references"]): dim for dim in result["dimensions"]}
    assert by_refs[("Edge4",)]["value"] == 10.0
    assert by_refs[("Edge5",)]["value"] == 6.0
    assert by_refs[("Vertex0", "Vertex1")]["type"] == "DistanceX"
    assert by_refs[("Vertex0", "Vertex1")]["value"] == 60.0
    assert by_refs[("Vertex0", "Vertex2")]["type"] == "DistanceY"
    assert by_refs[("Vertex6", "Vertex9")]["type"] == "Distance"
    assert by_refs[("Vertex6", "Vertex9")]["value"] == 30.0

    # Every created object is a dimension on the page.
    assert len(page.views) == 5
    assert all(obj.TypeId == "TechDraw::DrawViewDimension" for obj in page.views)
    assert all(obj.X is not None and obj.Y is not None for obj in page.views)


def test_auto_dimension_removes_mismatched_values(monkeypatch) -> None:
    page, view = FakePage(), FakeView(plate_edges(), PLATE_POINTS)
    stub_flow(monkeypatch, page, view)
    doc = FakeDimDoc(raw_hook=lambda dim: 99.0 if dim.Type == "Diameter"
                     and dim.References2D[0][1] == "Edge5" else reference_raw(dim))

    result = dd.auto_dimension(doc, "Page", "View")
    assert len(result["dimensions"]) == 4
    mismatch = [entry for entry in result["skipped"]
                if entry["reason"] == "measured value did not match the view geometry"]
    assert len(mismatch) == 1
    assert mismatch[0]["group"] == "diameters"
    assert mismatch[0]["references"] == ["Edge5"]
    assert mismatch[0]["measured"] == 99.0
    assert mismatch[0]["expected"] == 6.0
    # The wrong dimension was removed from the document and the page.
    assert len(doc.removed) == 1
    assert len(doc.objects) == 4


def test_auto_dimension_keeps_dimension_when_getter_fails(monkeypatch) -> None:
    page, view = FakePage(), FakeView(plate_edges(), PLATE_POINTS)
    stub_flow(monkeypatch, page, view)

    def always_raises(_dim):
        raise RuntimeError("no measurement headless")

    doc = FakeDimDoc(raw_hook=always_raises)
    result = dd.auto_dimension(doc, "Page", "View")
    assert len(result["dimensions"]) == 5
    assert all(dim["value"] is None for dim in result["dimensions"])
    assert result["skipped"] == []
    assert doc.removed == []


def test_auto_dimension_is_idempotent(monkeypatch) -> None:
    page, view = FakePage(), FakeView(plate_edges(), PLATE_POINTS)
    stub_flow(monkeypatch, page, view)
    doc = FakeDimDoc()

    first = dd.auto_dimension(doc, "Page", "View")
    assert len(first["dimensions"]) == 5
    second = dd.auto_dimension(doc, "Page", "View")
    assert second["dimensions"] == []
    assert len(second["skipped"]) == 5
    assert all(entry["reason"] == "an identical dimension already exists"
               for entry in second["skipped"])
    assert len(doc.objects) == 5
    assert doc.removed == []
    assert len(page.views) == 5


def test_auto_dimension_scale_divides_expected_values(monkeypatch) -> None:
    # Half-scale view: geometry halves, planned values halve, but the true
    # values (what getRawValue reports) stay the same.
    rect = [(-15, -10, 15, -10), (15, -10, 15, 10), (15, 10, -15, 10),
            (-15, 10, -15, -10)]
    edges = [FakeEdge(FakeCurve("Part::GeomLine"), FakeBox(x0, y0, x1, y1))
             for x0, y0, x1, y1 in rect]
    edges.append(FakeEdge(FakeCurve("Part::GeomCircle", 2.5, FakeVector(-7.5, 0)),
                          FakeBox(-10, -2.5, -5, 2.5)))
    edges.append(FakeEdge(FakeCurve("Part::GeomCircle", 1.5, FakeVector(7.5, 0)),
                          FakeBox(6, -1.5, 9, 1.5)))
    points = [(-15.0, -10.0), (15.0, -10.0), (15.0, 10.0), (-15.0, 10.0),
              (-5.0, 0.0), (-5.0, 0.0), (-7.5, 0.0),
              (9.0, 0.0), (9.0, 0.0), (7.5, 0.0)]
    page, view = FakePage(), FakeView(edges, points, scale=0.5)
    stub_flow(monkeypatch, page, view)
    doc = FakeDimDoc()

    result = dd.auto_dimension(doc, "Page", "View")
    assert result["scale"] == 0.5
    by_refs = {tuple(dim["references"]): dim for dim in result["dimensions"]}
    # RAW_VALUES reports true values; expected/scale must match them.
    assert by_refs[("Edge4",)]["value"] == 10.0
    assert by_refs[("Vertex0", "Vertex1")]["value"] == 60.0
    assert by_refs[("Vertex6", "Vertex9")]["value"] == 30.0


def test_auto_dimension_group_toggles(monkeypatch) -> None:
    page, view = FakePage(), FakeView(plate_edges(), PLATE_POINTS)
    stub_flow(monkeypatch, page, view)
    doc = FakeDimDoc()

    result = dd.auto_dimension(doc, "Page", "View", overall=False, diameters=False)
    assert [dim["type"] for dim in result["dimensions"]] == ["Distance"]
    assert result["skipped"] == []


def test_auto_dimension_rejects_non_boolean_flags() -> None:
    # Validation runs before any import or document access: fail fast.
    with pytest.raises(ValueError, match="overall must be a boolean"):
        dd.auto_dimension(FakeDimDoc(), "Page", "View", overall="yes")
    with pytest.raises(ValueError, match="centers must be a boolean"):
        dd.auto_dimension(FakeDimDoc(), "Page", "View", centers=1)


def test_auto_dimension_propagates_resolution_errors(monkeypatch) -> None:
    package = types.ModuleType("rpc_server")
    package.__path__ = []
    drawings = types.ModuleType("rpc_server.drawings")
    transaction = types.ModuleType("rpc_server.transaction")

    def missing(_doc, page_name, _view):
        raise ValueError(f"Page '{page_name}' not found in document 'Doc'.")

    drawings._resolve_page_and_view = missing
    transaction.run_transaction = lambda _doc, _label, build: build()
    monkeypatch.setitem(sys.modules, "rpc_server", package)
    monkeypatch.setitem(sys.modules, "rpc_server.drawings", drawings)
    monkeypatch.setitem(sys.modules, "rpc_server.transaction", transaction)
    with pytest.raises(ValueError, match="Page 'Nope' not found"):
        dd.auto_dimension(FakeDimDoc(), "Nope", "View")


def test_auto_dimension_without_geometry(monkeypatch) -> None:
    for view in (FakeView(), RaisingView()):
        page = FakePage()
        stub_flow(monkeypatch, page, view)
        doc = FakeDimDoc()
        result = dd.auto_dimension(doc, "Page", "View")
        assert result["dimensions"] == []
        assert result["skipped"] == [
            {"group": "all", "reason": "the view projects no geometry"},
        ]
        assert doc.objects == {}