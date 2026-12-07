"""Unit tests for the addon search module (pure logic, no FreeCAD)."""

import importlib.util
from pathlib import Path
import types

import pytest


SEARCH_PATH = (
    Path(__file__).resolve().parents[1]
    / "addon" / "FreeCADMCP" / "rpc_server" / "search.py"
)


def load_search() -> types.ModuleType:
    spec = importlib.util.spec_from_file_location("_search_test", SEARCH_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class FakeShape:
    def __init__(self, volume):
        self.Volume = volume


class FakeObj:
    def __init__(self, name, type_id, label="label", volume=None):
        self.Name = name
        self.TypeId = type_id
        self.Label = label
        self.Shape = FakeShape(volume) if volume is not None else None


class FakeDoc:
    def __init__(self, objects):
        self.Objects = objects


@pytest.fixture
def search():
    return load_search()


def make_doc():
    return FakeDoc([
        FakeObj("Box", "Part::Box", "Box", volume=8000.0),
        FakeObj("Cyl", "Part::Cylinder", "Cyl", volume=500.0),
        FakeObj("Sheet", "Spreadsheet::Sheet", "Sheet"),
        FakeObj("BoxCopy", "Part::Box", "BoxCopy", volume=8000.0),
    ])


def test_no_filters_returns_all(search):
    result = search.filter_objects(make_doc())
    assert result["count"] == 4
    assert [m["name"] for m in result["matches"]] == ["Box", "Cyl", "Sheet", "BoxCopy"]
    assert result["truncated"] is False


def test_filter_by_type_id(search):
    result = search.filter_objects(make_doc(), type_id="Part::Box")
    assert [m["name"] for m in result["matches"]] == ["Box", "BoxCopy"]
    assert result["count"] == 2


def test_filter_by_name_contains(search):
    result = search.filter_objects(make_doc(), name_contains="Box")
    assert [m["name"] for m in result["matches"]] == ["Box", "BoxCopy"]


def test_filter_by_has_shape(search):
    with_shape = search.filter_objects(make_doc(), has_shape=True)
    assert [m["name"] for m in with_shape["matches"]] == ["Box", "Cyl", "BoxCopy"]
    without = search.filter_objects(make_doc(), has_shape=False)
    assert [m["name"] for m in without["matches"]] == ["Sheet"]


def test_filter_by_volume_range(search):
    assert [m["name"] for m in search.filter_objects(make_doc(), volume_min=1000.0)["matches"]] \
        == ["Box", "BoxCopy"]
    assert [m["name"] for m in search.filter_objects(make_doc(), volume_max=600.0)["matches"]] \
        == ["Cyl"]


def test_volume_filter_excludes_shapeless(search):
    result = search.filter_objects(make_doc(), volume_min=0.0)
    assert "Sheet" not in [m["name"] for m in result["matches"]]


def test_match_includes_volume_and_metadata(search):
    result = search.filter_objects(make_doc(), type_id="Part::Box")
    box = next(m for m in result["matches"] if m["name"] == "Box")
    assert box == {"name": "Box", "type_id": "Part::Box", "label": "Box", "volume": 8000.0}


def test_match_without_shape_omits_volume(search):
    result = search.filter_objects(make_doc(), has_shape=False)
    assert "volume" not in result["matches"][0]


def test_limit_truncates_and_reports_total(search):
    result = search.filter_objects(make_doc(), limit=2)
    assert [m["name"] for m in result["matches"]] == ["Box", "Cyl"]
    assert result["count"] == 4
    assert result["truncated"] is True


def test_limit_larger_than_matches_not_truncated(search):
    assert search.filter_objects(make_doc(), limit=100)["truncated"] is False


@pytest.mark.parametrize("limit", [0, -1, "10", 1.5, True])
def test_invalid_limit_raises(search, limit):
    with pytest.raises(ValueError, match="limit must be a positive integer"):
        search.filter_objects(make_doc(), limit=limit)