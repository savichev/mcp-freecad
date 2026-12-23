"""Unit tests for the protocol-27 export validation helper (FreeCAD stubbed).

The round-trip itself is exercised natively; these tests stub the export
and import steps so the selection, verdict and cleanup logic runs against
fabricated re-imported geometry.
"""

import os
import sys
import types
from pathlib import Path

import pytest

ADDON_DIR = Path(__file__).resolve().parents[1] / "addon" / "FreeCADMCP"
if str(ADDON_DIR) not in sys.path:
    sys.path.insert(0, str(ADDON_DIR))

from rpc_server import export_validate  # noqa: E402

_FORMAT_EXTENSIONS = {"step": ".step", "stp": ".step", "brep": ".brep",
                      "stl": ".stl", "obj": ".obj", "3mf": ".3mf"}


class FakeBoundBox:
    def __init__(self, xmin=0.0, ymin=0.0, zmin=0.0,
                 xmax=10.0, ymax=10.0, zmax=10.0):
        self.XMin, self.YMin, self.ZMin = xmin, ymin, zmin
        self.XMax, self.YMax, self.ZMax = xmax, ymax, zmax


class FakeShape:
    def __init__(self, volume=1000.0, solids=1, bbox=None, valid=True):
        self.Volume = volume
        self.Solids = [object()] * solids
        self.BoundBox = bbox if bbox is not None else FakeBoundBox()
        self._valid = valid

    def isValid(self) -> bool:
        return self._valid


class FakeMesh:
    def __init__(self, volume=1000.0):
        self.Volume = volume


class FakeShapeObj:
    TypeId = "Part::Feature"

    def __init__(self, name, shape):
        self.Name = name
        self.Shape = shape
        self.Mesh = None


class FakeMeshObj:
    TypeId = "Mesh::Feature"

    def __init__(self, name, mesh):
        self.Name = name
        self.Shape = None
        self.Mesh = mesh


class FakeScratch:
    def __init__(self, name):
        self.Name = name
        self.Objects = []

    def recompute(self):
        return 0


class FakeDoc:
    def __init__(self, objects):
        self.Name = "Doc"
        self.Objects = list(objects)

    def getObject(self, name):
        return next((o for o in self.Objects if o.Name == name), None)


@pytest.fixture
def env(monkeypatch):
    """FreeCAD stub plus fakes for the export and import steps."""
    closed = []
    freecad = types.ModuleType("FreeCAD")
    freecad.newDocument = lambda name: FakeScratch(name)
    freecad.closeDocument = lambda name: closed.append(name)
    monkeypatch.setitem(sys.modules, "FreeCAD", freecad)

    exported = []

    def fake_export(doc, names, path, fmt):
        target = path + _FORMAT_EXTENSIONS[fmt]
        exported.append(target)
        return {"path": target, "success": True}

    monkeypatch.setattr(export_validate, "export_from", fake_export)

    # Per-extension queues of fabricated import results: a list of added
    # objects, or an exception to raise.
    queues: dict[str, list] = {}
    imports = []

    def fake_import(path, scratch):
        imports.append(path)
        ext = os.path.splitext(path)[1]
        item = queues.setdefault(ext, []).pop(0)
        if isinstance(item, Exception):
            raise item
        scratch.Objects.extend(item)
        return list(item)

    monkeypatch.setattr(export_validate, "_import_back", fake_import)

    return types.SimpleNamespace(closed=closed, exported=exported,
                                 imports=imports, queues=queues)


def _step_obj(volume=1000.0, solids=1, bbox=None, valid=True, name="back"):
    return FakeShapeObj(name, FakeShape(volume, solids, bbox, valid))


def test_exact_round_trip_passes(env) -> None:
    doc = FakeDoc([FakeShapeObj("Box", FakeShape(1000.0))])
    env.queues[".step"] = [[_step_obj(1000.0)]]
    env.queues[".stl"] = [[FakeMeshObj("back", FakeMesh(1000.0))]]
    result = export_validate.export_validate(doc)
    assert result["success"] is True
    assert result["ok"] is True
    assert result["objects_checked"] == 1
    assert result["checks_run"] == 2  # step + stl
    assert result["failures"] == []
    for check in result["checks"]:
        assert check["ok"] is True
        assert check["volume_delta_percent"] == 0.0
    step = result["checks"][0]
    assert step["format"] == "step"
    assert step["solids_before"] == step["solids_after"] == 1
    assert step["bbox_match"] is True
    assert step["valid"] is True
    assert len(env.closed) == 1


def test_volume_loss_fails(env) -> None:
    doc = FakeDoc([FakeShapeObj("Box", FakeShape(1000.0))])
    env.queues[".step"] = [[_step_obj(1000.0)]]
    env.queues[".stl"] = [[FakeMeshObj("back", FakeMesh(900.0))]]
    result = export_validate.export_validate(doc)
    assert result["ok"] is False
    stl = [c for c in result["checks"] if c["format"] == "stl"][0]
    assert stl["ok"] is False
    assert stl["volume_delta_percent"] == pytest.approx(10.0)
    assert result["failures"] == [stl]


def test_mesh_default_tolerance_is_five_percent(env) -> None:
    doc = FakeDoc([FakeShapeObj("Box", FakeShape(1000.0))])
    env.queues[".stl"] = [[FakeMeshObj("back", FakeMesh(1040.0))]]
    result = export_validate.export_validate(doc, formats=["stl"])
    assert result["ok"] is True


def test_cad_default_tolerance_is_half_percent(env) -> None:
    doc = FakeDoc([FakeShapeObj("A", FakeShape(1000.0)),
                   FakeShapeObj("B", FakeShape(1000.0))])
    env.queues[".step"] = [[_step_obj(1002.0, name="a")],
                           [_step_obj(1006.0, name="b")]]
    result = export_validate.export_validate(doc, formats=["step"])
    a, b = result["checks"]
    assert a["ok"] is True  # 0.2% <= 0.5%
    assert b["ok"] is False  # 0.6% > 0.5%
    assert a["volume_delta_percent"] == pytest.approx(0.2)
    assert b["volume_delta_percent"] == pytest.approx(0.6)


def test_solid_loss_fails(env) -> None:
    doc = FakeDoc([FakeShapeObj("Box", FakeShape(1000.0))])
    env.queues[".step"] = [[_step_obj(1000.0, solids=0)]]
    result = export_validate.export_validate(doc, formats=["step"])
    check = result["checks"][0]
    assert check["ok"] is False
    assert check["solids_after"] == 0


def test_bbox_mismatch_fails(env) -> None:
    doc = FakeDoc([FakeShapeObj("Box", FakeShape(1000.0))])
    env.queues[".step"] = [[_step_obj(
        1000.0, bbox=FakeBoundBox(0, 0, 0, 5, 5, 5))]]
    result = export_validate.export_validate(doc, formats=["step"])
    check = result["checks"][0]
    assert check["ok"] is False
    assert check["bbox_match"] is False


def test_invalid_shape_fails(env) -> None:
    doc = FakeDoc([FakeShapeObj("Box", FakeShape(1000.0))])
    env.queues[".step"] = [[_step_obj(1000.0, valid=False)]]
    result = export_validate.export_validate(doc, formats=["step"])
    check = result["checks"][0]
    assert check["ok"] is False
    assert check["valid"] is False


def test_import_error_is_reported(env) -> None:
    doc = FakeDoc([FakeShapeObj("Box", FakeShape(1000.0))])
    env.queues[".step"] = [RuntimeError("import boom")]
    result = export_validate.export_validate(doc, formats=["step"])
    check = result["checks"][0]
    assert check["ok"] is False
    assert "import boom" in check["error"]
    assert result["ok"] is False


def test_export_error_is_reported(env, monkeypatch) -> None:
    doc = FakeDoc([FakeShapeObj("Box", FakeShape(1000.0))])

    def broken_export(doc_, names, path, fmt):
        raise ValueError("export boom")

    monkeypatch.setattr(export_validate, "export_from", broken_export)
    result = export_validate.export_validate(doc, formats=["step"])
    check = result["checks"][0]
    assert check["ok"] is False
    assert "export boom" in check["error"]


def test_default_selection_and_applicability(env) -> None:
    doc = FakeDoc([
        FakeShapeObj("Box", FakeShape(1000.0)),
        FakeMeshObj("Mesh", FakeMesh(1000.0)),
        FakeShapeObj("Sheet", None),  # no shape or mesh: not selected
    ])
    env.queues[".step"] = [[_step_obj(1000.0)]]
    env.queues[".stl"] = [[FakeMeshObj("back", FakeMesh(1000.0))],
                          [FakeMeshObj("back2", FakeMesh(1000.0))]]
    result = export_validate.export_validate(doc)
    # Box: step + stl; Mesh: stl only (CAD export needs a shape); Sheet skipped.
    assert result["objects_checked"] == 2
    assert result["checks_run"] == 3
    pairs = [(c["object"], c["format"]) for c in result["checks"]]
    assert pairs == [("Box", "step"), ("Box", "stl"), ("Mesh", "stl")]


def test_objects_selection_and_validation(env) -> None:
    doc = FakeDoc([FakeShapeObj("Box", FakeShape(1000.0)),
                   FakeShapeObj("Sheet", None)])
    with pytest.raises(ValueError, match="Ghost"):
        export_validate.export_validate(doc, objects=["Ghost"])
    with pytest.raises(ValueError, match="neither a Shape nor a Mesh"):
        export_validate.export_validate(doc, objects=["Sheet"])


def test_object_cap(env) -> None:
    doc = FakeDoc([FakeShapeObj(f"Box{i}", FakeShape(1000.0))
                   for i in range(21)])
    with pytest.raises(ValueError, match="at most 20"):
        export_validate.export_validate(doc)


def test_format_validation(env) -> None:
    doc = FakeDoc([FakeShapeObj("Box", FakeShape(1000.0))])
    with pytest.raises(ValueError, match="non-empty list"):
        export_validate.export_validate(doc, formats=[])
    with pytest.raises(ValueError, match="IGES"):
        export_validate.export_validate(doc, formats=["iges"])
    with pytest.raises(ValueError, match="Unsupported format"):
        export_validate.export_validate(doc, formats=["xyz"])


def test_stp_alias_is_accepted(env) -> None:
    doc = FakeDoc([FakeShapeObj("Box", FakeShape(1000.0))])
    env.queues[".step"] = [[_step_obj(1000.0)]]
    result = export_validate.export_validate(doc, formats=["STP"])
    assert result["checks_run"] == 1
    assert result["checks"][0]["format"] == "stp"


def test_workdir_and_scratch_are_cleaned_up(env) -> None:
    doc = FakeDoc([FakeShapeObj("Box", FakeShape(1000.0))])
    env.queues[".step"] = [[_step_obj(1000.0)]]
    env.queues[".stl"] = [[FakeMeshObj("back", FakeMesh(1000.0))]]
    export_validate.export_validate(doc)
    assert len(env.closed) == 1
    workdirs = {os.path.dirname(p) for p in env.exported}
    assert workdirs
    for workdir in workdirs:
        assert not os.path.exists(workdir)


def test_zero_volume_degenerate_cases(env) -> None:
    # An open-shell shape has zero volume: an exact zero comes back ok, a
    # non-zero deviation fails with an undefined delta.
    doc = FakeDoc([FakeShapeObj("ShellZero", FakeShape(0.0, solids=0)),
                   FakeShapeObj("ShellBad", FakeShape(0.0, solids=0))])
    env.queues[".step"] = [[_step_obj(0.0, solids=0, name="z")],
                           [_step_obj(5.0, solids=0, name="b")]]
    result = export_validate.export_validate(doc, formats=["step"])
    zero, bad = result["checks"]
    assert zero["ok"] is True
    assert zero["volume_delta_percent"] == 0.0
    assert bad["ok"] is False
    assert bad["volume_delta_percent"] is None