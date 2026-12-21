"""Unit tests for the protocol-24 shape healing helper (FreeCAD stubbed).

heal_shape.py is pure Python -- it only calls methods on the shapes handed
to it -- so these tests run against fakes without FreeCAD. The fakes mirror
the probed FreeCAD semantics: ``fix`` mutates the shape in place and returns
a success bool, and closedness is read through the shape's shells.
"""

import sys
from pathlib import Path

import pytest

ADDON_DIR = Path(__file__).resolve().parents[1] / "addon" / "FreeCADMCP"
if str(ADDON_DIR) not in sys.path:
    sys.path.insert(0, str(ADDON_DIR))

from rpc_server.heal_shape import heal_shape  # noqa: E402


class FakeShell:
    def __init__(self, closed: bool = True) -> None:
        self._closed = closed

    def isClosed(self) -> bool:
        return self._closed


class FakeShape:
    """A Part.Shape stand-in with a scripted fix() outcome."""

    def __init__(self, valid: bool = True, closed: bool = True,
                 solids: int = 1, shells: int = 1, faces: int = 6,
                 edges: int = 12, volume: float = 1000.0,
                 area: float = 700.0, fix_overrides=None,
                 copy_error=None) -> None:
        self._valid = valid
        self._closed = closed
        self.Solids = [object()] * solids
        self.Shells = [FakeShell(closed)] * shells
        self.Faces = [object()] * faces
        self.Edges = [object()] * edges
        self.Volume = volume
        self.Area = area
        self._fix_overrides = dict(fix_overrides or {})
        self._copy_error = copy_error

    def isValid(self) -> bool:
        return self._valid

    def isClosed(self) -> bool:
        return self._closed

    def isNull(self) -> bool:
        return False

    def copy(self) -> "FakeShape":
        if self._copy_error is not None:
            raise self._copy_error
        clone = FakeShape(valid=self._valid, closed=self._closed,
                          solids=len(self.Solids), shells=len(self.Shells),
                          faces=len(self.Faces), edges=len(self.Edges),
                          volume=self.Volume, area=self.Area)
        clone._fix_overrides = dict(self._fix_overrides)
        return clone

    def fix(self, working: float, min_tol: float, max_tol: float) -> bool:
        for key, value in self._fix_overrides.items():
            if key == "valid":
                self._valid = value
            elif key == "closed":
                self.Shells = [FakeShell(value) for _ in self.Shells]
            elif key == "faces":
                self.Faces = [object()] * value
            elif key == "volume":
                self.Volume = value
            elif key == "area":
                self.Area = value
        return True


class FakeObj:
    def __init__(self, name: str = "Shape", shape=None,
                 type_id: str = "Part::Feature") -> None:
        self.Name = name
        self.TypeId = type_id
        self.Shape = shape


class FakeDoc:
    def __init__(self, objects=None) -> None:
        self.Name = "Doc"
        self.Objects = list(objects or [])
        self.UndoMode = 0
        self.events: list[tuple] = []

    def getObject(self, name: str):
        return next((obj for obj in self.Objects if obj.Name == name), None)

    def recompute(self) -> int:
        self.events.append(("recompute",))
        return 0

    def openTransaction(self, label: str) -> None:
        self.events.append(("open", label))

    def commitTransaction(self) -> None:
        self.events.append(("commit",))

    def abortTransaction(self) -> None:
        self.events.append(("abort",))


def _shape_doc(shape, name: str = "Shape") -> FakeDoc:
    return FakeDoc([FakeObj(name=name, shape=shape)])


# --- diagnosis -------------------------------------------------------------


def test_heal_healthy_solid_is_untouched() -> None:
    shape = FakeShape()
    doc = _shape_doc(shape)
    res = heal_shape(doc)
    assert res["success"] is True
    assert res["healed"] is True
    assert res["objects_healed"] == 1
    entry = res["shapes"][0]
    assert entry["issues_before"] == []
    assert entry["applied"] == []
    assert entry["rejected"] == []
    assert entry["after"] == entry["before"]
    # Nothing was replaced: the original shape object stays in place.
    assert doc.Objects[0].Shape is shape


def test_open_surface_is_not_a_defect() -> None:
    # A surface model of open shells is legitimate, not a broken solid.
    shape = FakeShape(solids=0, shells=0, closed=False, faces=5,
                      edges=8, volume=0.0, area=200.0)
    res = heal_shape(_shape_doc(shape))
    assert res["healed"] is True
    assert res["shapes"][0]["issues_before"] == []


def test_heal_selects_a_single_shape() -> None:
    doc = FakeDoc([FakeObj(name="A", shape=FakeShape()),
                   FakeObj(name="B", shape=FakeShape(valid=False))])
    res = heal_shape(doc, shape_name="B")
    assert res["objects_healed"] == 1
    assert res["shapes"][0]["name"] == "B"


def test_heal_rejects_unknown_or_non_shape_names() -> None:
    doc = FakeDoc([FakeObj(name="Box", type_id="Part::Box",
                           shape=FakeShape())])
    with pytest.raises(ValueError, match="not found"):
        heal_shape(doc, shape_name="Ghost")
    with pytest.raises(ValueError, match="not found"):
        heal_shape(doc, shape_name="Box")


def test_heal_skips_objects_without_a_shape() -> None:
    doc = FakeDoc([FakeObj(name="Empty", shape=None),
                   FakeObj(name="Real", shape=FakeShape())])
    res = heal_shape(doc)
    assert res["objects_healed"] == 1
    assert res["shapes"][0]["name"] == "Real"


def test_heal_empty_document_is_ok() -> None:
    res = heal_shape(FakeDoc([]))
    assert res["healed"] is True
    assert res["objects_healed"] == 0


# --- guarded repair ---------------------------------------------------------


def test_heal_fixes_an_invalid_solid() -> None:
    shape = FakeShape(valid=False, fix_overrides={"valid": True})
    doc = _shape_doc(shape)
    res = heal_shape(doc)
    entry = res["shapes"][0]
    assert res["healed"] is True
    assert entry["applied"] == ["fix"]
    assert entry["rejected"] == []
    assert entry["issues_after"] == []
    assert entry["after"]["valid"] is True
    # The repaired copy replaced the original.
    assert doc.Objects[0].Shape is not shape


def test_heal_rejects_a_destructive_fix() -> None:
    # The probed collapse: the solid becomes "valid" but loses almost all
    # geometry, so the guard must keep the original.
    shape = FakeShape(valid=False, fix_overrides={
        "valid": True, "faces": 1, "volume": 0.0, "area": 50.0})
    doc = _shape_doc(shape)
    res = heal_shape(doc)
    entry = res["shapes"][0]
    assert res["healed"] is False
    assert entry["applied"] == []
    assert entry["rejected"] == ["fix"]
    assert entry["after"] == entry["before"]
    assert entry["issues_after"] == ["invalid"]
    assert doc.Objects[0].Shape is shape


def test_heal_keeps_a_fix_that_improves_validity_only() -> None:
    # fix restores validity but the shell stays open: the repair is kept and
    # the remaining issue is reported.
    shape = FakeShape(valid=False,
                      fix_overrides={"valid": True, "closed": False})
    doc = _shape_doc(shape)
    res = heal_shape(doc)
    entry = res["shapes"][0]
    assert entry["applied"] == ["fix"]
    assert entry["issues_after"] == ["open_shell"]
    assert entry["healed"] is False
    assert doc.Objects[0].Shape is not shape


def test_heal_reports_open_shell_inside_a_solid() -> None:
    shape = FakeShape(closed=False)
    res = heal_shape(_shape_doc(shape))
    entry = res["shapes"][0]
    assert entry["issues_before"] == ["open_shell"]
    # Nothing safe to do for an open shell: no fix was attempted.
    assert entry["applied"] == []
    assert entry["healed"] is False


def test_heal_isolates_per_object_errors() -> None:
    broken = FakeShape(valid=False, copy_error=RuntimeError("copy failed"))
    doc = FakeDoc([FakeObj(name="Broken", shape=broken),
                   FakeObj(name="Good", shape=FakeShape())])
    res = heal_shape(doc)
    assert res["objects_healed"] == 2
    assert res["healed"] is False
    broken_entry, good_entry = res["shapes"]
    assert broken_entry["healed"] is False
    assert "copy failed" in broken_entry["error"]
    assert good_entry["healed"] is True


def test_heal_runs_one_transaction() -> None:
    doc = _shape_doc(FakeShape())
    heal_shape(doc)
    assert doc.events == [("open", "Heal shapes"), ("recompute",), ("commit",)]
    # The undo mode is restored after the transaction.
    assert doc.UndoMode == 0