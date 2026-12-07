"""Unit tests for the addon Sketcher sketch module (pure spec validators).

The full ``create_sketch`` flow is exercised by the native headless scenario;
here we cover the declarative-spec parsing that runs before any FreeCAD call.
"""

import importlib.util
import math
from pathlib import Path

import pytest


SKETCHES_PATH = (
    Path(__file__).resolve().parents[1]
    / "addon" / "FreeCADMCP" / "rpc_server" / "sketches.py"
)


def load_sketches():
    spec = importlib.util.spec_from_file_location("_sketches_test", SKETCHES_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def sketches():
    return load_sketches()


# ---- _point ----
@pytest.mark.parametrize("value,expected", [
    ([1, 2], (1.0, 2.0, 0.0)),
    ([1.5, 2.5, 3.5], (1.5, 2.5, 3.5)),
    ({"x": 1, "y": 2}, (1.0, 2.0, 0.0)),
    ({"x": 1, "y": 2, "z": 3}, (1.0, 2.0, 3.0)),
])
def test_point_accepts_list_and_dict(sketches, value, expected):
    assert sketches._point(value, "p") == expected


@pytest.mark.parametrize("bad", ["x", [1], [1, 2, 3, 4], {"x": 1, "w": 2}, None, True])
def test_point_rejects_bad_input(sketches, bad):
    with pytest.raises(ValueError):
        sketches._point(bad, "p")


# ---- parse_geometry_spec ----
def test_parse_line(sketches):
    result = sketches.parse_geometry_spec({"type": "line", "start": [0, 0], "end": [3, 4]}, 0)
    assert result == ("line", ((0.0, 0.0, 0.0), (3.0, 4.0, 0.0)))


def test_parse_circle(sketches):
    result = sketches.parse_geometry_spec({"type": "circle", "center": [1, 2], "radius": 5}, 0)
    assert result == ("circle", ((1.0, 2.0, 0.0), 5.0))


def test_parse_arc_converts_degrees_to_radians(sketches):
    kind, args = sketches.parse_geometry_spec(
        {"type": "arc", "center": [0, 0], "radius": 2, "start_angle": 0, "end_angle": 90}, 0
    )
    assert kind == "arc"
    center, radius, start_angle, end_angle = args
    assert center == (0.0, 0.0, 0.0)
    assert radius == 2.0
    assert start_angle == pytest.approx(0.0)
    assert end_angle == pytest.approx(math.radians(90))


def test_parse_geometry_rejects_unknown_type(sketches):
    with pytest.raises(ValueError, match="unsupported type"):
        sketches.parse_geometry_spec({"type": "polygon", "start": [0, 0]}, 0)


def test_parse_geometry_rejects_non_dict(sketches):
    with pytest.raises(ValueError, match="must be an object"):
        sketches.parse_geometry_spec("line", 0)


def test_parse_circle_rejects_non_positive_radius(sketches):
    with pytest.raises(ValueError, match="positive"):
        sketches.parse_geometry_spec({"type": "circle", "center": [0, 0], "radius": 0}, 0)


def test_parse_arc_requires_angles(sketches):
    with pytest.raises(ValueError):
        sketches.parse_geometry_spec({"type": "arc", "center": [0, 0], "radius": 2}, 0)


# ---- _geo_index ----
def test_geo_index_allows_origin_and_range(sketches):
    assert sketches._geo_index(-1, "geo", 3) == -1
    assert sketches._geo_index(2, "geo", 3) == 2


@pytest.mark.parametrize("bad", [0.5, "0", None, True, 3, -2])
def test_geo_index_rejects_bad(sketches, bad):
    with pytest.raises(ValueError):
        sketches._geo_index(bad, "geo", 3)


# ---- _point_pos ----
@pytest.mark.parametrize("pos", [1, 2, 3])
def test_point_pos_valid(sketches, pos):
    assert sketches._point_pos(pos, "pos") == pos


@pytest.mark.parametrize("bad", [0, 4, -1, "1", 1.5, True])
def test_point_pos_rejects_bad(sketches, bad):
    with pytest.raises(ValueError, match="must be"):
        sketches._point_pos(bad, "pos")


# ---- parse_constraint_spec ----
def test_constraint_coincident(sketches):
    spec = {"type": "coincident", "geo1": 0, "pos1": 2, "geo2": 1, "pos2": 1}
    assert sketches.parse_constraint_spec(spec, 0, 2) == ("Coincident", (0, 2, 1, 1))


def test_constraint_horizontal_vertical(sketches):
    assert sketches.parse_constraint_spec({"type": "horizontal", "geo": 0}, 0, 1) == ("Horizontal", (0,))
    assert sketches.parse_constraint_spec({"type": "vertical", "geo": 1}, 0, 2) == ("Vertical", (1,))


def test_constraint_parallel_perpendicular_equal(sketches):
    spec = {"geo1": 0, "geo2": 1}
    assert sketches.parse_constraint_spec({"type": "parallel", **spec}, 0, 2) == ("Parallel", (0, 1))
    assert sketches.parse_constraint_spec({"type": "perpendicular", **spec}, 0, 2) == ("Perpendicular", (0, 1))
    assert sketches.parse_constraint_spec({"type": "equal", **spec}, 0, 2) == ("Equal", (0, 1))


def test_constraint_tangent_two_forms(sketches):
    assert sketches.parse_constraint_spec({"type": "tangent", "geo1": 0, "geo2": 1}, 0, 2) == ("Tangent", (0, 1))
    endpoint = {"type": "tangent", "geo1": 0, "pos1": 2, "geo2": 1, "pos2": 1}
    assert sketches.parse_constraint_spec(endpoint, 0, 2) == ("Tangent", (0, 2, 1, 1))


def test_constraint_distance_single_and_two_geo(sketches):
    # Single-geo convenience input is emitted as the two-geo form (geo1==geo2);
    # the single-geo DistanceX/DistanceY form segfaults the headless solver.
    single = {"type": "distance", "geo": 0, "pos1": 1, "pos2": 2, "value": 40}
    assert sketches.parse_constraint_spec(single, 0, 1) == ("Distance", (0, 1, 0, 2, 40.0))
    single_x = {"type": "distanceX", "geo": 0, "pos1": 1, "pos2": 2, "value": 40}
    assert sketches.parse_constraint_spec(single_x, 0, 1) == ("DistanceX", (0, 1, 0, 2, 40.0))
    two = {"type": "distanceX", "geo1": 0, "pos1": 2, "geo2": 1, "pos2": 1, "value": 10}
    assert sketches.parse_constraint_spec(two, 0, 2) == ("DistanceX", (0, 2, 1, 1, 10.0))


def test_constraint_radius_diameter(sketches):
    assert sketches.parse_constraint_spec({"type": "radius", "geo": 0, "value": 5}, 0, 1) == ("Radius", (0, 5.0))
    assert sketches.parse_constraint_spec({"type": "diameter", "geo": 0, "value": 10}, 0, 1) == ("Diameter", (0, 10.0))


def test_constraint_type_is_case_insensitive(sketches):
    spec = {"type": "DistanceX", "geo": 0, "pos1": 1, "pos2": 2, "value": 40}
    assert sketches.parse_constraint_spec(spec, 0, 1)[0] == "DistanceX"
    spec_lower = {"type": "distancex", "geo": 0, "pos1": 1, "pos2": 2, "value": 40}
    assert sketches.parse_constraint_spec(spec_lower, 0, 1)[0] == "DistanceX"


def test_constraint_allows_origin_geo(sketches):
    spec = {"type": "coincident", "geo1": 0, "pos1": 1, "geo2": -1, "pos2": 1}
    assert sketches.parse_constraint_spec(spec, 0, 1) == ("Coincident", (0, 1, -1, 1))


def test_constraint_rejects_geo_out_of_range(sketches):
    with pytest.raises(ValueError, match="out of range"):
        sketches.parse_constraint_spec({"type": "horizontal", "geo": 5}, 0, 2)


def test_constraint_rejects_unknown_type(sketches):
    with pytest.raises(ValueError, match="unsupported type"):
        sketches.parse_constraint_spec({"type": "fixme", "geo": 0}, 0, 1)


def test_constraint_rejects_non_dict(sketches):
    with pytest.raises(ValueError, match="must be an object"):
        sketches.parse_constraint_spec("coincident", 0, 1)


def test_constraint_missing_geo_raises(sketches):
    with pytest.raises(ValueError, match="integer geometry index"):
        sketches.parse_constraint_spec({"type": "horizontal"}, 0, 1)


def test_constraint_missing_value_raises(sketches):
    with pytest.raises(ValueError, match="must be a number"):
        sketches.parse_constraint_spec({"type": "radius", "geo": 0}, 0, 1)