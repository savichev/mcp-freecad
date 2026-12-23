"""Unit tests for the protocol-25 model audit helper (FreeCAD stubbed).

model_audit.py aggregates the read-only validators; the two complex ones
(inspect_model and validate_drawing) are replaced with canned reports so
these tests focus on the severity mapping and verdict logic, while the mesh
check and the shape diagnosis run for real against the fakes.
"""

import sys
import types
from pathlib import Path

import pytest

ADDON_DIR = Path(__file__).resolve().parents[1] / "addon" / "FreeCADMCP"
if str(ADDON_DIR) not in sys.path:
    sys.path.insert(0, str(ADDON_DIR))

# model_audit imports drawing_validation, which imports rpc_server.drawings
# and FreeCAD at the top level; stub FreeCAD just for the import so these
# tests stay FreeCAD-free.
_missing = object()
_saved = sys.modules.get("FreeCAD", _missing)
sys.modules["FreeCAD"] = types.ModuleType("FreeCAD")
try:
    from rpc_server import model_audit  # noqa: E402
    from rpc_server.model_audit import audit_model  # noqa: E402
finally:
    if _saved is _missing:
        sys.modules.pop("FreeCAD", None)
    else:
        sys.modules["FreeCAD"] = _saved


class FakeShell:
    def __init__(self, closed: bool = True) -> None:
        self._closed = closed

    def isClosed(self) -> bool:
        return self._closed


class FakeShape:
    def __init__(self, valid: bool = True, closed: bool = True,
                 solids: int = 1, faces: int = 6, volume: float = 1000.0,
                 area: float = 700.0) -> None:
        self._valid = valid
        self._closed = closed
        self.Solids = [object()] * solids
        self.Shells = [FakeShell(closed)] * solids
        self.Faces = [object()] * faces
        self.Edges = [object()] * (faces * 2)
        self.Volume = volume
        self.Area = area

    def isValid(self) -> bool:
        return self._valid

    def isClosed(self) -> bool:
        return self._closed

    def isNull(self) -> bool:
        return False


class FakeMesh:
    """A healthy mesh stand-in with the statistics API check_mesh reads."""

    def __init__(self, solid: bool = True, non_manifold: bool = False,
                 self_intersections=()) -> None:
        self.CountPoints = 8
        self.CountFacets = 12
        self.Volume = 1000.0
        self.BoundBox = type("BB", (), {"XMin": -1.0, "YMin": -1.0,
                                        "ZMin": -1.0, "XMax": 1.0,
                                        "YMax": 1.0, "ZMax": 1.0})()
        self._solid = solid
        self._non_manifold = non_manifold
        self._self_intersections = list(self_intersections)

    def isSolid(self) -> bool:
        return self._solid

    def hasNonManifolds(self) -> bool:
        return self._non_manifold

    def hasSelfIntersections(self) -> bool:
        return bool(self._self_intersections)

    def getSelfIntersections(self):
        return list(self._self_intersections)

    def countComponents(self) -> int:
        return 1


class FakeObj:
    def __init__(self, name: str, type_id: str, shape=None, mesh=None) -> None:
        self.Name = name
        self.TypeId = type_id
        self.Shape = shape
        self.Mesh = mesh


class FakeDoc:
    def __init__(self, objects=None, recompute_error=None) -> None:
        self.Name = "Doc"
        self.Objects = list(objects or [])
        self._recompute_error = recompute_error
        self.recompute_calls = 0

    def recompute(self) -> int:
        self.recompute_calls += 1
        if self._recompute_error is not None:
            raise self._recompute_error
        return 0


@pytest.fixture(autouse=True)
def _canned_subchecks(monkeypatch):
    """Replace the two complex sub-checks with clean canned reports."""
    monkeypatch.setattr(
        model_audit, "inspect_model",
        lambda doc: {"success": True, "document": doc.Name,
                     "object_count": len(doc.Objects), "objects": [],
                     "interference": [], "drawing_pages": [],
                     "fem_analyses": []},
    )
    monkeypatch.setattr(
        model_audit, "validate_drawing",
        lambda doc: {"success": True, "document": doc.Name,
                     "pages_checked": 0, "valid": True, "pages": [],
                     "recompute_errors": []},
    )


def _shape_obj(name: str = "Box", **shape_kwargs) -> FakeObj:
    return FakeObj(name, "Part::Feature", shape=FakeShape(**shape_kwargs))


def test_clean_document_passes() -> None:
    doc = FakeDoc([_shape_obj(), FakeObj("Mesh", "Mesh::Feature",
                                         mesh=FakeMesh())])
    res = audit_model(doc)
    assert res["success"] is True
    assert res["verdict"] == "pass"
    assert res["ok"] is True
    assert (res["error_count"], res["warning_count"],
            res["info_count"]) == (0, 0, 0)
    assert res["findings"] == []
    assert res["checks"]["shapes"] == {"checked": 1, "healthy": 1}
    assert res["checks"]["meshes"] == {"checked": 1, "healthy": 1}
    assert res["checks"]["drawings"] == {"checked": 0, "valid": 0}
    assert res["checks"]["model"]["object_count"] == 2


def test_invalid_shape_is_an_error() -> None:
    doc = FakeDoc([_shape_obj(valid=False)])
    res = audit_model(doc)
    assert res["verdict"] == "fail"
    assert res["error_count"] == 1
    finding = res["findings"][0]
    assert finding["severity"] == "error"
    assert finding["check"] == "shape"
    assert finding["object"] == "Box"
    assert "invalid" in finding["message"]


def test_open_shell_is_a_warning() -> None:
    doc = FakeDoc([_shape_obj(closed=False)])
    res = audit_model(doc)
    assert res["verdict"] == "warn"
    assert res["warning_count"] == 1
    assert "open shell" in res["findings"][0]["message"]


def test_open_mesh_is_a_warning_and_defects_are_errors() -> None:
    doc = FakeDoc([FakeObj("OpenMesh", "Mesh::Feature", mesh=FakeMesh(solid=False)),
                   FakeObj("NmMesh", "Mesh::Feature",
                           mesh=FakeMesh(non_manifold=True)),
                   FakeObj("SelfMesh", "Mesh::Feature",
                           mesh=FakeMesh(self_intersections=[(0, 1)]))])
    res = audit_model(doc)
    by_name = {f["object"]: f for f in res["findings"]}
    assert by_name["OpenMesh"]["severity"] == "warning"
    assert by_name["NmMesh"]["severity"] == "error"
    assert by_name["SelfMesh"]["severity"] == "error"
    assert res["verdict"] == "fail"
    assert res["checks"]["meshes"] == {"checked": 3, "healthy": 0}


def test_mesh_object_without_mesh_is_a_warning() -> None:
    doc = FakeDoc([FakeObj("Empty", "Mesh::Feature", mesh=None)])
    res = audit_model(doc)
    assert res["verdict"] == "warn"
    assert res["findings"][0]["severity"] == "warning"
    assert "no mesh" in res["findings"][0]["message"]


def test_interference_pair_is_an_error(monkeypatch) -> None:
    doc = FakeDoc([_shape_obj()])
    monkeypatch.setattr(model_audit, "inspect_model", lambda d: {
        "success": True, "document": d.Name, "object_count": 1,
        "objects": [], "drawing_pages": [], "fem_analyses": [],
        "interference": [{"objects": ["A", "B"], "common_volume": 12.5}]})
    res = audit_model(doc)
    assert res["verdict"] == "fail"
    finding = res["findings"][0]
    assert finding["check"] == "interference"
    assert "12.5" in finding["message"]
    assert res["checks"]["interference"]["interfering_pairs"] == 1


def test_interference_comparison_error_is_a_warning(monkeypatch) -> None:
    doc = FakeDoc([_shape_obj()])
    monkeypatch.setattr(model_audit, "inspect_model", lambda d: {
        "success": True, "document": d.Name, "object_count": 1,
        "objects": [], "drawing_pages": [], "fem_analyses": [],
        "interference": [{"objects": ["A", "B"], "error": "boom"}]})
    res = audit_model(doc)
    assert res["verdict"] == "warn"
    assert res["findings"][0]["severity"] == "warning"


def test_drawing_issue_severities(monkeypatch) -> None:
    doc = FakeDoc([_shape_obj()])
    monkeypatch.setattr(model_audit, "validate_drawing", lambda d: {
        "success": True, "document": d.Name, "pages_checked": 1,
        "valid": False,
        "pages": [{"name": "Page", "width_mm": 420.0, "height_mm": 297.0,
                   "view_count": 1,
                   "issues": [
                       {"kind": "missing_template"},
                       {"kind": "view_off_page", "view": "View"},
                       {"kind": "empty_title_field", "field": "AUTHOR NAME"},
                   ]}],
        "recompute_errors": []})
    res = audit_model(doc)
    assert (res["error_count"], res["warning_count"],
            res["info_count"]) == (1, 1, 1)
    assert res["verdict"] == "fail"
    messages = [f["message"] for f in res["findings"]]
    assert any("no template" in m for m in messages)
    assert any("AUTHOR NAME" in m for m in messages)
    assert res["checks"]["drawings"] == {"checked": 1, "valid": 0}


def test_drawing_recompute_error_is_an_error(monkeypatch) -> None:
    doc = FakeDoc([_shape_obj()])
    monkeypatch.setattr(model_audit, "validate_drawing", lambda d: {
        "success": True, "document": d.Name, "pages_checked": 0,
        "valid": False, "pages": [],
        "recompute_errors": ["recompute: RuntimeError: boom"]})
    res = audit_model(doc)
    assert res["verdict"] == "fail"
    assert res["findings"][0]["check"] == "drawing"


def test_failing_subcheck_is_reported_not_raised(monkeypatch) -> None:
    doc = FakeDoc([_shape_obj()])

    def broken_check(d):
        raise RuntimeError("mesh boom")

    monkeypatch.setattr(model_audit, "check_mesh", broken_check)
    res = audit_model(doc)
    assert res["success"] is True
    assert res["verdict"] == "fail"
    assert any("mesh check failed" in f["message"]
               for f in res["findings"])


def test_recompute_error_is_reported() -> None:
    doc = FakeDoc([_shape_obj()], recompute_error=RuntimeError("boom"))
    res = audit_model(doc)
    assert res["verdict"] == "fail"
    assert any(f["check"] == "model" and "recompute" in f["message"]
               for f in res["findings"])


def test_shape_diagnosis_failure_is_a_warning() -> None:
    # A shape whose isValid raises makes the diagnosis fail; the audit
    # reports it as a warning and keeps going.
    class Hostile(FakeShape):
        def isValid(self) -> bool:
            raise RuntimeError("broken BRep query")

    doc = FakeDoc([FakeObj("Box", "Part::Feature", shape=Hostile())])
    res = audit_model(doc)
    assert res["verdict"] == "warn"
    assert res["findings"][0]["severity"] == "warning"
    assert "diagnosis failed" in res["findings"][0]["message"]


def test_empty_document_passes() -> None:
    res = audit_model(FakeDoc([]))
    assert res["verdict"] == "pass"
    assert res["checks"]["shapes"] == {"checked": 0, "healthy": 0}