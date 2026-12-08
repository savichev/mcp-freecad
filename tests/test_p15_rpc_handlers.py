"""RPC-handler tests for the protocol-15 additions (FreeCAD stubbed)."""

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


def test_create_drawing_package_dispatches_to_module(rpc_module, monkeypatch) -> None:
    captured = {}

    def fake(doc, source_object, page_name, views, template, title_block,
             bom, export_formats, export_dir):
        captured.update(source_object=source_object, page_name=page_name,
                        views=views, template=template, title_block=title_block,
                        bom=bom, export_formats=export_formats,
                        export_dir=export_dir)
        return {"success": True, "page_name": page_name, "template": "T",
                "mutation_outcome": "completed"}

    monkeypatch.setattr(rpc_module, "_create_drawing_package", fake)
    _install_document(rpc_module)
    rpc = rpc_module.FreeCADRPC()
    result = rpc.create_drawing_package(
        "Doc", "Box", "Package", ["front", "top"], "T",
        {"title": "X"}, True, ["dxf"], "/tmp",
    )
    assert result["success"] is True and result["page_name"] == "Package"
    assert captured["source_object"] == "Box"
    assert captured["views"] == ["front", "top"]
    assert captured["title_block"] == {"title": "X"}
    assert captured["export_formats"] == ["dxf"]
    assert captured["export_dir"] == "/tmp"


def test_access_policy_classifies_create_drawing_package(rpc_module) -> None:
    # The drawing package composes the drawing family: blocked.
    assert "create_drawing_package" in rpc_module.BLOCKED_METHODS
    assert "create_drawing_package" not in rpc_module.SCOPED_METHODS


@pytest.mark.parametrize("method,args", [
    ("create_drawing_package", ["Doc", "Box"]),
])
def test_restricted_blocks_create_drawing_package(rpc_module, method, args) -> None:
    rpc = rpc_module.FreeCADRPC({"restricted_mode": True})
    with pytest.raises(Fault) as exc_info:
        getattr(rpc, method)(*args)
    assert exc_info.value.faultCode == 403
    assert "RESTRICTED_MODE" in exc_info.value.faultString