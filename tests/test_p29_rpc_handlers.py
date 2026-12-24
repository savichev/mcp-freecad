"""RPC-handler tests for the protocol-29 auto_mate addition (FreeCAD stubbed)."""

from xmlrpc.client import Fault

import pytest

from test_rpc_handlers import rpc_module  # noqa: F401 - shared fixture

REF1 = {"object": "Plate", "element": "Face7"}
REF2 = {"object": "Shaft", "element": "Face1"}


def test_auto_mate_dispatches_all_arguments(rpc_module) -> None:
    captured = {}

    def fake_mate(doc_name, reference1, reference2, joint_type, name, assembly_name):
        captured["args"] = (doc_name, reference1, reference2, joint_type, name,
                            assembly_name)
        return {"success": True, "joint_name": "AutoMate_Plate_Shaft",
                "joint_type": "Revolute", "joint_type_inferred": True}

    rpc_module._auto_mate = fake_mate
    rpc = rpc_module.FreeCADRPC()

    result = rpc.auto_mate("Doc", REF1, REF2, name="Mate1", assembly_name="Asm")
    assert result["success"] is True
    assert captured["args"] == ("Doc", REF1, REF2, None, "Mate1", "Asm")


def test_auto_mate_defaults(rpc_module) -> None:
    captured = {}

    def fake_mate(doc_name, reference1, reference2, joint_type, name, assembly_name):
        captured["args"] = (doc_name, reference1, reference2, joint_type, name,
                            assembly_name)
        return {"success": True}

    rpc_module._auto_mate = fake_mate
    rpc = rpc_module.FreeCADRPC()

    rpc.auto_mate("Doc", REF1, REF2)
    assert captured["args"] == ("Doc", REF1, REF2, None, None, None)


def test_auto_mate_reports_missing_document(rpc_module) -> None:
    # The real module is used here: its own document lookup runs against the
    # stubbed FreeCAD and reports the missing document without touching
    # JointObject or any geometry.
    rpc = rpc_module.FreeCADRPC()

    result = rpc.auto_mate("Ghost", REF1, REF2)
    assert result["success"] is False
    assert result["mutation_outcome"] == "not_started"
    assert "Ghost" in result["error"]


def test_auto_mate_propagates_helper_errors(rpc_module) -> None:
    def fake_mate(*_args):
        raise ValueError("cannot infer a joint type for cylinder + cone")

    rpc_module._auto_mate = fake_mate
    rpc = rpc_module.FreeCADRPC()

    result = rpc.auto_mate("Doc", REF1, REF2)
    assert result["success"] is False
    assert "cannot infer" in result["error"]


def test_auto_mate_is_blocked_in_restricted_mode(rpc_module) -> None:
    rpc = rpc_module.FreeCADRPC({"restricted_mode": True, "project_roots": []})

    # A blocked method never reaches the document: the addon owner turned it
    # off, which is a raised fault rather than a denied result.
    with pytest.raises(Fault, match="RESTRICTED_MODE"):
        rpc.auto_mate("Doc", REF1, REF2)


def test_protocol_version_matches_the_addon_contract(rpc_module) -> None:
    from freecad_mcp.version import PROTOCOL_VERSION as SERVER_PROTOCOL

    assert rpc_module.PROTOCOL_VERSION == SERVER_PROTOCOL