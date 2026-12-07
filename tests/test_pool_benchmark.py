"""Unit tests for benchmark-profile parsing (no FreeCAD required)."""

import json

import pytest

from freecad_mcp.pool.benchmark import (
    DEFAULT_COST,
    TASK_CLASSES,
    BenchmarkError,
    BenchmarkProfile,
    load_benchmark_profile,
)


def _report(results):
    return {"meta": {"cpu": "test"}, "results": results}


def _points(*seconds):
    return [{"scale": f"N={i}", "seconds": s, "verdict": "быстро"}
            for i, s in enumerate(seconds)]


class TestLoadBenchmarkProfile:
    def test_full_report_median_per_class(self):
        # booleans.fuse median of [0.1, 0.3] = 0.2; the class cost is the median
        # across its labels, so a single label yields its own median.
        profile = load_benchmark_profile(_report({
            "booleans": {"fuse": _points(0.1, 0.3)},
            "part_design": {"bodies": _points(0.5), "pockets": _points(1.5)},
        }))
        assert profile.cost("booleans") == pytest.approx(0.2)
        # part_design: median across [0.5] and [1.5] = 1.0
        assert profile.cost("part_design") == pytest.approx(1.0)
        assert profile.meta == {"cpu": "test"}

    def test_missing_classes_use_default_cost(self):
        profile = load_benchmark_profile(_report({"booleans": {"fuse": _points(0.2)}}))
        assert profile.cost("booleans") == pytest.approx(0.2)
        for absent in ("techdraw", "meshing", "measurements"):
            assert profile.cost(absent) == DEFAULT_COST

    def test_none_seconds_are_ignored(self):
        points = [{"seconds": None}, {"seconds": 0.4}, {"seconds": "x"},
                  {"seconds": 0.8}]
        profile = load_benchmark_profile(_report({"booleans": {"fuse": points}}))
        assert profile.cost("booleans") == pytest.approx(0.6)  # median of [0.4, 0.8]

    def test_empty_class_falls_back(self):
        profile = load_benchmark_profile(_report({"booleans": {"fuse": []}}))
        assert profile.cost("booleans") == DEFAULT_COST

    def test_from_file(self, tmp_path):
        path = tmp_path / "bench.json"
        path.write_text(json.dumps(_report({"booleans": {"fuse": _points(0.1, 0.5)}})),
                        encoding="utf-8")
        profile = load_benchmark_profile(path)
        assert profile.cost("booleans") == pytest.approx(0.3)

    def test_missing_file_raises(self, tmp_path):
        with pytest.raises(BenchmarkError):
            load_benchmark_profile(tmp_path / "absent.json")

    def test_bad_json_raises(self, tmp_path):
        path = tmp_path / "bench.json"
        path.write_text("{not json", encoding="utf-8")
        with pytest.raises(BenchmarkError):
            load_benchmark_profile(path)

    def test_non_object_report_raises(self, tmp_path):
        path = tmp_path / "bench.json"
        path.write_text(json.dumps([1, 2]), encoding="utf-8")
        with pytest.raises(BenchmarkError):
            load_benchmark_profile(path)

    def test_results_must_be_object(self):
        with pytest.raises(BenchmarkError):
            load_benchmark_profile({"results": "nope"})

    def test_inline_profile_round_trip(self):
        original = BenchmarkProfile(costs={"booleans": 0.25}, meta={"cpu": "x"})
        reloaded = load_benchmark_profile(original.to_dict())
        assert reloaded.cost("booleans") == pytest.approx(0.25)
        assert reloaded.meta == {"cpu": "x"}


class TestBenchmarkProfile:
    def test_cost_fallback(self):
        profile = BenchmarkProfile(costs={"booleans": 0.5})
        assert profile.cost("booleans") == pytest.approx(0.5)
        assert profile.cost("unknown") == DEFAULT_COST

    @pytest.mark.parametrize("bad", [0, -1, None, "x"])
    def test_cost_rejects_non_positive(self, bad):
        profile = BenchmarkProfile(costs={"booleans": bad})
        assert profile.cost("booleans") == DEFAULT_COST

    def test_from_dict_rejects_non_dict(self):
        with pytest.raises(BenchmarkError):
            BenchmarkProfile.from_dict("nope")

    def test_from_dict_rejects_bad_costs(self):
        with pytest.raises(BenchmarkError):
            BenchmarkProfile.from_dict({"costs": "nope"})

    def test_from_dict_filters_bad_values(self):
        profile = BenchmarkProfile.from_dict({"costs": {"a": 1.0, "b": "x", "c": -2}})
        assert profile.costs == {"a": 1.0}


def test_task_classes_covers_families():
    assert set(TASK_CLASSES) == {"booleans", "part_design", "measurements",
                                 "techdraw", "meshing"}