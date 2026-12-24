"""RPC-handler tests for the protocol-30 auto_dimension addition."""

from xmlrpc.client import Fault

import pytest

from test_rpc_handlers import rpc_module  # noqa: F401 - shared fixture


def test_auto_dimension_dispatches_all_arguments(rpc_module) -> None:
    captured = {}

    def fake_dimension(doc, page_name, view_name, overall, diameters, centers):
        # The drawing-family helper resolves the document and passes the
        # object (not its name) to the module, like add_drawing_dimension.
        captured.update(page=page_name, view=view_name, overall=overall,
                        diameters=diameters, centers=centers)
        return {"success": True, "dimensions": [], "skipped": []}

    rpc_module._auto_dimension = fake_dimension
    rpc = rpc_module.FreeCADRPC()

    result = rpc.auto_dimension("Doc", "Page", "View",
                                overall=False, diameters=False, centers=False)
    assert result["success"] is True
    assert captured == {"page": "Page", "view": "View", "overall": False,
                        "diameters": False, "centers": False}


def test_auto_dimension_defaults(rpc_module) -> None:
    captured = {}

    def fake_dimension(doc, page_name, view_name, overall, diameters, centers):
        captured.update(overall=overall, diameters=diameters, centers=centers)
        return {"success": True}

    rpc_module._auto_dimension = fake_dimension
    rpc = rpc_module.FreeCADRPC()

    rpc.auto_dimension("Doc", "Page", "View")
    assert captured == {"overall": True, "diameters": True, "centers": True}


def test_auto_dimension_reports_missing_document(rpc_module) -> None:
    # The GUI helper looks the document up (drawing-family contract) and the
    # missing document never reaches the module.
    rpc = rpc_module.FreeCADRPC()

    result = rpc.auto_dimension("Ghost", "Page", "View")
    assert result["success"] is False
    assert "Ghost" in result["error"]
    assert result["mutation_outcome"] == "partial_or_unknown"


def test_auto_dimension_propagates_helper_errors(rpc_module) -> None:
    def fake_dimension(*_args):
        raise ValueError("Page 'Nope' not found in document 'Doc'.")

    rpc_module._auto_dimension = fake_dimension
    rpc = rpc_module.FreeCADRPC()

    result = rpc.auto_dimension("Doc", "Nope", "View")
    assert result["success"] is False
    assert "Nope" in result["error"]


def test_auto_dimension_is_blocked_in_restricted_mode(rpc_module) -> None:
    rpc = rpc_module.FreeCADRPC({"restricted_mode": True, "project_roots": []})

    # A blocked method never reaches the document: the addon owner turned it
    # off, which is a raised fault rather than a denied result.
    with pytest.raises(Fault, match="RESTRICTED_MODE"):
        rpc.auto_dimension("Doc", "Page", "View")


def test_protocol_version_matches_the_addon_contract(rpc_module) -> None:
    from freecad_mcp.version import PROTOCOL_VERSION as SERVER_PROTOCOL

    assert rpc_module.PROTOCOL_VERSION == SERVER_PROTOCOL