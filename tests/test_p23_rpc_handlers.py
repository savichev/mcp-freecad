"""RPC-handler tests for the protocol-23 mesh addition (FreeCAD stubbed)."""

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


def test_check_mesh_dispatches_document_and_mesh(rpc_module) -> None:
    captured = {}

    def fake_check(doc, mesh):
        captured["args"] = (doc.Name, mesh)
        return {"success": True, "ok": True, "objects_checked": 0}

    rpc_module._check_mesh = fake_check
    _install_document(rpc_module)
    rpc = rpc_module.FreeCADRPC()

    assert rpc.check_mesh("Doc", mesh="Mesh")["success"] is True
    assert captured["args"] == ("Doc", "Mesh")

    assert rpc.check_mesh("Doc")["success"] is True
    assert captured["args"] == ("Doc", None)


def test_repair_mesh_dispatches_parameters(rpc_module) -> None:
    captured = {}

    def fake_repair(doc, mesh, max_hole_edges):
        captured["args"] = (doc.Name, mesh, max_hole_edges)
        return {"success": True, "fixed": True, "objects_repaired": 0}

    rpc_module._repair_mesh = fake_repair
    _install_document(rpc_module)
    rpc = rpc_module.FreeCADRPC()

    assert rpc.repair_mesh("Doc", mesh="Mesh", max_hole_edges=8)["success"] is True
    assert captured["args"] == ("Doc", "Mesh", 8)

    assert rpc.repair_mesh("Doc")["success"] is True
    assert captured["args"] == ("Doc", None, 1000)


def test_check_mesh_reports_missing_document(rpc_module) -> None:
    _install_document(rpc_module)
    rpc = rpc_module.FreeCADRPC()

    result = rpc.check_mesh("Ghost")
    assert result["success"] is False
    assert "Ghost" in result["error"]


def test_repair_mesh_propagates_helper_errors(rpc_module) -> None:
    def fake_repair(doc, mesh, max_hole_edges):
        raise ValueError("max_hole_edges must be a positive integer")

    rpc_module._repair_mesh = fake_repair
    _install_document(rpc_module)
    rpc = rpc_module.FreeCADRPC()

    result = rpc.repair_mesh("Doc", max_hole_edges=0)
    assert result["success"] is False
    assert "positive integer" in result["error"]


def test_mesh_methods_stay_confined_to_the_listeners_own_documents(rpc_module) -> None:
    _install_document(rpc_module)
    rpc = rpc_module.FreeCADRPC({"restricted_mode": True, "project_roots": []})

    # Both methods are scoped, but the stub document is unsaved and was not
    # created by this listener, so the guards refuse it -- as denied results,
    # not raised faults.
    for call in (lambda: rpc.check_mesh("Doc"), lambda: rpc.repair_mesh("Doc")):
        result = call()
        assert result["success"] is False
        assert result["code"] == "RESTRICTED_MODE"
        assert result["mutation_outcome"] == "not_started"


def test_protocol_version_matches_the_addon_contract(rpc_module) -> None:
    from freecad_mcp.version import PROTOCOL_VERSION as SERVER_PROTOCOL

    assert rpc_module.PROTOCOL_VERSION == SERVER_PROTOCOL