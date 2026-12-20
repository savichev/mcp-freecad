"""RPC-handler tests for the protocol-20 design table additions (FreeCAD stubbed)."""

import types
from xmlrpc.client import Fault

import pytest

from test_rpc_handlers import rpc_module  # noqa: F401 - shared fixture


def _install_document(rpc_module, **attributes) -> types.SimpleNamespace:
    """Replace the stubbed getDocument with a configurable document."""
    doc = types.SimpleNamespace(
        Name="Doc",
        Objects=attributes.pop("objects", [types.SimpleNamespace(Name="Box")]),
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


def test_create_design_table_dispatches_with_name_and_parameters(rpc_module) -> None:
    captured = {}

    def fake_create(doc, name, parameters):
        captured["args"] = (doc.Name, name, parameters)
        return {"success": True, "sheet": name}

    rpc_module._create_design_table = fake_create
    _install_document(rpc_module)
    rpc = rpc_module.FreeCADRPC()

    result = rpc.create_design_table("Doc", "DesignTable", {"length": 10})
    assert result == {"success": True, "sheet": "DesignTable"}
    assert captured["args"] == ("Doc", "DesignTable", {"length": 10})


def test_bind_expressions_dispatches_the_binding_list(rpc_module) -> None:
    captured = {}

    def fake_bind(doc, bindings):
        captured["args"] = (doc.Name, bindings)
        return {"success": True, "count": len(bindings)}

    rpc_module._bind_expressions = fake_bind
    _install_document(rpc_module)
    rpc = rpc_module.FreeCADRPC()
    bindings = [{"object": "Box", "property": "Length",
                 "expression": "DesignTable.length"}]

    assert rpc.bind_expressions("Doc", bindings)["count"] == 1
    assert captured["args"] == ("Doc", bindings)


def test_regenerate_runs_the_real_helper_and_reports_the_count(rpc_module) -> None:
    _install_document(rpc_module, recompute=lambda: 2)
    rpc = rpc_module.FreeCADRPC()

    result = rpc.regenerate("Doc")
    assert result["success"] is True
    assert result["document"] == "Doc"
    assert result["recomputed"] == 2


def test_diff_design_dispatches_with_changes_table_and_objects(rpc_module) -> None:
    captured = {}

    def fake_diff(doc, changes, table, objects):
        captured["args"] = (doc.Name, changes, table, objects)
        return {"success": True, "restored": True}

    rpc_module._diff_design = fake_diff
    _install_document(rpc_module)
    rpc = rpc_module.FreeCADRPC()

    result = rpc.diff_design("Doc", {"length": 20},
                             table="DesignTable", objects=["Box"])
    assert result == {"success": True, "restored": True}
    assert captured["args"] == ("Doc", {"length": 20}, "DesignTable", ["Box"])


def test_design_table_mutations_are_blocked_in_restricted_mode(rpc_module) -> None:
    _install_document(rpc_module)
    rpc = rpc_module.FreeCADRPC({"restricted_mode": True, "project_roots": []})

    # A blocked method never reaches the document: the addon owner turned it
    # off, which is a raised fault rather than a denied result.
    for call in (
        lambda: rpc.create_design_table("Doc", "DesignTable", {"length": 1}),
        lambda: rpc.bind_expressions(
            "Doc", [{"object": "Box", "property": "Length", "expression": "x"}]),
        lambda: rpc.diff_design("Doc", {"length": 1}),
    ):
        with pytest.raises(Fault, match="RESTRICTED_MODE"):
            call()


def test_regenerate_stays_confined_to_the_listeners_own_documents(rpc_module) -> None:
    _install_document(rpc_module)
    rpc = rpc_module.FreeCADRPC({"restricted_mode": True, "project_roots": []})

    # regenerate is scoped, but the stub document is unsaved and was not
    # created by this listener, so require_document refuses it -- as a denied
    # result, not a raised fault.
    result = rpc.regenerate("Doc")
    assert result["success"] is False
    assert result["code"] == "RESTRICTED_MODE"
    assert result["mutation_outcome"] == "not_started"


def test_protocol_version_matches_the_addon_contract(rpc_module) -> None:
    from freecad_mcp.version import PROTOCOL_VERSION as SERVER_PROTOCOL

    assert rpc_module.PROTOCOL_VERSION == SERVER_PROTOCOL