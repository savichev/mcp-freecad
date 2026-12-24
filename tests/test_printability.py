"""Unit tests for the protocol-31 printability module.

The geometry helpers are pure Python over doubles (facets, meshes, wires and
an ``inside`` callable); the ``check_printability``/``slice_model`` flow tests
stub ``FreeCAD``, ``MeshPart``, ``Part`` and ``rpc_server.drawings`` the same
way the other addon-module tests stub their dependencies.
"""

import importlib.util
from pathlib import Path
import sys
import types

import pytest


MODULE_PATH = (
    Path(__file__).resolve().parents[1]
    / "addon" / "FreeCADMCP" / "rpc_server" / "printability.py"
)


def load_printability() -> types.ModuleType:
    spec = importlib.util.spec_from_file_location("_printability_test", MODULE_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


pr = load_printability()


class FakeNormal:
    def __init__(self, x, y, z):
        self.x, self.y, self.z = float(x), float(y), float(z)


class FakeFacet:
    def __init__(self, points, normal, area):
        self.Points = [tuple(p) for p in points]
        self.Normal = (normal if isinstance(normal, FakeNormal)
                       else FakeNormal(*normal))
        self.Area = float(area)


class FakeBox:
    """Bounding box spanning x/y 0..10 and z zmin..zmax."""

    def __init__(self, zmin=0.0, zmax=10.0):
        self.XMin = self.YMin = self.ZMin = float(zmin)
        self.XMax = self.YMax = 10.0
        self.ZMax = float(zmax)


class FakeMesh:
    def __init__(self, facets, zmin=0.0, zmax=10.0, solid=True,
                 non_manifold=False, crossings=(), components=1,
                 volume=0.0, area=0.0):
        self.Facets = list(facets)
        self.BoundBox = FakeBox(zmin, zmax)
        self.CountFacets = len(facets)
        self.Volume = volume
        self.Area = area
        self._solid = solid
        self._non_manifold = non_manifold
        self._crossings = crossings
        self._components = components

    def isSolid(self):
        return self._solid

    def hasNonManifolds(self):
        return self._non_manifold

    def getSelfIntersections(self):
        return list(self._crossings)

    def countComponents(self):
        return self._components


def box_mesh():
    """A closed 10x10x10 box mesh sitting on z=0 (volume 1000, area 600)."""
    facets = [
        FakeFacet([(0, 0, 0), (10, 0, 0), (10, 10, 0), (0, 10, 0)],
                  (0, 0, -1), 100.0),
        FakeFacet([(0, 0, 10), (10, 0, 10), (10, 10, 10), (0, 10, 10)],
                  (0, 0, 1), 100.0),
        FakeFacet([(0, 0, 0), (0, 0, 10), (0, 10, 10), (0, 10, 0)],
                  (-1, 0, 0), 100.0),
        FakeFacet([(10, 0, 0), (10, 0, 10), (10, 10, 10), (10, 10, 0)],
                  (1, 0, 0), 100.0),
        FakeFacet([(0, 0, 0), (0, 0, 10), (10, 0, 10), (10, 0, 0)],
                  (0, -1, 0), 100.0),
        FakeFacet([(0, 10, 0), (0, 10, 10), (10, 10, 10), (10, 10, 0)],
                  (0, 1, 0), 100.0),
    ]
    return FakeMesh(facets, 0.0, 10.0, volume=1000.0, area=600.0)


class FakeShape:
    def __init__(self, volume=1000.0, area=600.0, zmin=0.0, zmax=10.0,
                 inside=None, slice_result=None):
        self.Volume = volume
        self.Area = area
        self.BoundBox = FakeBox(zmin, zmax)
        self._inside = inside or (
            lambda p: (0.0 <= p[0] <= 10.0 and 0.0 <= p[1] <= 10.0
                       and 0.0 <= p[2] <= 10.0))
        self._slice_result = slice_result

    def isInside(self, vector, tolerance, boundary):
        return self._inside((vector.x, vector.y, vector.z))

    def slice(self, direction, height):
        return list(self._slice_result or [])


class RaisingShape(FakeShape):
    def isInside(self, vector, tolerance, boundary):
        raise RuntimeError("isInside exploded")


class FakeObj:
    def __init__(self, name, shape=None, mesh=None):
        self.Name = name
        if shape is not None:
            self.Shape = shape
        if mesh is not None:
            self.Mesh = mesh


class FakeDoc:
    def __init__(self, objects, recompute_error=None):
        self.Name = "Doc"
        self.Objects = list(objects)
        self._by_name = {obj.Name: obj for obj in objects}
        self.recompute_error = recompute_error
        self.recompute_count = 0

    def getObject(self, name):
        return self._by_name.get(name)

    def recompute(self):
        if self.recompute_error is not None:
            raise self.recompute_error
        self.recompute_count += 1


class FakeVec:
    def __init__(self, x=0.0, y=0.0, z=0.0):
        self.x, self.y, self.z = float(x), float(y), float(z)


class FakePoint3(FakeVec):
    pass


class FakeEdgeCurve:
    def __init__(self, type_id):
        self.TypeId = type_id


class FakeEdge:
    def __init__(self, points, type_id="Part::GeomLine"):
        self.Curve = FakeEdgeCurve(type_id)
        self._points = [FakePoint3(*p) for p in points]
        self.requested = None

    def discretize(self, Number=None):
        self.requested = Number
        return list(self._points)


class FakeVertex:
    def __init__(self, point):
        self.Point = point


class FakeWire:
    def __init__(self, edges, length, first_point):
        self.OrderedEdges = edges
        self.Length = length
        self.Vertexes = [FakeVertex(first_point)]


def square_wire(z, inset=0.0):
    lo, hi = inset, 10.0 - inset
    corners = [(lo, lo, z), (hi, lo, z), (hi, hi, z), (lo, hi, z)]
    edges = [FakeEdge([corners[i], corners[(i + 1) % 4]]) for i in range(4)]
    return FakeWire(edges, 4.0 * (hi - lo), FakePoint3(*corners[0]))


class FakeFace:
    def __init__(self, lo, hi, area):
        self._lo, self._hi = lo, hi
        self.Area = area

    def isInside(self, point, tolerance, boundary):
        return (self._lo <= point.x <= self._hi
                and self._lo <= point.y <= self._hi)


@pytest.fixture
def freeCAD_stub(monkeypatch):
    module = types.ModuleType("FreeCAD")
    module.Vector = FakeVec
    monkeypatch.setitem(sys.modules, "FreeCAD", module)
    return module


@pytest.fixture
def meshpart_stub(monkeypatch):
    module = types.ModuleType("MeshPart")
    calls = []

    def install(mesh):
        def mesh_from_shape(Shape=None, LinearDeflection=None):
            calls.append({"shape": Shape, "deflection": LinearDeflection})
            return mesh
        module.meshFromShape = mesh_from_shape

    install.calls = calls
    monkeypatch.setitem(sys.modules, "MeshPart", module)
    return install


@pytest.fixture
def part_stub(monkeypatch):
    module = types.ModuleType("Part")
    mapping = {}

    def install(wires_faces):
        mapping.clear()
        for wire, lo, hi, area in wires_faces:
            mapping[id(wire)] = (lo, hi, area)

        def face(target):
            lo, hi, area = mapping[id(target)]
            return FakeFace(lo, hi, area)

        module.Face = face

    monkeypatch.setitem(sys.modules, "Part", module)
    return install


@pytest.fixture
def drawings_stub(monkeypatch, tmp_path):
    rpc_server = types.ModuleType("rpc_server")
    drawings = types.ModuleType("rpc_server.drawings")
    calls = []

    def resolve(raw, doc, suffix):
        calls.append((raw, doc, suffix))
        name = raw if raw else f"auto{suffix}"
        return str(tmp_path / name)

    drawings.resolve_export_path = resolve
    rpc_server.drawings = drawings
    monkeypatch.setitem(sys.modules, "rpc_server", rpc_server)
    monkeypatch.setitem(sys.modules, "rpc_server.drawings", drawings)
    return calls


# ---------------------------------------------------------------------------
# Pure helpers
# ---------------------------------------------------------------------------

def test_facet_centroid_averages_points():
    facet = FakeFacet([(0, 0, 0), (2, 0, 0), (2, 3, 0), (0, 3, 0)],
                      (0, 0, 1), 6.0)
    assert pr._facet_centroid(facet) == (1.0, 1.5, 0.0)


def test_ray_thickness_measures_a_slab():
    inside = lambda p: 0.0 <= p[0] <= 10.0
    thickness = pr._ray_thickness(inside, (1.0, 5.0, 5.0), (1.0, 0.0, 0.0))
    assert thickness == pytest.approx(9.0, abs=1e-3)


def test_ray_thickness_normalizes_the_direction():
    inside = lambda p: 0.0 <= p[0] <= 10.0
    # A doubled and a negated direction must give the same distances.
    forward = pr._ray_thickness(inside, (1.0, 5.0, 5.0), (2.0, 0.0, 0.0))
    backward = pr._ray_thickness(inside, (1.0, 5.0, 5.0), (-2.0, 0.0, 0.0))
    assert forward == pytest.approx(9.0, abs=1e-3)
    assert backward == pytest.approx(1.0, abs=1e-3)


def test_ray_thickness_returns_none_outside_or_degenerate():
    inside = lambda p: 0.0 <= p[0] <= 10.0
    assert pr._ray_thickness(inside, (11.0, 5.0, 5.0), (1.0, 0.0, 0.0)) is None
    assert pr._ray_thickness(inside, (1.0, 5.0, 5.0), (0.0, 0.0, 0.0)) is None


def test_ray_thickness_caps_at_max_depth():
    thickness = pr._ray_thickness(lambda p: True, (0.0, 0.0, 0.0),
                                  (1.0, 0.0, 0.0))
    assert thickness == pr._MAX_DEPTH


def test_bed_contact_counts_only_downward_bottom_facets():
    mesh = FakeMesh([
        FakeFacet([(0, 0, 0), (10, 0, 0), (10, 10, 0)], (0, 0, -1), 50.0),
        FakeFacet([(0, 0, 0.5), (1, 0, 0.5), (1, 1, 0.5)], (0, 0, -1), 0.5),
        FakeFacet([(0, 0, 0), (0, 0, 10), (0, 10, 10)], (-1, 0, 0), 50.0),
    ])
    assert pr._bed_contact(mesh) == pytest.approx(50.0)


def test_overhangs_exclude_the_bed_contact_band():
    mesh = FakeMesh([
        FakeFacet([(0, 0, 0), (10, 0, 0), (10, 10, 0)], (0, 0, -1), 50.0),
        FakeFacet([(0, 0, 5), (10, 0, 5), (10, 10, 5)], (0, 0, -1), 50.0),
    ])
    result = pr._overhangs(mesh, 45.0, 0.01)
    assert result["area"] == pytest.approx(50.0)
    assert result["facets"] == 1
    assert result["zmin"] == 5.0 and result["zmax"] == 5.0
    assert result["angle"] == 45.0


def test_overhangs_angle_threshold_discriminates():
    # n.z = -0.6 corresponds to ~36.9 degrees from vertical: flagged at 30,
    # clean at 45 and 60.
    facet = FakeFacet([(0, 0, 5), (1, 0, 5), (1, 1, 5)], (0, 0, -0.6), 0.5)
    mesh = FakeMesh([facet])
    assert pr._overhangs(mesh, 30.0, 0.01)["area"] == pytest.approx(0.5)
    assert pr._overhangs(mesh, 45.0, 0.01)["area"] == 0.0
    assert pr._overhangs(mesh, 60.0, 0.01)["area"] == 0.0


def test_mesh_health_reports_and_tolerates_failures():
    mesh = FakeMesh([], solid=False, non_manifold=True,
                    crossings=((1, 2),), components=3)
    health = pr._mesh_health(mesh)
    assert health["is_solid"] is False
    assert health["non_manifold"] is True
    assert health["self_intersections"] == 1
    assert health["components"] == 3
    assert health["facets"] == 0

    class Broken(FakeMesh):
        def getSelfIntersections(self):
            raise RuntimeError("nope")

    assert pr._mesh_health(Broken([]))["self_intersections"] is None


def _health(solid=True, non_manifold=False, crossings=0, components=1):
    return {"facets": 6, "is_solid": solid, "non_manifold": non_manifold,
            "self_intersections": crossings, "components": components}


def _overhang(area=0.0):
    return {"area": area, "facets": 1 if area else 0, "zmin": 1.0,
            "zmax": 2.0, "angle": 45.0}


def _thickness(minimum=10.0):
    return {"samples": 6, "skipped": 0, "min": minimum, "median": minimum,
            "max": minimum}


def test_verdict_pass_when_healthy():
    verdict, findings = pr._print_verdict(_health(), 100.0, _overhang(0.0),
                                          _thickness(), 0.0, 45.0)
    assert verdict == "pass"
    assert findings == []


def test_verdict_fails_on_broken_mesh():
    verdict, findings = pr._print_verdict(_health(solid=False), 100.0,
                                          None, None, 0.0, 45.0)
    assert verdict == "fail"
    assert any("open" in f for f in findings)

    verdict, findings = pr._print_verdict(_health(non_manifold=True), 100.0,
                                          None, None, 0.0, 45.0)
    assert verdict == "fail"
    assert any("non-manifold" in f for f in findings)

    verdict, findings = pr._print_verdict(_health(crossings=2), 100.0,
                                          None, None, 0.0, 45.0)
    assert verdict == "fail"
    assert any("self-intersects" in f for f in findings)


def test_verdict_warns_on_caveats():
    verdict, findings = pr._print_verdict(_health(components=2), 0.0,
                                          _overhang(12.0), None, 0.0, 45.0)
    assert verdict == "warn"
    assert len(findings) == 3


def test_verdict_fails_on_thin_walls():
    verdict, findings = pr._print_verdict(
        _health(), 100.0, None, _thickness(0.5), 1.0, 45.0)
    assert verdict == "fail"
    assert any("0.500 mm" in f for f in findings)


def test_verdict_ignores_wall_checks_without_a_minimum():
    verdict, _ = pr._print_verdict(_health(), 100.0, None, _thickness(0.5),
                                   0.0, 45.0)
    assert verdict == "pass"


def test_wall_thickness_samples_the_box(freeCAD_stub):
    result = pr._wall_thickness(FakeShape(), box_mesh(), 120)
    assert result is not None
    assert result["samples"] == 6
    assert result["skipped"] == 0
    for key in ("min", "median", "max"):
        assert result[key] == pytest.approx(10.0, abs=1e-3)


def test_wall_thickness_returns_none_when_nothing_is_inside(freeCAD_stub):
    shape = FakeShape(inside=lambda p: False)
    assert pr._wall_thickness(shape, box_mesh(), 120) is None


def test_wall_thickness_grows_the_inward_offset(freeCAD_stub):
    # The facet centroid sits 0.005 outside the true surface: only the
    # largest adaptive offset finds an inside start point.
    shape = FakeShape(inside=lambda p: 0.006 <= p[2] <= 1.0)
    facet = FakeFacet([(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0)],
                      (0, 0, -1), 1.0)
    result = pr._wall_thickness(shape, FakeMesh([facet]), 120)
    assert result is not None
    assert result["samples"] == 1
    assert result["min"] == pytest.approx(0.99, abs=1e-3)


def test_wire_polygon_dedupes_and_closes():
    edges = [
        FakeEdge([(0, 0, 0), (10, 0, 0)]),
        FakeEdge([(10, 0, 0), (10, 10, 0)]),
        FakeEdge([(10, 10, 0), (0, 10, 0)]),
        FakeEdge([(0, 10, 0), (0, 0, 0)]),
    ]
    polygon = pr._wire_polygon(FakeWire(edges, 40.0, FakePoint3(0, 0, 0)))
    assert polygon == [(0, 0, 0), (10, 0, 0), (10, 10, 0), (0, 10, 0)]


def test_wire_polygon_walks_mixed_edge_orientations():
    # OrderedEdges can store edges in any order and orientation (a probed
    # box section came back as a mixed list); the chain walk restores the
    # traversal order.
    edges = [
        FakeEdge([(0, 0, 0), (10, 0, 0)]),
        FakeEdge([(10, 10, 0), (10, 0, 0)]),  # stored backwards
        FakeEdge([(0, 10, 0), (10, 10, 0)]),  # stored backwards
    ]
    polygon = pr._wire_polygon(FakeWire(edges, 30.0, FakePoint3(0, 0, 0)))
    assert polygon == [(0, 0, 0), (10, 0, 0), (10, 10, 0), (0, 10, 0)]


def test_wire_polygon_appends_a_disconnected_edge():
    edges = [
        FakeEdge([(0, 0, 0), (10, 0, 0)]),
        FakeEdge([(50, 50, 0), (60, 50, 0)]),  # shares no vertex
    ]
    polygon = pr._wire_polygon(FakeWire(edges, 20.0, FakePoint3(0, 0, 0)))
    assert polygon == [(0, 0, 0), (10, 0, 0), (50, 50, 0), (60, 50, 0)]


def test_wire_polygon_segment_counts():
    line = FakeEdge([(0, 0, 0), (1, 0, 0)], "Part::GeomLine")
    curve = FakeEdge([(0, 0, 0), (1, 0, 0)], "Part::GeomCircle")
    pr._wire_polygon(FakeWire([line, curve], 2.0, FakePoint3(0, 0, 0)))
    assert line.requested == pr._LINE_SEGMENTS
    assert curve.requested == pr._CURVE_SEGMENTS + 1


def test_dxf_text_writes_line_entities():
    polygon = [(0, 0, 0), (10, 0, 0), (10, 10, 0), (0, 10, 0)]
    text = pr._dxf_text([polygon])
    assert "$ACADVER" in text and "AC1014" in text
    assert text.count("0\nLINE\n") == 4  # a closed ring: 4 segments
    assert "SLICE" in text
    assert "10\n0.000000\n20\n0.000000\n30\n0.000000" in text
    assert text.endswith("0\nENDSEC\n0\nEOF\n")


def test_svg_text_flips_y_and_frames():
    polygon = [(0, 0, 0), (10, 0, 0), (10, 10, 0), (0, 10, 0)]
    text = pr._svg_text([polygon])
    assert text.startswith("<svg ")
    assert 'viewBox="0 0 20.000 20.000"' in text
    assert text.count("<polyline ") == 1
    # y-flip: the point with y=10 maps to the top margin (5, 5).
    assert "5.000,5.000" in text
    assert text.endswith("</svg>\n")


# ---------------------------------------------------------------------------
# check_printability flow
# ---------------------------------------------------------------------------

def test_check_printability_passes_a_clean_box(freeCAD_stub, meshpart_stub):
    meshpart_stub(box_mesh())
    doc = FakeDoc([FakeObj("Box", shape=FakeShape())])

    result = pr.check_printability(doc)

    assert result["success"] is True
    assert result["verdict"] == "pass"
    assert result["ok"] is True
    assert result["objects_checked"] == 1
    assert doc.recompute_count == 1
    entry = result["objects"][0]
    assert entry["name"] == "Box"
    assert entry["source"] == "shape"
    assert entry["volume"] == 1000.0
    assert entry["surface_area"] == 600.0
    assert entry["bounding_box"] == [0.0, 0.0, 0.0, 10.0, 10.0, 10.0]
    assert entry["bed_contact_area"] == pytest.approx(100.0)
    assert entry["overhangs"]["area"] == 0.0
    assert entry["wall_thickness"]["min"] == pytest.approx(10.0, abs=1e-3)
    assert entry["verdict"] == "pass"
    assert entry["findings"] == []
    # Deflection scales with the part: a 17.3 mm diagonal floors at 0.05.
    assert meshpart_stub.calls[0]["deflection"] == 0.05


def test_check_printability_uses_an_existing_mesh(freeCAD_stub):
    doc = FakeDoc([FakeObj("Printed", mesh=box_mesh())])
    result = pr.check_printability(doc)
    assert result["verdict"] == "pass"
    entry = result["objects"][0]
    assert entry["source"] == "mesh"
    assert entry["wall_thickness"] is None
    assert entry["volume"] == 1000.0
    assert entry["surface_area"] == 600.0


def test_check_printability_warns_about_overhangs(freeCAD_stub,
                                                  meshpart_stub):
    facet = FakeFacet([(0, 0, 5), (10, 0, 5), (10, 10, 5)], (0, 0, -1), 50.0)
    mesh = FakeMesh(box_mesh().Facets + [facet], 0.0, 10.0,
                    volume=1000.0, area=650.0)
    meshpart_stub(mesh)
    doc = FakeDoc([FakeObj("Cantilever", shape=FakeShape())])

    result = pr.check_printability(doc)

    assert result["verdict"] == "warn"
    entry = result["objects"][0]
    assert entry["verdict"] == "warn"
    assert len(entry["findings"]) == 1
    assert "supports" in entry["findings"][0]


def test_check_printability_fails_an_open_mesh(freeCAD_stub, meshpart_stub):
    meshpart_stub(FakeMesh(box_mesh().Facets, solid=False))
    doc = FakeDoc([FakeObj("Leaky", shape=FakeShape())])

    result = pr.check_printability(doc)

    assert result["verdict"] == "fail"
    assert result["ok"] is False
    assert any("open" in f for f in result["objects"][0]["findings"])


def test_check_printability_fails_thin_walls(freeCAD_stub, meshpart_stub):
    meshpart_stub(box_mesh())
    doc = FakeDoc([FakeObj("Thin", shape=FakeShape())])

    result = pr.check_printability(doc, min_wall_thickness=12.0)

    assert result["verdict"] == "fail"
    assert any("minimum" in f for f in result["objects"][0]["findings"])


@pytest.mark.parametrize("kwargs, message", [
    ({"overhang_angle": 0.0}, "overhang_angle"),
    ({"overhang_angle": 90.0}, "overhang_angle"),
    ({"overhang_angle": True}, "overhang_angle"),
    ({"overhang_angle": "45"}, "overhang_angle"),
    ({"min_wall_thickness": -1.0}, "min_wall_thickness"),
    ({"min_wall_thickness": True}, "min_wall_thickness"),
    ({"max_thickness_samples": 0}, "max_thickness_samples"),
    ({"max_thickness_samples": 1.5}, "max_thickness_samples"),
])
def test_check_printability_validates_parameters(kwargs, message):
    with pytest.raises(ValueError, match=message):
        pr.check_printability(FakeDoc([]), **kwargs)


def test_check_printability_requires_geometry_objects():
    doc = FakeDoc([FakeObj("Note")])
    with pytest.raises(ValueError, match="no objects with a shape or mesh"):
        pr.check_printability(doc)
    with pytest.raises(ValueError, match="not found"):
        pr.check_printability(doc, object_names=["Ghost"])
    with pytest.raises(ValueError, match="neither a Shape nor a Mesh"):
        pr.check_printability(doc, object_names=["Note"])
    with pytest.raises(ValueError, match="non-empty list"):
        pr.check_printability(doc, object_names=[])


def test_check_printability_caps_the_object_count():
    objects = [FakeObj(f"Obj{i}", shape=FakeShape()) for i in range(21)]
    with pytest.raises(ValueError, match="at most 20"):
        pr.check_printability(FakeDoc(objects))


def test_check_printability_reports_object_errors(freeCAD_stub,
                                                  meshpart_stub):
    meshpart_stub(box_mesh())
    doc = FakeDoc([FakeObj("Broken", shape=RaisingShape())])

    result = pr.check_printability(doc)

    assert result["verdict"] == "fail"
    entry = result["objects"][0]
    assert entry["verdict"] == "fail"
    assert "isInside exploded" in entry["error"]
    # The measurements taken before the failure are still reported.
    assert entry["bed_contact_area"] == pytest.approx(100.0)


def test_check_printability_reports_recompute_errors(freeCAD_stub,
                                                     meshpart_stub):
    meshpart_stub(box_mesh())
    doc = FakeDoc([FakeObj("Box", shape=FakeShape())],
                  recompute_error=RuntimeError("recompute exploded"))

    result = pr.check_printability(doc)

    assert result["recompute_errors"]
    assert result["ok"] is False
    assert result["verdict"] == "pass"  # the geometry is still analysed
    assert doc.recompute_count == 0


def test_check_printability_selects_named_objects(freeCAD_stub,
                                                  meshpart_stub):
    meshpart_stub(box_mesh())
    doc = FakeDoc([FakeObj("A", shape=FakeShape()),
                   FakeObj("B", shape=FakeShape())])
    result = pr.check_printability(doc, object_names=["B"])
    assert [entry["name"] for entry in result["objects"]] == ["B"]


# ---------------------------------------------------------------------------
# slice_model flow
# ---------------------------------------------------------------------------

def test_slice_model_writes_dxf(freeCAD_stub, part_stub, drawings_stub):
    outer = square_wire(5.0)
    inner = square_wire(5.0, inset=3.0)
    part_stub([(outer, 0.0, 10.0, 100.0), (inner, 3.0, 7.0, 16.0)])
    doc = FakeDoc([FakeObj("Part", shape=FakeShape(slice_result=[outer, inner]))])

    result = pr.slice_model(doc, "Part", 5.0, "dxf", "section.dxf")

    assert result["success"] is True
    assert result["mutation_outcome"] == "completed"
    assert result["format"] == "dxf"
    assert result["object"] == "Part"
    assert result["height"] == 5.0
    assert result["wires"] == 2
    # Even-odd nesting: the hole subtracts from the outline.
    assert result["area"] == pytest.approx(84.0)
    assert result["perimeter"] == pytest.approx(56.0)
    assert result["path"].endswith("section.dxf")
    content = Path(result["path"]).read_text(encoding="ascii")
    assert result["size"] == len(content.encode("ascii"))
    assert content.count("0\nLINE\n") == 8  # two 4-segment rings
    assert "AC1014" in content and "SLICE" in content
    assert drawings_stub == [("section.dxf", doc, ".dxf")]


def test_slice_model_writes_svg(freeCAD_stub, part_stub, drawings_stub):
    outer = square_wire(5.0)
    inner = square_wire(5.0, inset=3.0)
    part_stub([(outer, 0.0, 10.0, 100.0), (inner, 3.0, 7.0, 16.0)])
    doc = FakeDoc([FakeObj("Part", shape=FakeShape(slice_result=[outer, inner]))])

    result = pr.slice_model(doc, "Part", 5.0, "svg", None)

    assert result["format"] == "svg"
    assert result["path"].endswith(".svg")
    content = Path(result["path"]).read_text(encoding="ascii")
    assert content.startswith("<svg ")
    assert content.count("<polyline ") == 2
    assert result["area"] == pytest.approx(84.0)
    assert drawings_stub == [(None, doc, ".svg")]


def test_slice_model_validates_inputs():
    doc = FakeDoc([FakeObj("Part", shape=FakeShape())])
    with pytest.raises(ValueError, match="Unsupported format"):
        pr.slice_model(doc, "Part", 5.0, "pdf")
    with pytest.raises(ValueError, match="height must be a number"):
        pr.slice_model(doc, "Part", "5")
    with pytest.raises(ValueError, match="not found"):
        pr.slice_model(doc, "Ghost", 5.0)
    with pytest.raises(ValueError, match="no Shape"):
        pr.slice_model(FakeDoc([FakeObj("Note")]), "Note", 5.0)


def test_slice_model_requires_a_real_cut(freeCAD_stub):
    doc = FakeDoc([FakeObj("Part", shape=FakeShape(slice_result=[]))])
    with pytest.raises(ValueError, match="does not cut"):
        pr.slice_model(doc, "Part", 5.0)

    degenerate = FakeWire([FakeEdge([(0, 0, 5)])], 0.0, FakePoint3(0, 0, 5))
    doc2 = FakeDoc([FakeObj("Part",
                            shape=FakeShape(slice_result=[degenerate]))])
    with pytest.raises(ValueError, match="no usable geometry"):
        pr.slice_model(doc2, "Part", 5.0)