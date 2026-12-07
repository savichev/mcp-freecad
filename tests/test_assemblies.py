"""Unit tests for the addon assembly module (placement parsers + build).

``build_placement`` is tested against a faithful FreeCAD stub (Rotation stores
its angle in radians, like the real API). The full create_assembly /
create_link / set_placement flows run in the native headless scenario.
"""

import importlib.util
import math
from pathlib import Path
import sys
import types

import pytest


ASSEMBLIES_PATH = (
    Path(__file__).resolve().parents[1]
    / "addon" / "FreeCADMCP" / "rpc_server" / "assemblies.py"
)


def load_assemblies():
    spec = importlib.util.spec_from_file_location("_assemblies_test", ASSEMBLIES_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class V:
    """Stand-in for FreeCAD.Vector (accepts a copy constructor too)."""

    def __init__(self, *args):
        if len(args) == 1 and isinstance(args[0], V):
            self.x, self.y, self.z = args[0].x, args[0].y, args[0].z
        elif len(args) == 3:
            self.x, self.y, self.z = float(args[0]), float(args[1]), float(args[2])
        else:
            raise TypeError(f"V expects 1 Vector or 3 numbers, got {args!r}")

    def __eq__(self, other):
        return isinstance(other, V) and (self.x, self.y, self.z) == (other.x, other.y, other.z)


class Rot:
    """Stand-in for FreeCAD.Rotation; axis-angle stores radians like the real API.

    Supports the copy constructor ``Rot(other_rot)`` that build_placement uses
    to preserve an existing rotation.
    """

    def __init__(self, axis=None, angle=None):
        if isinstance(axis, Rot):  # copy constructor
            self.Axis = V(axis.Axis)
            self.Angle = axis.Angle
        elif axis is None:
            self.Axis = V(0, 0, 1)
            self.Angle = 0.0
        else:
            self.Axis = axis if isinstance(axis, V) else V(*axis)
            self.Angle = math.radians(float(angle))


class Plc:
    def __init__(self, base=None, rot=None):
        self.Base = base if base is not None else V(0, 0, 0)
        self.Rotation = rot if rot is not None else Rot()


@pytest.fixture
def freecad_stub(monkeypatch):
    stub = types.SimpleNamespace(Vector=V, Rotation=Rot, Placement=Plc)
    monkeypatch.setitem(sys.modules, "FreeCAD", stub)
    return stub


@pytest.fixture
def assemblies():
    return load_assemblies()


# ---- parse_position ----
def test_parse_position_forms(assemblies):
    assert assemblies.parse_position([1, 2, 3]) == (1.0, 2.0, 3.0)
    assert assemblies.parse_position([1, 2]) == (1.0, 2.0, 0.0)
    assert assemblies.parse_position({"x": 1, "y": 2, "z": 3}) == (1.0, 2.0, 3.0)


def test_parse_position_none(assemblies):
    assert assemblies.parse_position(None) is None


def test_parse_position_rejects_bad(assemblies):
    for bad in ("x", [1], {"x": 1, "w": 2}):
        with pytest.raises(ValueError):
            assemblies.parse_position(bad)


# ---- parse_rotation ----
def test_parse_rotation_valid(assemblies):
    assert assemblies.parse_rotation({"axis": [0, 0, 1], "angle": 45}) == ((0.0, 0.0, 1.0), 45.0)


def test_parse_rotation_none(assemblies):
    assert assemblies.parse_rotation(None) is None


def test_parse_rotation_rejects_zero_axis(assemblies):
    with pytest.raises(ValueError, match="zero vector"):
        assemblies.parse_rotation({"axis": [0, 0, 0], "angle": 45})


def test_parse_rotation_rejects_missing_angle(assemblies):
    with pytest.raises(ValueError, match="degrees"):
        assemblies.parse_rotation({"axis": [0, 0, 1]})


def test_parse_rotation_rejects_extra_keys(assemblies):
    with pytest.raises(ValueError, match="only contain"):
        assemblies.parse_rotation({"axis": [0, 0, 1], "angle": 1, "yaw": 2})


def test_parse_rotation_rejects_non_dict(assemblies):
    with pytest.raises(ValueError, match="must be an object"):
        assemblies.parse_rotation([0, 0, 1, 45])


# ---- build_placement ----
def test_build_placement_identity_by_default(assemblies, freecad_stub):
    placement = assemblies.build_placement()
    assert (placement.Base.x, placement.Base.y, placement.Base.z) == (0.0, 0.0, 0.0)
    assert placement.Rotation.Angle == 0.0


def test_build_placement_position(assemblies, freecad_stub):
    placement = assemblies.build_placement(position=(5, 6, 7))
    assert (placement.Base.x, placement.Base.y, placement.Base.z) == (5.0, 6.0, 7.0)


def test_build_placement_rotation_stores_radians(assemblies, freecad_stub):
    placement = assemblies.build_placement(rotation=((0, 0, 1), 90))
    assert placement.Rotation.Angle == pytest.approx(math.radians(90))
    assert (placement.Rotation.Axis.x, placement.Rotation.Axis.y, placement.Rotation.Axis.z) == (0.0, 0.0, 1.0)


def test_build_placement_keeps_current_for_unspecified(assemblies, freecad_stub):
    current = Plc(base=V(1, 2, 3), rot=Rot(V(0, 0, 1), 30))
    # Only rotation given: base must fall back to the current one.
    placement = assemblies.build_placement(rotation=((0, 0, 1), 90), current=current)
    assert (placement.Base.x, placement.Base.y, placement.Base.z) == (1.0, 2.0, 3.0)
    assert placement.Rotation.Angle == pytest.approx(math.radians(90))
    # Only position given: rotation must fall back to the current one.
    placement = assemblies.build_placement(position=(9, 9, 9), current=current)
    assert (placement.Base.x, placement.Base.y, placement.Base.z) == (9.0, 9.0, 9.0)
    assert placement.Rotation.Angle == pytest.approx(math.radians(30))


def test_build_placement_overrides_current(assemblies, freecad_stub):
    current = Plc(base=V(1, 2, 3), rot=Rot(V(0, 0, 1), 30))
    placement = assemblies.build_placement(position=(4, 5, 6), rotation=((1, 0, 0), 45), current=current)
    assert (placement.Base.x, placement.Base.y, placement.Base.z) == (4.0, 5.0, 6.0)
    assert placement.Rotation.Angle == pytest.approx(math.radians(45))


# ---- _placement_report ----
def test_placement_report(assemblies, freecad_stub):
    # Rot's axis-angle constructor takes degrees (like FreeCAD.Rotation).
    placement = Plc(base=V(1, 2, 3), rot=Rot(V(0, 0, 1), 90))
    report = assemblies._placement_report(placement)
    assert report["base"] == [1.0, 2.0, 3.0]
    assert report["rotation_axis"] == [0.0, 0.0, 1.0]
    assert report["rotation_angle_deg"] == pytest.approx(90.0)