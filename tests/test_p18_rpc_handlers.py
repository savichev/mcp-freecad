"""RPC-handler tests for the protocol-18 additions (FreeCAD stubbed)."""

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


def test_batch_tools_dispatch_to_modules(rpc_module, monkeypatch) -> None:
    captured = {}

    def fake_export_dxf(doc, obj_names, path):
        captured["export_dxf"] = (doc.Name, obj_names, path)
        return {"success": True, "objects": obj_names, "path": "/tmp/x.dxf", "size": 10}

    def fake_check_interference(doc, obj_names):
        captured["check_interference"] = (doc.Name, obj_names)
        return {"success": True, "objects": obj_names, "pairs_checked": 1,
                "interfering_pairs": 1, "findings": []}

    def fake_export_bom(doc, path):
        captured["export_bom"] = (doc.Name, path)
        return {"success": True, "rows": 1, "csv": {"path": "/tmp/x.csv", "size": 5}}

    def fake_inspect_model(doc):
        captured["inspect_model"] = (doc.Name,)
        return {"success": True, "document": doc.Name, "object_count": 0,
                "objects": [], "interference": [], "drawing_pages": [],
                "fem_analyses": []}

    monkeypatch.setattr(rpc_module, "_export_dxf", fake_export_dxf)
    monkeypatch.setattr(rpc_module, "_check_interference", fake_check_interference)
    monkeypatch.setattr(rpc_module, "_export_bom", fake_export_bom)
    monkeypatch.setattr(rpc_module, "_inspect_model", fake_inspect_model)
    _install_document(rpc_module)
    rpc = rpc_module.FreeCADRPC()

    result = rpc.export_dxf("Doc", ["Rect"], "/tmp/x.dxf")
    assert result["success"] is True and result["size"] == 10
    assert captured["export_dxf"] == ("Doc", ["Rect"], "/tmp/x.dxf")

    result = rpc.check_interference("Doc", ["A", "B"])
    assert result["success"] is True and result["interfering_pairs"] == 1
    assert captured["check_interference"] == ("Doc", ["A", "B"])

    result = rpc.export_bom("Doc", "/tmp/x.csv")
    assert result["success"] is True and result["rows"] == 1
    assert captured["export_bom"] == ("Doc", "/tmp/x.csv")

    result = rpc.inspect_model("Doc")
    assert result["success"] is True and result["object_count"] == 0
    assert captured["inspect_model"] == ("Doc",)


def test_access_policy_classifies_batch_tools(rpc_module) -> None:
    batch = {"export_dxf", "check_interference", "export_bom", "inspect_model"}
    assert batch <= rpc_module.SCOPED_METHODS
    assert batch.isdisjoint(rpc_module.BLOCKED_METHODS)


def test_restricted_admits_batch_tools(rpc_module, monkeypatch) -> None:
    monkeypatch.setattr(rpc_module, "_export_dxf",
                        lambda *_args: {"success": True, "objects": [], "path": "/tmp", "size": 0})
    monkeypatch.setattr(rpc_module, "_check_interference",
                        lambda *_args: {"success": True, "objects": [], "pairs_checked": 0,
                                        "interfering_pairs": 0, "findings": []})
    monkeypatch.setattr(rpc_module, "_export_bom",
                        lambda *_args: {"success": True, "rows": 0, "csv": {"path": "/tmp", "size": 0}})
    monkeypatch.setattr(rpc_module, "_inspect_model",
                        lambda *_args: {"success": True, "document": "Doc", "object_count": 0,
                                        "objects": [], "interference": [], "drawing_pages": [],
                                        "fem_analyses": []})
    doc = _install_document(rpc_module, objects=[
        types.SimpleNamespace(Name="Box", TypeId="Part::Box"),
    ])
    rpc = rpc_module.FreeCADRPC({"restricted_mode": True})
    rpc._policy.created.append(doc)
    assert rpc.export_dxf("Doc", ["Box"], None)["success"] is True
    assert rpc.check_interference("Doc", ["Box", "Box"])["success"] is True
    assert rpc.export_bom("Doc", None)["success"] is True
    assert rpc.inspect_model("Doc")["success"] is True