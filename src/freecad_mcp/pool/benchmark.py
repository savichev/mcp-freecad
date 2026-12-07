"""Turn a ``benchmark_freecad.py --json`` report into a node capacity profile.

The benchmark reports wall-time per task class at growing scale. For routing we
reduce each class to a single representative cost (the median of its measured
points), so two nodes can be compared on the same task: a lower cost means a
faster node for that class. Nodes without a benchmark fall back to a neutral
cost, which keeps capability routing well-defined while weight still applies.

Task classes map onto MCP tool families::

    booleans     -> boolean_operation
    part_design  -> create_body / create_pad / create_pocket / create_revolution
    measurements -> get_mass_properties / measure_distance / measure_angle
    techdraw     -> create_drawing_page / export_drawing / add_drawing_*
    meshing      -> surface meshing / STL export
"""

from __future__ import annotations

import json
import statistics
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

#: Task classes the router knows how to score, in benchmark-script order.
TASK_CLASSES = ("booleans", "part_design", "measurements", "techdraw", "meshing")

#: Neutral cost used for a node without a benchmark profile (or for a class a
#: profile does not cover). Equal to "a reference machine"; weight still applies.
DEFAULT_COST = 1.0


class BenchmarkError(ValueError):
    """Raised when a benchmark report cannot be parsed into a profile."""


@dataclass
class BenchmarkProfile:
    """Per-task-class capacity costs for one node."""

    costs: dict[str, float] = field(default_factory=dict)
    meta: dict[str, Any] = field(default_factory=dict)

    def cost(self, task_class: str) -> float:
        """Representative cost for a task class (lower is faster)."""
        value = self.costs.get(task_class)
        if not isinstance(value, (int, float)) or isinstance(value, bool) or value <= 0:
            return DEFAULT_COST
        return float(value)

    def to_dict(self) -> dict[str, Any]:
        return {"costs": dict(self.costs), "meta": dict(self.meta)}

    @classmethod
    def from_dict(cls, data: Any) -> "BenchmarkProfile":
        if not isinstance(data, dict):
            raise BenchmarkError(f"benchmark profile must be an object, got {type(data).__name__}")
        costs_raw = data.get("costs", {})
        if not isinstance(costs_raw, dict):
            raise BenchmarkError("benchmark profile 'costs' must be an object")
        costs: dict[str, float] = {}
        for key, value in costs_raw.items():
            if isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0:
                costs[str(key)] = float(value)
        meta = data.get("meta", {})
        return cls(costs=costs, meta=meta if isinstance(meta, dict) else {})


def _median_seconds(points: Any) -> float | None:
    """Median of the ``seconds`` values across a class's measurement points."""
    if not isinstance(points, list):
        return None
    values = [p.get("seconds") for p in points
              if isinstance(p, dict) and isinstance(p.get("seconds"), (int, float))
              and not isinstance(p.get("seconds"), bool) and p["seconds"] >= 0]
    if not values:
        return None
    return float(statistics.median(values))


def _profile_from_results(results: Any, meta: dict[str, Any]) -> BenchmarkProfile:
    if not isinstance(results, dict):
        raise BenchmarkError(f"benchmark 'results' must be an object, got {type(results).__name__}")
    costs: dict[str, float] = {}
    for task_class in TASK_CLASSES:
        labels = results.get(task_class)
        if not isinstance(labels, dict):
            continue
        samples: list[float] = []
        for points in labels.values():
            value = _median_seconds(points)
            if value is not None:
                samples.append(value)
        if samples:
            # The median across labels/scales is the stable per-class cost.
            costs[task_class] = float(statistics.median(samples))
    return BenchmarkProfile(costs=costs, meta=meta)


def load_benchmark_profile(source: str | Path | dict[str, Any]) -> BenchmarkProfile:
    """Build a profile from a benchmark report file path or an already-parsed dict.

    Accepts the full ``{"meta": ..., "results": ...}`` report, or a bare
    ``{"costs": ...}`` profile (round-trip via :meth:`BenchmarkProfile.to_dict`).
    """
    if isinstance(source, dict):
        if "costs" in source and "results" not in source:
            return BenchmarkProfile.from_dict(source)
        meta = source.get("meta", {})
        return _profile_from_results(source.get("results"), meta if isinstance(meta, dict) else {})
    path = Path(source)
    if not path.exists():
        raise BenchmarkError(f"benchmark report not found: {path}")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise BenchmarkError(f"cannot read benchmark report {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise BenchmarkError(f"benchmark report must be an object, got {type(data).__name__}")
    return _profile_from_results(data.get("results"), data.get("meta", {}))