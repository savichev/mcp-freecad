"""RPC-handler tests for the protocol-14 additions (FreeCAD stubbed)."""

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


def test_dxf_to_solid_dispatches_to_module(rpc_module, monkeypatch) -> None:
    captured = {}

    def fake(doc_name, path, name, height):
        captured.update(doc_name=doc_name, path=path, name=name, height=height)
        return {"success": True, "mutation_outcome": "completed",
                "document": doc_name,
                "solids": [{"object": "Plate_001", "volume_mm3": 14214.6}]}

    monkeypatch.setattr(rpc_module, "_dxf_to_solid", fake)
    _install_document(rpc_module)
    rpc = rpc_module.FreeCADRPC()
    result = rpc.dxf_to_solid("Doc", "/tmp/x.dxf", "Plate", 10.0)
    assert result["success"] is True
    assert captured == {"doc_name": "Doc", "path": "/tmp/x.dxf",
                        "name": "Plate", "height": 10.0}


def test_access_policy_classifies_dxf_to_solid(rpc_module) -> None:
    # DXF-to-solid extrusion creates geometry: blocked like import_file.
    assert "dxf_to_solid" in rpc_module.BLOCKED_METHODS
    assert "dxf_to_solid" not in rpc_module.SCOPED_METHODS


@pytest.mark.parametrize("method,args", [
    ("dxf_to_solid", ["Doc", "/tmp/x.dxf"]),
])
def test_restricted_blocks_dxf_to_solid(rpc_module, method, args) -> None:
    rpc = rpc_module.FreeCADRPC({"restricted_mode": True})
    with pytest.raises(Fault) as exc_info:
        getattr(rpc, method)(*args)
    assert exc_info.value.faultCode == 403
    assert "RESTRICTED_MODE" in exc_info.value.faultString