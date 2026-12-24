"""Unit tests for the protocol-28 standard-part generators.

The module imports FreeCAD/Part lazily inside its builders, so the pure
logic (parameter resolution, dimension tables, profile math) is testable
without FreeCAD; real geometry is covered by the native scenario.
"""

import math
import sys
from pathlib import Path

import pytest

ADDON_DIR = Path(__file__).resolve().parents[1] / "addon" / "FreeCADMCP"
if str(ADDON_DIR) not in sys.path:
    sys.path.insert(0, str(ADDON_DIR))

from rpc_server import standard_parts  # noqa: E402
from rpc_server.standard_parts import (  # noqa: E402
    _gear_profile_points,
    _hex_points,
    _i_beam_points,
    _resolve_parameters,
    create_standard_part,
)


class TestParameterResolution:
    def test_unknown_kind_lists_valid_kinds(self):
        with pytest.raises(ValueError, match="Unknown kind"):
            _resolve_parameters("socket_wrench", None, None)
        message = ""
        try:
            _resolve_parameters("nope", None, None)
        except ValueError as exc:
            message = str(exc)
        for kind in standard_parts.KINDS:
            assert kind in message

    def test_params_must_be_a_dict(self):
        with pytest.raises(ValueError, match="params must be a dict"):
            _resolve_parameters("hex_bolt", None, [1, 2])

    def test_unknown_param_key_lists_allowed(self):
        with pytest.raises(ValueError, match="Unknown parameter"):
            _resolve_parameters("spur_gear", None, {"module": 2, "teeth": 20,
                                                    "width": 5, "oops": 1})

    def test_bolt_size_table_lookup(self):
        resolved = _resolve_parameters("hex_bolt", "M8", {"length": 30})
        assert resolved == {"diameter": 8.0, "length": 30.0,
                            "head_width": 13.0, "head_height": 5.3}

    def test_size_is_case_insensitive_and_trimmed(self):
        resolved = _resolve_parameters("hex_bolt", " m8 ", {"length": 30})
        assert resolved["diameter"] == 8.0

    def test_unknown_size_lists_sizes(self):
        with pytest.raises(ValueError, match="Unknown size 'M7'"):
            _resolve_parameters("hex_bolt", "M7", {"length": 30})

    def test_bolt_requires_length(self):
        with pytest.raises(ValueError, match="length.*required"):
            _resolve_parameters("hex_bolt", "M8", None)

    def test_bolt_without_size_requires_diameter_and_uses_default_ratios(self):
        with pytest.raises(ValueError, match="diameter.*required"):
            _resolve_parameters("hex_bolt", None, {"length": 30})
        resolved = _resolve_parameters("hex_bolt", None,
                                       {"diameter": 10, "length": 40})
        assert resolved["head_width"] == pytest.approx(16.0)
        assert resolved["head_height"] == pytest.approx(6.5)

    def test_explicit_params_override_table_values(self):
        resolved = _resolve_parameters(
            "hex_bolt", "M8", {"length": 30, "head_width": 14})
        assert resolved["head_width"] == 14.0
        assert resolved["diameter"] == 8.0

    def test_bool_and_non_numbers_are_rejected(self):
        with pytest.raises(ValueError, match="must be a number"):
            _resolve_parameters("hex_bolt", None,
                                {"diameter": True, "length": 30})
        with pytest.raises(ValueError, match="must be finite"):
            _resolve_parameters("hex_bolt", None,
                                {"diameter": float("inf"), "length": 30})

    def test_nut_size_table(self):
        resolved = _resolve_parameters("hex_nut", "M10", None)
        assert resolved == {"diameter": 10.0, "width": 16.0, "height": 8.4}

    def test_washer_size_table(self):
        resolved = _resolve_parameters("washer", "M8", None)
        assert resolved == {"inner_diameter": 8.4, "outer_diameter": 16.0,
                            "thickness": 1.6}

    def test_washer_without_size_requires_all_three(self):
        with pytest.raises(ValueError, match="inner_diameter.*required"):
            _resolve_parameters("washer", None, {"outer_diameter": 16,
                                                 "thickness": 1.6})

    def test_washer_inner_must_be_smaller_than_outer(self):
        with pytest.raises(ValueError, match="inner_diameter"):
            _resolve_parameters("washer", None,
                                {"inner_diameter": 10, "outer_diameter": 10,
                                 "thickness": 2})

    def test_gear_rejects_size(self):
        with pytest.raises(ValueError, match="does not take a size"):
            _resolve_parameters("spur_gear", "M8",
                                {"module": 2, "teeth": 20, "width": 5})

    def test_gear_required_parameters(self):
        with pytest.raises(ValueError, match="module.*required"):
            _resolve_parameters("spur_gear", None, {"teeth": 20, "width": 5})
        with pytest.raises(ValueError, match="width.*required"):
            _resolve_parameters("spur_gear", None, {"module": 2, "teeth": 20})

    def test_gear_teeth_bounds_and_integer(self):
        with pytest.raises(ValueError, match="must be > 5"):
            _resolve_parameters("spur_gear", None,
                                {"module": 2, "teeth": 5, "width": 5})
        with pytest.raises(ValueError, match="must be an integer"):
            _resolve_parameters("spur_gear", None,
                                {"module": 2, "teeth": 20.5, "width": 5})
        with pytest.raises(ValueError, match="at most 300"):
            _resolve_parameters("spur_gear", None,
                                {"module": 2, "teeth": 301, "width": 5})

    def test_gear_pressure_angle_range(self):
        base = {"module": 2, "teeth": 20, "width": 5}
        with pytest.raises(ValueError, match="10..45"):
            _resolve_parameters("spur_gear", None, {**base,
                                                    "pressure_angle": 9})
        with pytest.raises(ValueError, match="10..45"):
            _resolve_parameters("spur_gear", None, {**base,
                                                    "pressure_angle": 46})

    def test_gear_defaults(self):
        resolved = _resolve_parameters("spur_gear", None,
                                       {"module": 2, "teeth": 20, "width": 5})
        assert resolved["pressure_angle"] == 20.0
        assert resolved["bore"] == 0.0

    def test_gear_bore_must_fit_inside_root_circle(self):
        # module=2, teeth=20 -> root diameter = 2*(20 - 2.5) = 35
        with pytest.raises(ValueError, match="root circle"):
            _resolve_parameters("spur_gear", None,
                                {"module": 2, "teeth": 20, "width": 5,
                                 "bore": 35})
        resolved = _resolve_parameters("spur_gear", None,
                                       {"module": 2, "teeth": 20, "width": 5,
                                        "bore": 34.9})
        assert resolved["bore"] == 34.9

    def test_spring_constraints(self):
        good = {"wire_diameter": 2, "coil_diameter": 16, "free_length": 60,
                "active_coils": 8}
        assert _resolve_parameters("coil_spring", None, good)["active_coils"] == 8.0
        with pytest.raises(ValueError, match="coil_diameter"):
            _resolve_parameters("coil_spring", None, {**good,
                                                      "coil_diameter": 2})
        with pytest.raises(ValueError, match="free_length"):
            _resolve_parameters("coil_spring", None, {**good,
                                                      "free_length": 2})
        with pytest.raises(ValueError, match="active_coils"):
            _resolve_parameters("coil_spring", None, {**good,
                                                      "active_coils": 0})

    def test_bearing_outer_must_exceed_bore(self):
        with pytest.raises(ValueError, match="outer_diameter"):
            _resolve_parameters("ball_bearing", None,
                                {"bore": 20, "outer_diameter": 24,
                                 "width": 7})

    def test_bearing_ball_count_bounds(self):
        base = {"bore": 20, "outer_diameter": 47, "width": 14}
        with pytest.raises(ValueError, match="must be an integer"):
            _resolve_parameters("ball_bearing", None, {**base,
                                                       "ball_count": 8.5})
        with pytest.raises(ValueError, match="at most 60"):
            _resolve_parameters("ball_bearing", None, {**base,
                                                       "ball_count": 61})
        assert _resolve_parameters("ball_bearing", None, base)["ball_count"] == 8.0

    def test_beam_constraints(self):
        good = {"height": 100, "flange_width": 68, "web_thickness": 7.6,
                "flange_thickness": 11, "length": 200}
        assert _resolve_parameters("i_beam", None, good)["length"] == 200.0
        with pytest.raises(ValueError, match="web_thickness"):
            _resolve_parameters("i_beam", None, {**good, "web_thickness": 68})
        with pytest.raises(ValueError, match="flange_thickness"):
            _resolve_parameters("i_beam", None, {**good,
                                                 "flange_thickness": 50})

    def test_resolution_returns_plain_floats(self):
        resolved = _resolve_parameters("hex_bolt", "M8", {"length": 30})
        assert all(isinstance(value, float) for value in resolved.values())


class TestProfileMath:
    def test_hex_points_width_across_flats(self):
        points = _hex_points(13.0)
        assert len(points) == 6
        radius = 13.0 / math.sqrt(3.0)
        for x, y in points:
            assert math.hypot(x, y) == pytest.approx(radius)
        # Opposite vertices are 2*radius apart; the across-flats distance
        # (2 * radius * cos(30 deg)) equals the requested width.
        assert 2.0 * radius * math.cos(math.pi / 6.0) == pytest.approx(13.0)

    def test_i_beam_points_layout(self):
        points = _i_beam_points(100, 68, 7.6, 11)
        assert len(points) == 12
        xs = [x for x, _ in points]
        ys = [y for _, y in points]
        assert max(xs) == pytest.approx(34.0)
        assert min(xs) == pytest.approx(-34.0)
        assert max(ys) == pytest.approx(50.0)
        assert min(ys) == pytest.approx(-50.0)
        # The web sits between the flanges at +/- web_thickness/2.
        assert 3.8 in xs and -3.8 in xs

    def test_gear_profile_point_count_and_radii(self):
        module, teeth = 2.0, 20
        points = _gear_profile_points(module, teeth, 20.0)
        # Per tooth: 13 rising + 3 tip + 13 falling + 1 radial drop
        # (root < base circle) + 3 root-arc samples = 33 points.
        assert len(points) == teeth * 33
        pitch_r = module * teeth / 2.0
        tip_r = pitch_r + module
        root_r = pitch_r - 1.25 * module
        for x, y in points:
            r = math.hypot(x, y)
            assert root_r - 1e-9 <= r <= tip_r + 1e-9
        # The tip circle is actually reached (flank endpoints at tip_r).
        assert any(math.hypot(x, y) == pytest.approx(tip_r)
                   for x, y in points)

    def test_gear_profile_tip_overlap_raises(self):
        # 6 teeth at 45 degrees pressure angle drive the tip half-angle
        # negative (tips overlap) -- the generator must refuse.
        with pytest.raises(ValueError, match="tooth tips overlap"):
            _gear_profile_points(2.0, 6, 45.0)

    def test_gear_profile_root_positive_check(self):
        # teeth=2 -> root circle diameter = 2*(1 - 2.5) < 0
        with pytest.raises(ValueError, match="root circle"):
            _gear_profile_points(2.0, 2, 20.0)


class TestCreateStandardPartGuards:
    """Guards that run before any FreeCAD import (no geometry involved)."""

    def test_empty_name_is_rejected(self):
        with pytest.raises(ValueError, match="name must be a non-empty"):
            create_standard_part(None, "hex_bolt", name="  ",
                                 params={"diameter": 8, "length": 30})

    def test_parameter_error_propagates_before_geometry(self):
        with pytest.raises(ValueError, match="Unknown kind"):
            create_standard_part(None, "mousetrap", name="X")