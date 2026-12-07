"""Unit tests for the addon arrays module input validators (pure logic).

``create_array`` itself needs a running FreeCAD (Draft) and is exercised by the
native headless scenario; here we cover the argument validators it relies on.
"""

import importlib.util
from pathlib import Path
import types

import pytest


ARRAYS_PATH = (
    Path(__file__).resolve().parents[1]
    / "addon" / "FreeCADMCP" / "rpc_server" / "arrays.py"
)


def load_arrays() -> types.ModuleType:
    spec = importlib.util.spec_from_file_location("_arrays_test", ARRAYS_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def arrays():
    return load_arrays()


@pytest.mark.parametrize("value", [1, 2, 100])
def test_positive_int_valid(arrays, value):
    assert arrays._positive_int(value, "count") == value


@pytest.mark.parametrize("value", [0, -1, "2", 2.5, None, True])
def test_positive_int_invalid(arrays, value):
    with pytest.raises(ValueError, match="must be a positive integer"):
        arrays._positive_int(value, "count")


@pytest.mark.parametrize("value", [(1, 2, 3), [1.0, 2.0, 3.0], [0, 0, 0]])
def test_validate_vector_valid(arrays, value):
    assert arrays._validate_vector(value, "spacing") == tuple(float(v) for v in value)


@pytest.mark.parametrize("value", [[1, 2], [1, 2, 3, 4], "123", None, [1, "x", 3]])
def test_validate_vector_invalid(arrays, value):
    with pytest.raises(ValueError):
        arrays._validate_vector(value, "spacing")