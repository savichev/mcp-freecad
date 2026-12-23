"""Native parameter-study checks against real FreeCAD (headless).

Drives parameter_study through a value sweep and named variants over a
bound Part::Box: every experiment sees its own values, the experiments
stay independent, and the table is restored once at the end.
"""

import sys
from pathlib import Path

import FreeCAD as App

if str(Path(ADDON_PATH)) not in sys.path:
    sys.path.insert(0, str(ADDON_PATH))

from rpc_server.design_table import (  # noqa: E402
    _require_sheet,
    bind_expressions,
    create_design_table,
    parameter_study,
)

doc = App.newDocument("native_parameter_study")
try:
    box = doc.addObject("Part::Box", "Box")
    box.Length = 10
    box.Width = 10
    box.Height = 10
    doc.recompute()

    created = create_design_table(doc, "DesignTable",
                                  {"length": 10, "width": 10})
    assert created["success"] is True
    bound = bind_expressions(doc, [
        {"object": "Box", "property": "Length",
         "expression": "DesignTable.length"},
        {"object": "Box", "property": "Width", "expression": "DesignTable.width"},
    ])
    assert bound["success"] is True
    doc.recompute()

    # --- sweep: every value gets its own experiment ---
    result = parameter_study(doc, "sweep", parameter="length",
                             values=[20, 30])
    assert result["mode"] == "sweep" and result["success"] is True
    assert [s["changes"]["length"] for s in result["studies"]] == ["20", "30"]
    volumes = [s["objects"][0]["volume_after"] for s in result["studies"]]
    assert abs(volumes[0] - 2000.0) < 1e-6, volumes
    assert abs(volumes[1] - 3000.0) < 1e-6, volumes
    assert result["restored"] is True, result

    # --- variants: names, generated labels and independence ---
    result = parameter_study(doc, "variants", variants=[
        {"name": "long", "changes": {"length": 30}},
        {"changes": {"width": 5}},
    ])
    assert [s["label"] for s in result["studies"]] == ["long", "Variant 2"]
    # Variant 2 only sets width: length must be back at 10, so the volume
    # is 10 * 5 * 10 -- variant 1's length must not leak into it.
    v2 = result["studies"][1]["objects"][0]["volume_after"]
    assert abs(v2 - 500.0) < 1e-6, result

    # --- the table is exactly restored once everything is done ---
    sheet = _require_sheet(doc, None)
    assert sheet.getContents("B1") == "10"
    assert sheet.getContents("B2") == "10"
    assert abs(box.Length.Value - 10.0) < 1e-6
    assert abs(box.Width.Value - 10.0) < 1e-6

    print("NATIVE_PARAMETER_STUDY_OK")
finally:
    App.closeDocument(doc.Name)