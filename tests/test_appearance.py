"""Unit tests for the addon appearance module (pure logic + mock view)."""

import importlib.util
from pathlib import Path
import types

import pytest


APPEARANCE_PATH = (
    Path(__file__).resolve().parents[1]
    / "addon" / "FreeCADMCP" / "rpc_server" / "appearance.py"
)


def load_appearance() -> types.ModuleType:
    spec = importlib.util.spec_from_file_location("_appearance_test", APPEARANCE_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class FakeView:
    def __init__(self):
        self.ShapeColor = None
        self.Transparency = None
        self.LineColor = None
        self.LineWidth = None


@pytest.fixture
def appearance():
    return load_appearance()


@pytest.mark.parametrize("value", [0, 50, 100, 33.3])
def test_parse_transparency_valid(appearance, value):
    assert appearance.parse_transparency(value) == float(value)


@pytest.mark.parametrize("value", [-1, 101, "50", None, True])
def test_parse_transparency_invalid(appearance, value):
    with pytest.raises(ValueError):
        appearance.parse_transparency(value)


@pytest.mark.parametrize("value", [1, 2.5, 0.1])
def test_parse_line_width_valid(appearance, value):
    assert appearance.parse_line_width(value) == float(value)


@pytest.mark.parametrize("value", [0, -1, "2", None, True])
def test_parse_line_width_invalid(appearance, value):
    with pytest.raises(ValueError):
        appearance.parse_line_width(value)


def test_apply_color_rgb_defaults_alpha_to_one(appearance):
    view = FakeView()
    changed = appearance.apply_appearance(view, color=[0.8, 0.2, 0.2])
    assert changed == ["ShapeColor"]
    assert view.ShapeColor == (0.8, 0.2, 0.2, 1.0)


def test_apply_color_rgba(appearance):
    view = FakeView()
    appearance.apply_appearance(view, color=[0.1, 0.2, 0.3, 0.5])
    assert view.ShapeColor == (0.1, 0.2, 0.3, 0.5)


def test_apply_all_fields(appearance):
    view = FakeView()
    changed = appearance.apply_appearance(
        view, color=[1, 0, 0], transparency=40, line_color=[0, 1, 0], line_width=2.0,
    )
    assert changed == ["ShapeColor", "Transparency", "LineColor", "LineWidth"]
    assert view.ShapeColor == (1.0, 0.0, 0.0, 1.0)
    assert view.Transparency == 40.0
    assert view.LineColor == (0.0, 1.0, 0.0, 1.0)
    assert view.LineWidth == 2.0


def test_apply_no_fields_returns_empty_and_touches_nothing(appearance):
    view = FakeView()
    assert appearance.apply_appearance(view) == []
    assert view.ShapeColor is None and view.Transparency is None


def test_apply_view_none_raises(appearance):
    with pytest.raises(ValueError, match="requires the FreeCAD GUI"):
        appearance.apply_appearance(None, color=[1, 0, 0])


@pytest.mark.parametrize("color", [[1, 2], [1, 2, 3, 4, 5], "red", [1, "x", 3]])
def test_apply_invalid_color_shape_raises(appearance, color):
    with pytest.raises(ValueError):
        appearance.apply_appearance(FakeView(), color=color)


def test_apply_color_out_of_range_raises(appearance):
    with pytest.raises(ValueError, match="within 0-1"):
        appearance.apply_appearance(FakeView(), color=[2.0, 0, 0])


def test_apply_line_color_invalid_raises(appearance):
    with pytest.raises(ValueError):
        appearance.apply_appearance(FakeView(), line_color=[1, 2])


class IntTransparencyView(FakeView):
    """Simulates FreeCAD 1.1 daily, whose ViewObject.Transparency rejects floats."""

    @property
    def Transparency(self):
        return self._transparency

    @Transparency.setter
    def Transparency(self, value):
        if isinstance(value, float):
            raise TypeError("type must be int, dict or tuple, not float")
        self._transparency = value


def test_apply_transparency_falls_back_to_int(appearance):
    view = IntTransparencyView()
    changed = appearance.apply_appearance(view, transparency=42)
    assert changed == ["Transparency"]
    assert view.Transparency == 42
    assert isinstance(view.Transparency, int)