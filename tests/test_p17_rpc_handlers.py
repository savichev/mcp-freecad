"""RPC-handler tests for the protocol-17 additions (FreeCAD stubbed)."""

import types
from xmlrpc.client import Fault

import pytest

from test_rpc_handlers import rpc_module  # noqa: F401 - shared fixture


def _install_document(rpc_module, **attributes) -> types.SimpleNamespace:
    """Replace the stubbed getDocument with a configurable document."""
    doc = types.SimpleNamespace(
        Name="Doc",
        Objects=attributes.pop("objects", []),
        FileName=attributes.pop("FileName", ""),
        recompute=lambda: None,
        **attributes,
    )
    doc.getObject = lambda name: next(
        (obj for obj in doc.Objects if obj.Name == name), None
    )
    rpc_module.FreeCAD.getDocument = lambda name: (
        doc if name == "Doc" else (_ for _ in ()).throw(NameError(name))
    )
    return doc


def test_fem_results_dispatches_to_module(rpc_module, monkeypatch) -> None:
    captured = {}

    def fake(doc_name, analysis_name, yield_strength, csv_path):
        captured.update(doc_name=doc_name, analysis_name=analysis_name,
                        yield_strength=yield_strength, csv_path=csv_path)
        return {"success": True, "mutation_outcome": "completed",
                "analysis": analysis_name, "node_count": 10,
                "von_mises_MPa": {"max": 100.0, "min": 1.0, "mean": 20.0,
                                  "p50": 18.0, "p90": 45.0, "p99": 90.0},
                "safety_factor": 2.5}

    monkeypatch.setattr(rpc_module, "_fem_results", fake)
    _install_document(rpc_module)
    rpc = rpc_module.FreeCADRPC()
    result = rpc.fem_results("Doc", "Analysis", 250.0, "/tmp/nodes.csv")
    assert result["success"] is True and result["node_count"] == 10
    assert captured == {"doc_name": "Doc", "analysis_name": "Analysis",
                        "yield_strength": 250.0, "csv_path": "/tmp/nodes.csv"}


def test_access_policy_classifies_fem_results(rpc_module) -> None:
    # FEM result analysis is read-only: scoped like measurement.
    assert "fem_results" in rpc_module.SCOPED_METHODS
    assert "fem_results" not in rpc_module.BLOCKED_METHODS


def test_restricted_admits_fem_results(rpc_module, monkeypatch) -> None:
    monkeypatch.setattr(rpc_module, "_fem_results",
                        lambda *_args: {"success": True, "mutation_outcome": "completed",
                                        "analysis": "Analysis", "node_count": 0,
                                        "von_mises_MPa": {"max": 0.0}})
    doc = _install_document(rpc_module, objects=[
        types.SimpleNamespace(Name="Analysis", TypeId="Fem::FemAnalysis",
                              isDerivedFrom=lambda t: t == "Fem::FemAnalysis",
                              Group=[]),
    ])
    rpc = rpc_module.FreeCADRPC({"restricted_mode": True})
    rpc._policy.created.append(doc)
    result = rpc.fem_results("Doc", "Analysis")
    assert result["success"] is True