"""Native FEM results analysis against real FreeCAD (headless).

The bundled cantilever example is solved with CalculiX; fem_results must
report von Mises statistics, the maximum-stress node, the safety factor
against a yield strength and a per-node CSV export.
"""

import os
import sys
from pathlib import Path

import FreeCAD as App
import ObjectsFem

sys.path.insert(0, ADDON_PATH)
from femexamples.ccx_cantilever_faceload import setup
from rpc_server.fem_executor import run_fem_analysis
from rpc_server.fem_results import fem_results

doc = App.newDocument("native_fem_results")
try:
    setup(doc)
    analysis = doc.Analysis
    App.ParamGet("User parameter:BaseApp/Preferences/Mod/Fem/Ccx").SetString(
        "ccxBinaryPath", str(Path(CCX_PATH).resolve()),
    )
    reply = run_fem_analysis(doc.Name, analysis.Name)
    assert reply["success"], reply

    csv_path = os.path.join(os.path.dirname(reply["working_dir"]), "nodes.csv")
    res = fem_results(doc.Name, analysis.Name, yield_strength=250.0, csv_path=csv_path)
    assert res.get("success"), res
    vm = res["von_mises_MPa"]
    assert vm["max"] > 0 and vm["max"] >= vm["p99"] >= vm["p50"] > 0, res
    assert res["node_count"] > 0, res
    assert "von_mises_max_node" in res, res
    assert res.get("safety_factor") is not None, res
    assert abs(res["safety_factor"] - 250.0 / vm["max"]) < 1e-9, res
    assert res.get("csv") and os.path.getsize(res["csv"]["path"]) > 0, res
    with open(res["csv"]["path"], encoding="utf-8") as handle:
        rows = handle.read().strip().splitlines()
    assert rows[0] == "node_id,von_mises_MPa,displacement_mm", rows[0]
    assert len(rows) == res["node_count"] + 1, (len(rows), res["node_count"])

    # An analysis without results fails with a hint.
    empty = App.newDocument("native_fem_results_empty")
    empty_analysis = ObjectsFem.makeAnalysis(empty, "EmptyAnalysis")
    empty_res = fem_results(empty.Name, empty_analysis.Name)
    assert not empty_res.get("success"), empty_res
    assert "run run_fem_analysis" in empty_res.get("error", ""), empty_res
    App.closeDocument(empty.Name)

    print("NATIVE_FEM_RESULTS_OK", flush=True)
finally:
    App.closeDocument(doc.Name)