"""Unit tests for the solids module validators (no FreeCAD required).

The full boolean/fillet/chamfer flows run in the native headless scenario;
here we cover the input validation that guards them, loaded straight from the
addon source so it stays testable outside a running FreeCAD.
"""

import importlib.util
from pathlib import Path
import types

import pytest


SOLIDS_PATH = (
    Path(__file__).resolve().parents[1]
    / "addon" / "FreeCADMCP" / "rpc_server" / "solids.py"
)


def load_solids():
    spec = importlib.util.spec_from_file_location("_solids_test", SOLIDS_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


solids = load_solids()


def _shape(edge_count):
    return types.SimpleNamespace(Edges=[object()] * edge_count)


class _FakeDoc:
    def __init__(self, objects):
        self.Name = "Doc"
        self._objects = {obj.Name: obj for obj in objects}

    def getObject(self, name):
        return self._objects.get(name)


def _obj(name, type_id="Part::Box", has_shape=True):
    shape = types.SimpleNamespace(isNull=lambda: False) if has_shape else None
    return types.SimpleNamespace(Name=name, TypeId=type_id, Shape=shape)


class TestValidateSize:
    def test_accepts_positive(self):
        assert solids._validate_size(2.0, "radius") == 2.0
        assert solids._validate_size(1, "radius") == 1.0

    @pytest.mark.parametrize("value", [0, -1, 0.0, -0.5])
    def test_rejects_non_positive(self, value):
        with pytest.raises(ValueError):
            solids._validate_size(value, "radius")

    @pytest.mark.parametrize("value", ["2", None, True, False, [2]])
    def test_rejects_non_numeric(self, value):
        with pytest.raises(ValueError):
            solids._validate_size(value, "radius")

    def test_rejects_above_cap(self):
        with pytest.raises(ValueError):
            solids._validate_size(solids._MAX_SIZE + 1, "radius")

    @pytest.mark.parametrize("value", [float("nan"), float("inf"), float("-inf")])
    def test_rejects_non_finite(self, value):
        with pytest.raises(ValueError):
            solids._validate_size(value, "radius")


class TestResolveEdgeIndices:
    def test_accepts_valid(self):
        assert solids._resolve_edge_indices(_shape(5), [0, 2, 4], "fillet") == [0, 2, 4]

    @pytest.mark.parametrize("index", [3, -1, 100])
    def test_rejects_out_of_range(self, index):
        with pytest.raises(ValueError, match="out of range"):
            solids._resolve_edge_indices(_shape(3), [index], "fillet")

    @pytest.mark.parametrize("edge", [1.5, "1", True, None])
    def test_rejects_non_integer(self, edge):
        with pytest.raises(ValueError):
            solids._resolve_edge_indices(_shape(3), [edge], "fillet")

    def test_rejects_empty(self):
        with pytest.raises(ValueError):
            solids._resolve_edge_indices(_shape(3), [], "fillet")

    def test_rejects_shape_without_edges(self):
        with pytest.raises(ValueError, match="no edges"):
            solids._resolve_edge_indices(_shape(0), [0], "fillet")


class TestResolveObjects:
    def test_resolves_existing(self):
        doc = _FakeDoc([_obj("A"), _obj("B")])
        result = solids._resolve_objects(doc, ["A", "B"], "objects")
        assert [o.Name for o in result] == ["A", "B"]

    def test_rejects_missing(self):
        doc = _FakeDoc([_obj("A")])
        with pytest.raises(ValueError, match="not in the document"):
            solids._resolve_objects(doc, ["A", "ZZZ"], "objects")

    def test_rejects_empty_list(self):
        with pytest.raises(ValueError):
            solids._resolve_objects(_FakeDoc([]), [], "objects")

    def test_rejects_non_string_entry(self):
        with pytest.raises(ValueError):
            solids._resolve_objects(_FakeDoc([_obj("A")]), [5], "objects")

    def test_rejects_object_without_shape(self):
        doc = _FakeDoc([_obj("A", has_shape=False)])
        with pytest.raises(ValueError, match="no Shape"):
            solids._resolve_objects(doc, ["A"], "objects")


class TestResolveBase:
    def test_resolves_existing(self):
        doc = _FakeDoc([_obj("Box")])
        assert solids._resolve_base(doc, "Box").Name == "Box"

    def test_rejects_missing(self):
        with pytest.raises(ValueError, match="not found"):
            solids._resolve_base(_FakeDoc([]), "Nope")

    def test_rejects_empty_name(self):
        with pytest.raises(ValueError):
            solids._resolve_base(_FakeDoc([]), "")

    def test_rejects_object_without_shape(self):
        doc = _FakeDoc([_obj("Box", has_shape=False)])
        with pytest.raises(ValueError, match="no Shape"):
            solids._resolve_base(doc, "Box")


class TestBooleanOperations:
    def test_accepted_set(self):
        assert solids.BOOLEAN_OPERATIONS == ("fuse", "cut", "common")