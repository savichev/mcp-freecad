"""Unit tests for the protocol-23 mesh check/repair helper (FreeCAD stubbed).

mesh_repair.py is pure Python -- it only calls methods on the mesh objects
handed to it -- so these tests run against fakes without FreeCAD.
"""

import sys
from pathlib import Path

import pytest

ADDON_DIR = Path(__file__).resolve().parents[1] / "addon" / "FreeCADMCP"
if str(ADDON_DIR) not in sys.path:
    sys.path.insert(0, str(ADDON_DIR))

from rpc_server.mesh_repair import check_mesh, repair_mesh  # noqa: E402


class FakeBBox:
    def __init__(self, value: float = -1.0) -> None:
        self.XMin = self.YMin = self.ZMin = value
        self.XMax = self.YMax = self.ZMax = -value


class FakeMesh:
    """A Mesh.Mesh stand-in with recordable repair calls."""

    def __init__(self, points: int = 8, facets: int = 12, solid: bool = True,
                 non_manifold: bool = False, self_intersections=(),
                 components: int = 1, volume: float = 1000.0,
                 hole_edges: int = 0, copy_error=None) -> None:
        self.CountPoints = points
        self.CountFacets = facets
        self.Volume = volume
        self.BoundBox = FakeBBox()
        self._solid = solid
        self._non_manifold = non_manifold
        self._self_intersections = list(self_intersections)
        self._components = components
        self._hole_edges = hole_edges
        self._copy_error = copy_error
        self.calls: list[str] = []

    def isSolid(self) -> bool:
        return self._solid

    def hasNonManifolds(self) -> bool:
        return self._non_manifold

    def hasSelfIntersections(self) -> bool:
        return bool(self._self_intersections)

    def getSelfIntersections(self):
        return list(self._self_intersections)

    def countComponents(self) -> int:
        return self._components

    def copy(self) -> "FakeMesh":
        if self._copy_error is not None:
            raise self._copy_error
        clone = FakeMesh(points=self.CountPoints, facets=self.CountFacets,
                         solid=self._solid, non_manifold=self._non_manifold,
                         self_intersections=self._self_intersections,
                         components=self._components, volume=self.Volume)
        clone._hole_edges = self._hole_edges
        return clone

    def removeInvalidPoints(self) -> None:
        self.calls.append("removeInvalidPoints")

    def removeDuplicatedPoints(self) -> None:
        self.calls.append("removeDuplicatedPoints")

    def removeDuplicatedFacets(self) -> None:
        self.calls.append("removeDuplicatedFacets")

    def fixIndices(self) -> None:
        self.calls.append("fixIndices")

    def rebuildNeighbourHood(self) -> None:
        self.calls.append("rebuildNeighbourHood")

    def fixDegenerations(self) -> None:
        self.calls.append("fixDegenerations")

    def removeNonManifolds(self) -> None:
        self.calls.append("removeNonManifolds")
        self._non_manifold = False

    def fillupHoles(self, max_edges: int) -> None:
        self.calls.append(f"fillupHoles({max_edges})")
        if self._hole_edges and max_edges >= self._hole_edges:
            self._solid = True
            self._hole_edges = 0


class FakeObj:
    def __init__(self, name: str = "Mesh", mesh=None,
                 type_id: str = "Mesh::Feature") -> None:
        self.Name = name
        self.TypeId = type_id
        self.Mesh = mesh


class FakeDoc:
    def __init__(self, objects=None, recompute_error=None) -> None:
        self.Name = "Doc"
        self.Objects = list(objects or [])
        self.UndoMode = 0
        self.events: list[tuple] = []
        self._recompute_error = recompute_error

    def getObject(self, name: str):
        return next((obj for obj in self.Objects if obj.Name == name), None)

    def recompute(self) -> int:
        if self._recompute_error is not None:
            raise self._recompute_error
        self.events.append(("recompute",))
        return 0

    def openTransaction(self, label: str) -> None:
        self.events.append(("open", label))

    def commitTransaction(self) -> None:
        self.events.append(("commit",))

    def abortTransaction(self) -> None:
        self.events.append(("abort",))


def _mesh_doc(mesh, name: str = "Mesh", recompute_error=None) -> FakeDoc:
    return FakeDoc([FakeObj(name=name, mesh=mesh)],
                   recompute_error=recompute_error)


# --- check_mesh -----------------------------------------------------------


def test_check_reports_healthy_mesh() -> None:
    res = check_mesh(_mesh_doc(FakeMesh()))
    assert res["success"] is True
    assert res["ok"] is True
    assert res["objects_checked"] == 1
    entry = res["objects"][0]
    assert entry["issues"] == []
    assert entry["is_solid"] is True
    assert entry["facets"] == 12


def test_check_flags_open_mesh() -> None:
    res = check_mesh(_mesh_doc(FakeMesh(solid=False)))
    assert res["ok"] is False
    assert res["objects"][0]["issues"] == ["open"]


def test_check_flags_non_manifold_and_self_intersections() -> None:
    pairs = [(index, index + 1) for index in range(7)]
    res = check_mesh(_mesh_doc(FakeMesh(non_manifold=True,
                                        self_intersections=pairs)))
    entry = res["objects"][0]
    assert entry["issues"] == ["non_manifold", "self_intersections"]
    assert entry["self_intersections"] == 7
    # The exact count survives while the samples stay capped.
    assert len(entry["self_intersection_samples"]) == 5
    assert entry["self_intersection_samples"][0] == [0, 1]


def test_components_are_reported_but_not_a_defect() -> None:
    res = check_mesh(_mesh_doc(FakeMesh(components=3)))
    assert res["ok"] is True
    assert res["objects"][0]["components"] == 3


def test_check_selects_a_single_mesh() -> None:
    doc = FakeDoc([FakeObj(name="A", mesh=FakeMesh()),
                   FakeObj(name="B", mesh=FakeMesh(solid=False))])
    res = check_mesh(doc, mesh_name="B")
    assert res["objects_checked"] == 1
    assert res["objects"][0]["name"] == "B"


def test_check_rejects_unknown_or_non_mesh_names() -> None:
    doc = FakeDoc([FakeObj(name="Box", type_id="Part::Box", mesh=None)])
    with pytest.raises(ValueError, match="not found"):
        check_mesh(doc, mesh_name="Ghost")
    with pytest.raises(ValueError, match="not found"):
        check_mesh(doc, mesh_name="Box")


def test_check_reports_objects_without_mesh() -> None:
    res = check_mesh(FakeDoc([FakeObj(name="Empty", mesh=None)]))
    assert res["ok"] is False
    entry = res["objects"][0]
    assert entry["ok"] is False
    assert entry["error"] == "object carries no mesh"


def test_check_reports_stats_errors_per_object() -> None:
    class Hostile(FakeMesh):
        def countComponents(self) -> int:
            raise RuntimeError("bad")

    res = check_mesh(_mesh_doc(Hostile()))
    assert res["ok"] is False
    entry = res["objects"][0]
    assert entry["ok"] is False
    assert "bad" in entry["error"]


def test_check_tolerates_self_intersection_listing_errors() -> None:
    class Hostile(FakeMesh):
        def getSelfIntersections(self):
            raise RuntimeError("nope")

    res = check_mesh(_mesh_doc(Hostile()))
    assert res["ok"] is True
    assert res["objects"][0]["self_intersections"] == 0


def test_check_records_recompute_errors_but_still_checks() -> None:
    doc = _mesh_doc(FakeMesh(), recompute_error=RuntimeError("boom"))
    res = check_mesh(doc)
    assert res["ok"] is False
    assert res["recompute_errors"] == ["recompute: RuntimeError: boom"]
    assert res["objects"][0]["ok"] is True


def test_check_empty_document_is_ok() -> None:
    res = check_mesh(FakeDoc([]))
    assert res["ok"] is True
    assert res["objects_checked"] == 0


# --- repair_mesh ----------------------------------------------------------


def test_repair_healthy_mesh_runs_structural_cleanup_only() -> None:
    mesh = FakeMesh()
    doc = _mesh_doc(mesh)
    res = repair_mesh(doc)
    assert res["success"] is True
    assert res["fixed"] is True
    assert res["objects_repaired"] == 1
    entry = res["meshes"][0]
    assert entry["applied"] == ["structural_cleanup"]
    assert entry["issues_before"] == []
    assert entry["issues_after"] == []
    assert entry["before"]["facets"] == entry["after"]["facets"]
    # The original mesh is untouched; the repaired copy replaced it.
    assert mesh.calls == []
    assert doc.Objects[0].Mesh is not mesh


def test_repair_fills_open_mesh_holes() -> None:
    mesh = FakeMesh(solid=False, hole_edges=3)
    doc = _mesh_doc(mesh)
    res = repair_mesh(doc)
    entry = res["meshes"][0]
    assert entry["fixed"] is True
    assert "fillupHoles" in entry["applied"]
    assert doc.Objects[0].Mesh._solid is True


def test_repair_honors_the_hole_edge_threshold() -> None:
    doc = _mesh_doc(FakeMesh(solid=False, hole_edges=10))
    res = repair_mesh(doc, max_hole_edges=4)
    entry = res["meshes"][0]
    assert entry["fixed"] is False
    assert entry["issues_after"] == ["open"]


def test_repair_removes_non_manifold_facets() -> None:
    doc = _mesh_doc(FakeMesh(non_manifold=True))
    res = repair_mesh(doc)
    entry = res["meshes"][0]
    assert "removeNonManifolds" in entry["applied"]
    assert entry["issues_after"] == []
    assert entry["fixed"] is True


def test_repair_reports_self_intersections_without_fixing() -> None:
    doc = _mesh_doc(FakeMesh(self_intersections=[(0, 1)]))
    res = repair_mesh(doc)
    assert res["fixed"] is False
    entry = res["meshes"][0]
    assert entry["issues_after"] == ["self_intersections"]


def test_repair_rejects_invalid_hole_thresholds() -> None:
    doc = _mesh_doc(FakeMesh())
    for bad in (0, -1, "x", 1.5, True):
        with pytest.raises(ValueError, match="positive integer"):
            repair_mesh(doc, max_hole_edges=bad)


def test_repair_rejects_unknown_mesh_names() -> None:
    doc = _mesh_doc(FakeMesh())
    with pytest.raises(ValueError, match="not found"):
        repair_mesh(doc, mesh_name="Ghost")


def test_repair_isolates_per_object_errors() -> None:
    broken = FakeMesh(copy_error=RuntimeError("copy failed"))
    doc = FakeDoc([FakeObj(name="Broken", mesh=broken),
                   FakeObj(name="Good", mesh=FakeMesh())])
    res = repair_mesh(doc)
    assert res["objects_repaired"] == 2
    assert res["fixed"] is False
    broken_entry, good_entry = res["meshes"]
    assert broken_entry["fixed"] is False
    assert "copy failed" in broken_entry["error"]
    assert good_entry["fixed"] is True


def test_repair_reports_objects_without_mesh() -> None:
    res = repair_mesh(FakeDoc([FakeObj(name="Empty", mesh=None)]))
    entry = res["meshes"][0]
    assert entry["fixed"] is False
    assert entry["error"] == "object carries no mesh"


def test_repair_runs_one_transaction() -> None:
    doc = _mesh_doc(FakeMesh())
    repair_mesh(doc)
    assert doc.events == [("open", "Repair meshes"), ("recompute",), ("commit",)]
    # The undo mode is restored after the transaction.
    assert doc.UndoMode == 0