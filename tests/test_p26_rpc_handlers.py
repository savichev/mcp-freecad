"""RPC-handler tests for the protocol-26 parameter_study addition (FreeCAD stubbed)."""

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


def test_parameter_study_dispatches_all_arguments(rpc_module) -> None:
    captured = {}

    def fake_study(doc, mode, table, variants, parameter, values, objects):
        captured["args"] = (doc.Name, mode, table, variants, parameter,
                            values, objects)
        return {"success": True, "mode": mode, "studies": []}

    rpc_module._parameter_study = fake_study
    _install_document(rpc_module)
    rpc = rpc_module.FreeCADRPC()

    result = rpc.parameter_study(
        "Doc", "sweep", table="DesignTable", parameter="length",
        values=[20, 30], objects=["Box"])
    assert result["success"] is True
    assert captured["args"] == ("Doc", "sweep", "DesignTable", None,
                                "length", [20, 30], ["Box"])


def test_parameter_study_reports_missing_document(rpc_module) -> None:
    _install_document(rpc_module)
    rpc = rpc_module.FreeCADRPC()

    result = rpc.parameter_study("Ghost", "sweep", parameter="length",
                                 values=[1])
    assert result["success"] is False
    assert "Ghost" in result["error"]


def test_parameter_study_propagates_helper_errors(rpc_module) -> None:
    def fake_study(doc, mode, table, variants, parameter, values, objects):
        raise ValueError("mode must be 'variants' or 'sweep'")

    rpc_module._parameter_study = fake_study
    _install_document(rpc_module)
    rpc = rpc_module.FreeCADRPC()

    result = rpc.parameter_study("Doc", "other")
    assert result["success"] is False
    assert "variants" in result["error"]


def test_parameter_study_is_blocked_in_restricted_mode(rpc_module) -> None:
    _install_document(rpc_module)
    rpc = rpc_module.FreeCADRPC({"restricted_mode": True, "project_roots": []})

    # A blocked method never reaches the document: the addon owner turned it
    # off, which is a raised fault rather than a denied result.
    with pytest.raises(Fault, match="RESTRICTED_MODE"):
        rpc.parameter_study("Doc", "sweep", parameter="length", values=[1])


def test_protocol_version_matches_the_addon_contract(rpc_module) -> None:
    from freecad_mcp.version import PROTOCOL_VERSION as SERVER_PROTOCOL

    assert rpc_module.PROTOCOL_VERSION == SERVER_PROTOCOL