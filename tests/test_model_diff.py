"""Unit tests for the protocol-21 model diff helper (FreeCAD stubbed)."""

import sys
from pathlib import Path
from typing import Any

import pytest

ADDON_DIR = Path(__file__).resolve().parents[1] / "addon" / "FreeCADMCP"
if str(ADDON_DIR) not in sys.path:
    sys.path.insert(0, str(ADDON_DIR))

from rpc_server import model_diff  # noqa: E402
from rpc_server.model_diff import diff_models  # noqa: E402


class FakeBBox:
    def __init__(self, dx: float, dy: float, dz: float) -> None:
        self.XMin = self.YMin = self.ZMin = 0.0
        self.XMax, self.YMax, self.ZMax = dx, dy, dz


class FakeShape:
    def __init__(self, volume: float, dx: float, dy: float, dz: float,
                 valid: bool = True) -> None:
        self.Volume = volume
        self.BoundBox = FakeBBox(dx, dy, dz)
        self._valid = valid

    def isValid(self) -> bool:
        return self._valid


class FakeBase:
    def __init__(self, x: float, y: float, z: float) -> None:
        self.x, self.y, self.z = x, y, z


class FakeRotation:
    def __init__(self, q=(0.0, 0.0, 0.0, 1.0)) -> None:
        self.Q = q


class FakePlacement:
    def __init__(self, x: float = 0.0, y: float = 0.0, z: float = 0.0,
                 q=(0.0, 0.0, 0.0, 1.0)) -> None:
        self.Base = FakeBase(x, y, z)
        self.Rotation = FakeRotation(q)


class FakeObj:
    def __init__(self, name: str, type_id: str = "Part::Feature",
                 shape: Any = None, placement: Any = None) -> None:
        self.Name = name
        self.TypeId = type_id
        if shape is not None:
            self.Shape = shape
        if placement is not None:
            self.Placement = placement


class FakeDoc:
    def __init__(self, name: str, objects: list[Any] | None = None,
                 recompute_result: int = 0,
                 recompute_error: BaseException | None = None) -> None:
        self.Name = name
        self.Objects = list(objects or [])
        self._recompute_result = recompute_result
        self._recompute_error = recompute_error
        self.recompute_calls = 0

    def getObject(self, name: str):
        return next((obj for obj in self.Objects if obj.Name == name), None)

    def recompute(self):
        self.recompute_calls += 1
        if self._recompute_error is not None:
            raise self._recompute_error
        return self._recompute_result


def box(name: str, length: float = 10.0, width: float = 5.0,
        height: float = 2.0, **kwargs: Any) -> FakeObj:
    return FakeObj(name, "Part::Feature",
                   FakeShape(length * width * height, length, width, height),
                   **kwargs)


def test_identical_documents() -> None:
    doc = FakeDoc("Cur", [box("Box")])
    ref = FakeDoc("Ref", [box("Box")])
    result = diff_models(doc, ref)
    assert result["success"] is True
    assert result["identical"] is True
    assert result["document"] == "Cur"
    assert result["reference"] == {"kind": "document", "name": "Ref"}
    assert result["summary"] == {"compared": 1, "changed": 0, "added": 0,
                                 "removed": 0, "renamed": 0}
    assert result["objects"][0]["changed"] is False
    assert result["recompute_errors"] == []


def test_volume_change_reports_delta_in_reference_direction() -> None:
    doc = FakeDoc("Cur", [box("Box", 20.0)])
    ref = FakeDoc("Ref", [box("Box", 10.0)])
    result = diff_models(doc, ref)
    entry = result["objects"][0]
    assert result["identical"] is False
    assert entry["changed"] is True
    assert entry["volume_before"] == 100.0
    assert entry["volume_after"] == 200.0
    assert entry["volume_delta"] == 100.0
    assert result["summary"]["changed"] == 1


def test_placement_move_is_reported() -> None:
    doc = FakeDoc("Cur", [box("Box", placement=FakePlacement(x=5.0))])
    ref = FakeDoc("Ref", [box("Box")])
    result = diff_models(doc, ref)
    entry = result["objects"][0]
    assert entry["placement_changed"] is True
    assert entry["volume_delta"] == 0.0
    assert entry["changed"] is True


def test_type_change_is_reported() -> None:
    doc = FakeDoc("Cur", [FakeObj("Box", "Part::Cut")])
    ref = FakeDoc("Ref", [FakeObj("Box", "Part::Feature")])
    result = diff_models(doc, ref)
    entry = result["objects"][0]
    assert entry["type_changed"] is True
    assert entry["type_id_before"] == "Part::Feature"
    assert entry["type_id_after"] == "Part::Cut"
    assert entry["changed"] is True


def test_validity_flip_is_a_change() -> None:
    doc = FakeDoc("Cur", [FakeObj("Box", "Part::Feature",
                                  FakeShape(100.0, 10.0, 5.0, 2.0, valid=False))])
    ref = FakeDoc("Ref", [FakeObj("Box", "Part::Feature",
                                  FakeShape(100.0, 10.0, 5.0, 2.0, valid=True))])
    result = diff_models(doc, ref)
    entry = result["objects"][0]
    assert entry["valid_before"] is True
    assert entry["valid_after"] is False
    assert entry["changed"] is True


def test_added_and_removed_objects() -> None:
    doc = FakeDoc("Cur", [box("Box"), box("New", 30.0)])
    ref = FakeDoc("Ref", [box("Box"), box("Gone", 7.0)])
    result = diff_models(doc, ref)
    assert result["added"] == ["New"]
    assert result["removed"] == ["Gone"]
    assert result["renamed"] == []
    assert result["summary"]["added"] == 1
    assert result["summary"]["removed"] == 1


def test_rename_is_detected_instead_of_add_plus_remove() -> None:
    doc = FakeDoc("Cur", [box("Renamed")])
    ref = FakeDoc("Ref", [box("Original")])
    result = diff_models(doc, ref)
    assert result["added"] == []
    assert result["removed"] == []
    assert result["renamed"] == [{"from": "Original", "to": "Renamed",
                                  "type_id": "Part::Feature"}]
    assert result["identical"] is False
    assert result["summary"]["renamed"] == 1


def test_rename_requires_matching_geometry() -> None:
    doc = FakeDoc("Cur", [box("Renamed", 30.0)])
    ref = FakeDoc("Ref", [box("Original", 10.0)])
    result = diff_models(doc, ref)
    assert result["renamed"] == []
    assert result["added"] == ["Renamed"]
    assert result["removed"] == ["Original"]


def test_rename_requires_matching_type() -> None:
    doc = FakeDoc("Cur", [FakeObj("Renamed", "Part::Cut")])
    ref = FakeDoc("Ref", [FakeObj("Original", "Part::Feature")])
    result = diff_models(doc, ref)
    assert result["renamed"] == []
    assert result["added"] == ["Renamed"]
    assert result["removed"] == ["Original"]


def test_objects_filter_limits_the_comparison() -> None:
    doc = FakeDoc("Cur", [box("Box"), box("Other", 30.0)])
    ref = FakeDoc("Ref", [box("Box"), box("Other", 7.0)])
    result = diff_models(doc, ref, objects=["Box"])
    assert [entry["name"] for entry in result["objects"]] == ["Box"]
    assert result["added"] == [] and result["removed"] == []
    assert result["renamed"] == []
    assert result["summary"]["compared"] == 1


def test_objects_filter_rejects_unknown_names() -> None:
    doc = FakeDoc("Cur", [box("Box")])
    ref = FakeDoc("Ref", [box("Box")])
    with pytest.raises(ValueError, match="not found in either document"):
        diff_models(doc, ref, objects=["Ghost"])


@pytest.mark.parametrize("objects", [[], "Box", [3], [""]])
def test_objects_filter_rejects_bad_input(objects: Any) -> None:
    doc = FakeDoc("Cur", [box("Box")])
    ref = FakeDoc("Ref", [box("Box")])
    with pytest.raises(ValueError):
        diff_models(doc, ref, objects=objects)


def test_same_document_is_rejected() -> None:
    doc = FakeDoc("Same", [box("Box")])
    with pytest.raises(ValueError, match="must differ"):
        diff_models(doc, doc)


def test_same_name_is_rejected() -> None:
    with pytest.raises(ValueError, match="must differ"):
        diff_models(FakeDoc("Same", [box("A")]), FakeDoc("Same", [box("B")]))


def test_recompute_errors_are_reported_but_diff_continues() -> None:
    doc = FakeDoc("Cur", [box("Box")],
                  recompute_error=RuntimeError("solver died"))
    ref = FakeDoc("Ref", [box("Box")])
    result = diff_models(doc, ref)
    assert result["success"] is True
    assert any("Cur recompute" in note and "solver died" in note
               for note in result["recompute_errors"])
    assert result["identical"] is True


def test_shapeless_objects_compare_structurally() -> None:
    doc = FakeDoc("Cur", [FakeObj("Sketch", "Sketcher::SketchObject")])
    ref = FakeDoc("Ref", [FakeObj("Sketch", "Sketcher::SketchObject")])
    result = diff_models(doc, ref)
    assert result["identical"] is True
    entry = result["objects"][0]
    assert entry["volume_before"] is None
    assert entry["volume_after"] is None
    assert entry["volume_delta"] is None


def test_both_documents_are_recomputed_first() -> None:
    doc = FakeDoc("Cur", [box("Box")], recompute_result=2)
    ref = FakeDoc("Ref", [box("Box")], recompute_result=1)
    diff_models(doc, ref)
    assert doc.recompute_calls == 1
    assert ref.recompute_calls == 1


def test_empty_documents_are_identical() -> None:
    result = diff_models(FakeDoc("Cur"), FakeDoc("Ref"))
    assert result["identical"] is True
    assert result["summary"]["compared"] == 0
    assert result["objects"] == []