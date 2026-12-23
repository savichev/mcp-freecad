"""Unit tests for the protocol-26 parameter study helper (FreeCAD stubbed).

Reuses the design-table fakes: the study writes spreadsheet cells, the
document recompute rebuilds the box from the cell contents, and the table
is restored once at the end.
"""

import sys
from pathlib import Path
from typing import Any

import pytest

ADDON_DIR = Path(__file__).resolve().parents[1] / "addon" / "FreeCADMCP"
if str(ADDON_DIR) not in sys.path:
    sys.path.insert(0, str(ADDON_DIR))

from rpc_server import design_table  # noqa: E402
from test_design_table import (  # noqa: E402
    FakeBox,
    FakeDoc,
    FakeSheet,
    FakeShape,
)


def make_study_doc(length: float = 10.0, width: float = 5.0,
                   height: float = 2.0):
    """A doc whose box follows the sheet's length/width cells on recompute."""
    doc = FakeDoc()
    box = FakeBox("Box", length, width, height)
    doc.Objects.append(box)
    sheet = FakeSheet("DesignTable")
    doc.Objects.append(sheet)
    sheet.set("A1", "length")
    sheet.set("B1", str(length))
    sheet.setAlias("B1", "length")
    sheet.set("A2", "width")
    sheet.set("B2", str(width))
    sheet.setAlias("B2", "width")

    def apply_dims():
        l = float(sheet.getContents("B1"))
        w = float(sheet.getContents("B2"))
        box.Shape = FakeShape(l * w * height, l, w, height)
        return 1

    doc.on_recompute = apply_dims
    return doc, box, sheet


def test_sweep_measures_every_value_independently() -> None:
    doc, box, sheet = make_study_doc()
    result = design_table.parameter_study(
        doc, "sweep", parameter="length", values=[20, 30])
    assert result["success"] is True
    assert result["mode"] == "sweep"
    assert result["table"] == "DesignTable"
    assert [s["changes"] for s in result["studies"]] == [
        {"length": "20"}, {"length": "30"}]
    volumes = [s["objects"][0]["volume_after"] for s in result["studies"]]
    assert volumes == [20 * 5.0 * 2.0, 30 * 5.0 * 2.0]
    for s in result["studies"]:
        entry = s["objects"][0]
        assert entry["name"] == "Box"
        assert entry["volume_before"] == 10.0 * 5.0 * 2.0
        assert entry["changed"] is True
        assert entry["valid"] is True
        assert s["error"] is None
    assert result["restored"] is True
    assert result["mutation_outcome"] == "completed"


def test_variants_are_independent_experiments() -> None:
    # Variant 2 only sets width, so length must be back at its baseline --
    # variant 1's value must not leak into it.
    doc, box, sheet = make_study_doc()
    result = design_table.parameter_study(
        doc, "variants", variants=[
            {"name": "long", "changes": {"length": 20}},
            {"changes": {"width": 4}},
        ])
    assert [s["label"] for s in result["studies"]] == ["long", "Variant 2"]
    v1 = result["studies"][0]["objects"][0]["volume_after"]
    v2 = result["studies"][1]["objects"][0]["volume_after"]
    assert v1 == 20 * 5.0 * 2.0
    assert v2 == 10 * 4 * 2.0


def test_study_restores_the_table_once() -> None:
    doc, box, sheet = make_study_doc()
    design_table.parameter_study(
        doc, "sweep", parameter="length", values=[20, 30])
    # Two experiments plus one restore recompute -- not one per experiment.
    assert doc.recompute_calls == 3
    assert sheet.getContents("B1") == "10.0"
    assert sheet.getContents("B2") == "5.0"
    assert box.Shape.Volume == 10.0 * 5.0 * 2.0


def test_sweep_rejects_an_unknown_parameter() -> None:
    doc, box, sheet = make_study_doc()
    with pytest.raises(ValueError, match="not a parameter"):
        design_table.parameter_study(doc, "sweep", parameter="ghost",
                                     values=[1])


def test_sweep_requires_values() -> None:
    doc, box, sheet = make_study_doc()
    with pytest.raises(ValueError, match="values"):
        design_table.parameter_study(doc, "sweep", parameter="length")
    with pytest.raises(ValueError, match="values"):
        design_table.parameter_study(doc, "sweep", parameter="length",
                                     values=[])


def test_variants_reject_bad_input() -> None:
    doc, box, sheet = make_study_doc()
    with pytest.raises(ValueError, match="mode must be"):
        design_table.parameter_study(doc, "other", variants=[])
    with pytest.raises(ValueError, match="non-empty list"):
        design_table.parameter_study(doc, "variants", variants=[])
    with pytest.raises(ValueError, match="must be an object"):
        design_table.parameter_study(doc, "variants", variants=["x"])
    with pytest.raises(ValueError, match="non-empty"):
        design_table.parameter_study(doc, "variants",
                                     variants=[{"changes": {}}])
    with pytest.raises(ValueError, match="name"):
        design_table.parameter_study(
            doc, "variants", variants=[{"name": "", "changes": {"length": 1}}])


def test_unknown_alias_fails_before_touching_the_sheet() -> None:
    doc, box, sheet = make_study_doc()
    with pytest.raises(ValueError, match="'ghost' is not a parameter"):
        design_table.parameter_study(
            doc, "variants", variants=[{"changes": {"ghost": 1}}])
    assert sheet.getContents("B1") == "10.0"
    assert doc.recompute_calls == 0


def test_study_can_limit_the_measurement() -> None:
    doc, box, sheet = make_study_doc()
    result = design_table.parameter_study(
        doc, "sweep", parameter="length", values=[20], objects=["Box"])
    assert [o["name"] for o in result["studies"][0]["objects"]] == ["Box"]
    with pytest.raises(ValueError, match="Ghost"):
        design_table.parameter_study(
            doc, "sweep", parameter="length", values=[20], objects=["Ghost"])


def test_study_needs_a_target_object() -> None:
    doc = FakeDoc()
    sheet = FakeSheet("DesignTable")
    sheet.set("B1", "10")
    sheet.setAlias("B1", "length")
    doc.Objects.append(sheet)
    with pytest.raises(ValueError, match="no objects with a shape"):
        design_table.parameter_study(doc, "sweep", parameter="length",
                                     values=[20])


def test_failing_experiment_does_not_abort_the_study() -> None:
    doc, box, sheet = make_study_doc()
    real_apply = doc.on_recompute

    def flaky():
        if doc.recompute_calls == 2:
            raise RuntimeError("recompute boom")
        return real_apply()

    doc.on_recompute = flaky
    result = design_table.parameter_study(
        doc, "sweep", parameter="length", values=[20, 30])
    assert result["success"] is True
    assert result["studies"][0]["error"] is None
    assert "recompute boom" in result["studies"][1]["error"]
    assert result["restored"] is True


def test_imperfect_restore_is_reported() -> None:
    doc, box, sheet = make_study_doc()

    def broken():
        # Geometry that never returns to the baseline, whatever the cells.
        box.Shape = FakeShape(999.0, 10, 10, 10)
        return 1

    doc.on_recompute = broken
    result = design_table.parameter_study(
        doc, "sweep", parameter="length", values=[20])
    assert result["restored"] is False
    assert any("differs from the baseline" in m
               for m in result["restore_mismatches"])
    assert result["mutation_outcome"] == "cleanup_incomplete"


def test_sweep_is_capped() -> None:
    doc, box, sheet = make_study_doc()
    with pytest.raises(ValueError, match="at most 100"):
        design_table.parameter_study(
            doc, "sweep", parameter="length", values=list(range(101)))


def test_study_reports_the_coerced_values() -> None:
    doc, box, sheet = make_study_doc()
    result = design_table.parameter_study(
        doc, "sweep", parameter="length", values=[20.5])
    assert result["studies"][0]["changes"] == {"length": "20.5"}