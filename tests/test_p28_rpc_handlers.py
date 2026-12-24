"""RPC-handler tests for the protocol-28 create_standard_part addition (FreeCAD stubbed)."""

import types
from xmlrpc.client import Fault

import pytest

from test_rpc_handlers import rpc_module  # noqa: F401 - shared fixture


def _install_document(rpc_module) -> types.SimpleNamespace:
    """Replace the stubbed getDocument with a configurable document."""
    doc = types.SimpleNamespace(
        Name="Doc",
        Objects=[],
        FileName="",
        recompute=lambda: 0,
    )
    doc.getObject = lambda name: next(
        (obj for obj in doc.Objects if obj.Name == name), None
    )
    rpc_module.FreeCAD.getDocument = lambda name: (
        doc if name == "Doc" else (_ for _ in ()).throw(NameError(name))
    )
    return doc


def test_create_standard_part_dispatches_all_arguments(rpc_module) -> None:
    captured = {}

    def fake_part(doc, kind, name, size, params):
        captured["args"] = (doc.Name, kind, name, size, params)
        return {"success": True, "object": "StdPart", "kind": kind}

    rpc_module._create_standard_part = fake_part
    _install_document(rpc_module)
    rpc = rpc_module.FreeCADRPC()

    result = rpc.create_standard_part(
        "Doc", "spur_gear", name="Gear20",
        params={"module": 2, "teeth": 20, "width": 8})
    assert result["success"] is True
    assert captured["args"] == ("Doc", "spur_gear", "Gear20", None,
                                {"module": 2, "teeth": 20, "width": 8})


def test_create_standard_part_defaults(rpc_module) -> None:
    captured = {}

    def fake_part(doc, kind, name, size, params):
        captured["args"] = (doc.Name, kind, name, size, params)
        return {"success": True}

    rpc_module._create_standard_part = fake_part
    _install_document(rpc_module)
    rpc = rpc_module.FreeCADRPC()

    rpc.create_standard_part("Doc", "hex_bolt", size="M8")
    assert captured["args"] == ("Doc", "hex_bolt", "StdPart", "M8", None)


def test_create_standard_part_reports_missing_document(rpc_module) -> None:
    _install_document(rpc_module)
    rpc = rpc_module.FreeCADRPC()

    result = rpc.create_standard_part("Ghost", "hex_bolt", size="M8")
    assert result["success"] is False
    assert "Ghost" in result["error"]


def test_create_standard_part_propagates_helper_errors(rpc_module) -> None:
    def fake_part(doc, kind, name, size, params):
        raise ValueError("Unknown kind 'mousetrap'; expected one of: hex_bolt, ...")

    rpc_module._create_standard_part = fake_part
    _install_document(rpc_module)
    rpc = rpc_module.FreeCADRPC()

    result = rpc.create_standard_part("Doc", "mousetrap")
    assert result["success"] is False
    assert "Unknown kind" in result["error"]


def test_create_standard_part_is_blocked_in_restricted_mode(rpc_module) -> None:
    _install_document(rpc_module)
    rpc = rpc_module.FreeCADRPC({"restricted_mode": True, "project_roots": []})

    # A blocked method never reaches the document: the addon owner turned it
    # off, which is a raised fault rather than a denied result.
    with pytest.raises(Fault, match="RESTRICTED_MODE"):
        rpc.create_standard_part("Doc", "hex_bolt", size="M8")


def test_protocol_version_matches_the_addon_contract(rpc_module) -> None:
    from freecad_mcp.version import PROTOCOL_VERSION as SERVER_PROTOCOL

    assert rpc_module.PROTOCOL_VERSION == SERVER_PROTOCOL