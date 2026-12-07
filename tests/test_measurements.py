"""Unit tests for the addon measurements module (pure logic, no FreeCAD)."""

from pathlib import Path
import importlib.util
import sys
import types

import pytest


MEASUREMENTS_PATH = (
    Path(__file__).resolve().parents[1]
    / "addon" / "FreeCADMCP" / "rpc_server" / "measurements.py"
)


def load_measurements() -> types.ModuleType:
    spec = importlib.util.spec_from_file_location("_measurements_test", MEASUREMENTS_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class FakeVector:
    def __init__(self, x, y, z):
        self.x, self.y, self.z = x, y, z


class FakeBoundBox:
    XMin, XMax = 0.0, 40.0
    YMin, YMax = 0.0, 20.0
    ZMin, ZMax = 0.0, 10.0
    XLength, YLength, ZLength = 40.0, 20.0, 10.0


class FakeMatrix:
    # Row-major 4x4 like Base.Matrix.A; the 3x3 part must come through.
    A = (1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0, 9.0, 10.0, 11.0, 12.0,
         13.0, 14.0, 15.0, 16.0)


class FakeShape:
    Volume = 8000.0
    Area = 2800.0
    CenterOfMass = FakeVector(20, 10, 5)
    BoundBox = FakeBoundBox()
    MatrixOfInertia = FakeMatrix()
    Solids = [object()]
    Faces = [object()] * 6
    Edges = [object()] * 12
    Vertexes = [object()] * 8

    def isValid(self):
        return True

    def isClosed(self):
        return True


def test_shape_report_captures_every_field() -> None:
    measurements = load_measurements()
    report = measurements.shape_report(FakeShape())
    assert report["Volume"] == 8000.0
    assert report["Area"] == 2800.0
    assert report["CenterOfMass"] == {"x": 20, "y": 10, "z": 5}
    assert report["BoundBox"]["XMax"] == 40.0 and report["BoundBox"]["ZLength"] == 10.0
    assert report["Valid"] is True and report["Closed"] is True
    assert report["SolidCount"] == 1 and report["FaceCount"] == 6
    assert report["EdgeCount"] == 12 and report["VertexCount"] == 8
    assert report["MatrixOfInertia"] == [[1.0, 2.0, 3.0], [5.0, 6.0, 7.0], [9.0, 10.0, 11.0]]
    assert "errors" not in report


class BrokenShape:
    Volume = property(lambda self: (_ for _ in ()).throw(RuntimeError("null shape")))
    Area = 1.0
    CenterOfMass = FakeVector(0, 0, 0)
    BoundBox = FakeBoundBox()
    MatrixOfInertia = FakeMatrix()
    Solids = []
    Faces = []
    Edges = []
    Vertexes = []

    def isValid(self):
        return False

    def isClosed(self):
        return False


def test_shape_report_degrades_per_field() -> None:
    measurements = load_measurements()
    report = measurements.shape_report(BrokenShape())
    assert "Volume" not in report
    assert report["errors"] and "Volume" in report["errors"][0]
    assert report["Area"] == 1.0  # the remaining fields still report


class InterferingPair:
    def __init__(self, volume):
        self._volume = volume

    def common(self, other):
        return types.SimpleNamespace(Volume=self._volume)

    def distToShape(self, other):
        return (0.0, None)


def test_interference_pairs_reports_overlaps_with_distance() -> None:
    measurements = load_measurements()
    findings = measurements.interference_pairs([
        ("A", InterferingPair(12.5)),
        ("B", InterferingPair(0.0)),
        ("C", InterferingPair(0.0)),
    ])
    # A overlaps both B and C; B-C do not overlap.
    assert len(findings) == 2
    assert findings[0]["objects"] == ["A", "B"]
    assert findings[0]["common_volume"] == 12.5
    assert findings[0]["distance"] == 0.0
    assert findings[1]["objects"] == ["A", "C"]


def test_interference_pairs_records_errors_per_pair() -> None:
    measurements = load_measurements()

    class Exploding:
        def common(self, other):
            raise RuntimeError("boolean failed")

    findings = measurements.interference_pairs([("A", Exploding()), ("B", FakeShape())])
    assert findings == [{"objects": ["A", "B"], "error": "boolean failed"}]