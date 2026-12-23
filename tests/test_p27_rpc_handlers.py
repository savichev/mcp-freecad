"""RPC-handler tests for the protocol-27 export_validate addition (FreeCAD stubbed)."""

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
        recompute=attributes.pop("recompute", lambda: 0),
        **attributes,
    )
    doc.getObject = lambda name: next(
        (obj for obj in doc.Objects if obj.Name == name), None
    )
    rpc_module.FreeCAD.getDocument = lambda name: (
        doc if name == "Doc" else (_ for _ in ()).throw(NameError(name))
    )
    return doc


def test_export_validate_dispatches_all_arguments(rpc_module) -> None:
    captured = {}

    def fake_validate(doc, objects, formats, cad_tolerance_percent,
                      mesh_tolerance_percent):
        captured["args"] = (doc.Name, objects, formats, cad_tolerance_percent,
                            mesh_tolerance_percent)
        return {"success": True, "ok": True, "checks": [], "failures": []}

    rpc_module._export_validate = fake_validate
    _install_document(rpc_module)
    rpc = rpc_module.FreeCADRPC()

    result = rpc.export_validate("Doc", objects=["Box"], formats=["step"],
                                 cad_tolerance_percent=1.0,
                                 mesh_tolerance_percent=2.0)
    assert result["success"] is True
    assert captured["args"] == ("Doc", ["Box"], ["step"], 1.0, 2.0)


def test_export_validate_reports_missing_document(rpc_module) -> None:
    _install_document(rpc_module)
    rpc = rpc_module.FreeCADRPC()

    result = rpc.export_validate("Ghost")
    assert result["success"] is False
    assert "Ghost" in result["error"]


def test_export_validate_propagates_helper_errors(rpc_module) -> None:
    def fake_validate(doc, objects, formats, cad_tolerance_percent,
                      mesh_tolerance_percent):
        raise ValueError("IGES is not supported")

    rpc_module._export_validate = fake_validate
    _install_document(rpc_module)
    rpc = rpc_module.FreeCADRPC()

    result = rpc.export_validate("Doc", formats=["iges"])
    assert result["success"] is False
    assert "IGES" in result["error"]


def test_export_validate_is_blocked_in_restricted_mode(rpc_module) -> None:
    _install_document(rpc_module)
    rpc = rpc_module.FreeCADRPC({"restricted_mode": True, "project_roots": []})

    # A blocked method never reaches the document: the addon owner turned it
    # off, which is a raised fault rather than a denied result.
    with pytest.raises(Fault, match="RESTRICTED_MODE"):
        rpc.export_validate("Doc")


def test_protocol_version_matches_the_addon_contract(rpc_module) -> None:
    from freecad_mcp.version import PROTOCOL_VERSION as SERVER_PROTOCOL

    assert rpc_module.PROTOCOL_VERSION == SERVER_PROTOCOL