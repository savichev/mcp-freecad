"""RPC-handler tests for the protocol-22 validate_drawing addition (FreeCAD stubbed)."""

import types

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


def test_validate_drawing_dispatches_document_and_page(rpc_module) -> None:
    captured = {}

    def fake_validate(doc, page):
        captured["args"] = (doc.Name, page)
        return {"success": True, "valid": True, "pages_checked": 0}

    rpc_module._validate_drawing = fake_validate
    _install_document(rpc_module)
    rpc = rpc_module.FreeCADRPC()

    assert rpc.validate_drawing("Doc", page="Page")["success"] is True
    assert captured["args"] == ("Doc", "Page")

    assert rpc.validate_drawing("Doc")["success"] is True
    assert captured["args"] == ("Doc", None)


def test_validate_drawing_reports_missing_document(rpc_module) -> None:
    _install_document(rpc_module)
    rpc = rpc_module.FreeCADRPC()

    result = rpc.validate_drawing("Ghost")
    assert result["success"] is False
    assert "Ghost" in result["error"]


def test_validate_drawing_propagates_helper_errors(rpc_module) -> None:
    def fake_validate(doc, page):
        raise ValueError(f"Drawing page '{page}' not found.")

    rpc_module._validate_drawing = fake_validate
    _install_document(rpc_module)
    rpc = rpc_module.FreeCADRPC()

    result = rpc.validate_drawing("Doc", page="Ghost")
    assert result["success"] is False
    assert "Ghost" in result["error"]


def test_validate_drawing_stays_confined_to_the_listeners_own_documents(rpc_module) -> None:
    _install_document(rpc_module)
    rpc = rpc_module.FreeCADRPC({"restricted_mode": True, "project_roots": []})

    # validate_drawing is scoped, but the stub document is unsaved and was not
    # created by this listener, so require_document refuses it -- as a denied
    # result, not a raised fault.
    result = rpc.validate_drawing("Doc")
    assert result["success"] is False
    assert result["code"] == "RESTRICTED_MODE"
    assert result["mutation_outcome"] == "not_started"


def test_protocol_version_matches_the_addon_contract(rpc_module) -> None:
    from freecad_mcp.version import PROTOCOL_VERSION as SERVER_PROTOCOL

    assert rpc_module.PROTOCOL_VERSION == SERVER_PROTOCOL