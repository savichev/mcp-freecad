"""RPC-handler tests for the protocol-19 undo/redo additions (FreeCAD stubbed)."""

import types

from test_rpc_handlers import rpc_module  # noqa: F401 - shared fixture


def _install_document(rpc_module, **attributes) -> types.SimpleNamespace:
    """Replace the stubbed getDocument with a configurable document."""
    doc = types.SimpleNamespace(
        Name="Doc",
        Objects=attributes.pop("objects", []),
        FileName=attributes.pop("FileName", ""),
        UndoMode=attributes.pop("UndoMode", 1),
        HasPendingTransaction=attributes.pop("HasPendingTransaction", False),
        UndoNames=attributes.pop("UndoNames", []),
        RedoNames=attributes.pop("RedoNames", []),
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


def test_undo_state_dispatches_to_the_document(rpc_module) -> None:
    _install_document(rpc_module, UndoNames=["a", "b"], RedoNames=["x"])
    rpc = rpc_module.FreeCADRPC()

    result = rpc.get_undo_state("Doc")
    assert result["success"] is True
    assert result["undo_count"] == 2 and result["redo_count"] == 1
    assert result["undo_labels"] == ["b", "a"]


def test_undo_and_redo_dispatch_with_the_requested_steps(rpc_module) -> None:
    captured = {}

    def fake_undo(doc, steps):
        captured["undo"] = (doc.Name, steps)
        return {"success": True, "steps_applied": steps}

    def fake_redo(doc, steps):
        captured["redo"] = (doc.Name, steps)
        return {"success": True, "steps_applied": steps}

    monkeypatch_undo = captured
    rpc_module._undo_document = fake_undo
    rpc_module._redo_document = fake_redo
    _install_document(rpc_module)
    rpc = rpc_module.FreeCADRPC()

    assert rpc.undo("Doc", 3)["success"] is True
    assert monkeypatch_undo["undo"] == ("Doc", 3)
    assert rpc.redo("Doc")["success"] is True
    assert monkeypatch_undo["redo"] == ("Doc", 1)


def test_a_refusal_is_reported_rather_than_raised(rpc_module) -> None:
    _install_document(rpc_module, UndoNames=[], RedoNames=[])
    rpc = rpc_module.FreeCADRPC()

    result = rpc.undo("Doc")
    assert result["success"] is False
    assert result["code"] == "UNDO_UNAVAILABLE"
    assert "empty" in result["error"]


def test_undo_is_confined_to_the_listeners_own_documents(rpc_module) -> None:
    """Restricted mode: undo is scoped, but require_mutable still confines it."""
    _install_document(rpc_module, UndoNames=["a"], UndoMode=1)
    rpc = rpc_module.FreeCADRPC({"restricted_mode": True, "project_roots": []})

    # The stubbed document has no FileName and was not created by this
    # listener, so require_mutable refuses it -- the same guard edit_object
    # uses, which is what keeps a restricted listener in its own documents.
    # A refusal comes back as a denied result, not as a raised fault.
    result = rpc.undo("Doc")
    assert result["success"] is False
    assert result["code"] == "RESTRICTED_MODE"
    assert result["mutation_outcome"] == "not_started"


def test_undo_state_is_confined_to_the_listeners_own_documents(rpc_module) -> None:
    _install_document(rpc_module, UndoNames=["a"])
    rpc = rpc_module.FreeCADRPC({"restricted_mode": True, "project_roots": []})

    # Reading is not a mutation, but it is still confined: a document the
    # listener does not own is refused like everywhere else.
    result = rpc.get_undo_state("Doc")
    assert result["success"] is False
    assert result["code"] == "RESTRICTED_MODE"


def test_protocol_version_matches_the_addon_contract(rpc_module) -> None:
    from freecad_mcp.version import PROTOCOL_VERSION as SERVER_PROTOCOL

    assert rpc_module.PROTOCOL_VERSION == SERVER_PROTOCOL