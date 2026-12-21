"""RPC-handler tests for the protocol-21 diff_models addition (FreeCAD stubbed)."""

import types

from test_rpc_handlers import rpc_module  # noqa: F401 - shared fixture


def _install_documents(rpc_module, docs: dict[str, types.SimpleNamespace]) -> None:
    """Replace the stubbed getDocument with a configurable document map."""
    for name, doc in docs.items():
        doc.getObject = lambda obj_name, _doc=doc: next(
            (obj for obj in _doc.Objects if obj.Name == obj_name), None
        )

    def get_document(name: str):
        if name not in docs:
            raise NameError(name)
        return docs[name]

    rpc_module.FreeCAD.getDocument = get_document


def _document(name: str, **attributes) -> types.SimpleNamespace:
    doc = types.SimpleNamespace(
        Name=name,
        Objects=attributes.pop("objects", []),
        FileName=attributes.pop("FileName", ""),
        recompute=attributes.pop("recompute", lambda: 0),
        **attributes,
    )
    return doc


def test_diff_models_dispatches_the_two_documents(rpc_module) -> None:
    captured = {}

    def fake_diff(doc, other, objects):
        captured["args"] = (doc.Name, other.Name, objects)
        return {"success": True, "identical": True, "summary": {"compared": 0}}

    rpc_module._diff_models = fake_diff
    _install_documents(rpc_module, {"Cur": _document("Cur"),
                                    "Ref": _document("Ref")})
    rpc = rpc_module.FreeCADRPC()

    result = rpc.diff_models("Cur", other_doc="Ref", objects=["Box"])
    assert result["success"] is True
    assert captured["args"] == ("Cur", "Ref", ["Box"])


def test_diff_models_loads_a_file_reference_and_closes_it(rpc_module) -> None:
    captured = {}
    closed: list[str] = []

    def fake_diff(doc, other, objects):
        captured["args"] = (doc.Name, other.Name, objects)
        return {"success": True, "identical": False, "summary": {}}

    rpc_module._diff_models = fake_diff
    loaded = _document("Loaded", FileName="/models/ref.FCStd")
    _install_documents(rpc_module, {"Cur": _document("Cur")})
    rpc_module.FreeCAD.listDocuments = lambda: ["Cur"]
    rpc_module.FreeCAD.openDocument = lambda path: loaded
    rpc_module.FreeCAD.closeDocument = lambda name: closed.append(name)
    rpc = rpc_module.FreeCADRPC()

    result = rpc.diff_models("Cur", file_path="/models/ref.FCStd")
    assert result["success"] is True
    assert captured["args"] == ("Cur", "Loaded", None)
    assert result["reference"] == {"kind": "file", "path": "/models/ref.FCStd",
                                   "name": "Loaded"}
    assert closed == ["Loaded"], "the temporary document must be closed"


def test_diff_models_keeps_an_already_open_reference(rpc_module) -> None:
    closed: list[str] = []

    rpc_module._diff_models = lambda doc, other, objects: {
        "success": True, "summary": {}}
    loaded = _document("Loaded", FileName="/models/ref.FCStd")
    _install_documents(rpc_module, {"Cur": _document("Cur")})
    rpc_module.FreeCAD.listDocuments = lambda: ["Cur", "Loaded"]
    rpc_module.FreeCAD.openDocument = lambda path: loaded
    rpc_module.FreeCAD.closeDocument = lambda name: closed.append(name)
    rpc = rpc_module.FreeCADRPC()

    result = rpc.diff_models("Cur", file_path="/models/ref.FCStd")
    assert result["success"] is True
    assert closed == [], "an already-open document must not be closed"


def test_diff_models_refuses_a_name_colliding_reference(rpc_module) -> None:
    rpc_module._diff_models = lambda doc, other, objects: {
        "success": True, "summary": {}}
    _install_documents(rpc_module, {"Cur": _document("Cur")})
    rpc_module.FreeCAD.listDocuments = lambda: ["Cur"]
    rpc_module.FreeCAD.openDocument = lambda path: _document("Cur")
    rpc = rpc_module.FreeCADRPC()

    result = rpc.diff_models("Cur", file_path="/models/cur.FCStd")
    assert result["success"] is False
    assert "collides" in result["error"]


def test_diff_models_reports_the_argument_guards(rpc_module) -> None:
    _install_documents(rpc_module, {"Cur": _document("Cur"),
                                    "Ref": _document("Ref")})
    rpc = rpc_module.FreeCADRPC()

    neither = rpc.diff_models("Cur")
    assert neither["success"] is False
    assert "Provide other_doc" in neither["error"]

    both = rpc.diff_models("Cur", other_doc="Ref", file_path="/x.FCStd")
    assert both["success"] is False
    assert "not both" in both["error"]

    missing = rpc.diff_models("Cur", other_doc="Ghost")
    assert missing["success"] is False
    assert "Ghost" in missing["error"]

    same = rpc.diff_models("Cur", other_doc="Cur")
    assert same["success"] is False
    assert "must differ" in same["error"]

    bad_path = rpc.diff_models("Cur", file_path="   ")
    assert bad_path["success"] is False
    assert "non-empty path" in bad_path["error"]


def test_diff_models_reports_an_unopenable_file(rpc_module) -> None:
    def fail_open(path):
        raise RuntimeError("file is locked")

    _install_documents(rpc_module, {"Cur": _document("Cur")})
    rpc_module.FreeCAD.listDocuments = lambda: ["Cur"]
    rpc_module.FreeCAD.openDocument = fail_open
    rpc = rpc_module.FreeCADRPC()

    result = rpc.diff_models("Cur", file_path="/models/bad.FCStd")
    assert result["success"] is False
    assert "Cannot open" in result["error"]
    assert "file is locked" in result["error"]


def test_diff_models_stays_confined_to_the_listeners_own_documents(rpc_module) -> None:
    _install_documents(rpc_module, {"Cur": _document("Cur")})
    rpc = rpc_module.FreeCADRPC({"restricted_mode": True, "project_roots": []})

    # diff_models is scoped, but the stub document is unsaved and was not
    # created by this listener, so require_document refuses it -- as a denied
    # result, not a raised fault.
    result = rpc.diff_models("Cur", other_doc="Cur")
    assert result["success"] is False
    assert result["code"] == "RESTRICTED_MODE"
    assert result["mutation_outcome"] == "not_started"


def test_diff_models_refuses_file_loading_in_restricted_mode(rpc_module, tmp_path) -> None:
    model = tmp_path / "Cur.FCStd"
    model.touch()
    _install_documents(rpc_module, {"Cur": _document("Cur", FileName=str(model))})
    rpc = rpc_module.FreeCADRPC({"restricted_mode": True,
                                 "project_roots": [str(tmp_path)]})

    # The document itself passes require_document, but loading any model file
    # is filesystem access and stays out of restricted mode like import_file.
    result = rpc.diff_models("Cur", file_path=str(tmp_path / "ref.FCStd"))
    assert result["success"] is False
    assert result["code"] == "RESTRICTED_MODE"
    assert "restricted mode" in result["error"]


def test_protocol_version_matches_the_addon_contract(rpc_module) -> None:
    from freecad_mcp.version import PROTOCOL_VERSION as SERVER_PROTOCOL

    assert rpc_module.PROTOCOL_VERSION == SERVER_PROTOCOL