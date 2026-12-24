"""RPC-handler tests for the protocol-31 printability addition."""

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


def test_check_printability_dispatches_parameters(rpc_module) -> None:
    captured = {}

    def fake_check(doc, object_names, overhang_angle, min_wall_thickness,
                   max_thickness_samples):
        # The scoped-family helper resolves the document and passes the
        # object (not its name) to the module, like check_mesh.
        captured["args"] = (doc.Name, object_names, overhang_angle,
                            min_wall_thickness, max_thickness_samples)
        return {"success": True, "verdict": "pass", "objects_checked": 0}

    rpc_module._check_printability = fake_check
    _install_document(rpc_module)
    rpc = rpc_module.FreeCADRPC()

    assert rpc.check_printability(
        "Doc", object_names=["A"], overhang_angle=30.0,
        min_wall_thickness=1.0, max_thickness_samples=10)["success"] is True
    assert captured["args"] == ("Doc", ["A"], 30.0, 1.0, 10)

    assert rpc.check_printability("Doc")["success"] is True
    assert captured["args"] == ("Doc", None, 45.0, 0.0, 120)


def test_slice_model_dispatches_parameters(rpc_module) -> None:
    captured = {}

    def fake_slice(doc, object_name, height, fmt, path):
        captured["args"] = (doc.Name, object_name, height, fmt, path)
        return {"success": True}

    rpc_module._slice_model = fake_slice
    _install_document(rpc_module)
    rpc = rpc_module.FreeCADRPC()

    assert rpc.slice_model("Doc", "Part", 5.0, "svg",
                           "/tmp/x.svg")["success"] is True
    assert captured["args"] == ("Doc", "Part", 5.0, "svg", "/tmp/x.svg")

    assert rpc.slice_model("Doc", "Part", 2.5)["success"] is True
    assert captured["args"] == ("Doc", "Part", 2.5, "dxf", None)


def test_printability_methods_report_missing_document(rpc_module) -> None:
    # The GUI helper looks the document up (scoped-family contract) and the
    # missing document never reaches the module.
    _install_document(rpc_module)
    rpc = rpc_module.FreeCADRPC()

    result = rpc.check_printability("Ghost")
    assert result["success"] is False
    assert "Ghost" in result["error"]

    result = rpc.slice_model("Ghost", "Part", 5.0)
    assert result["success"] is False
    assert "Ghost" in result["error"]


def test_slice_model_propagates_helper_errors(rpc_module) -> None:
    def fake_slice(doc, object_name, height, fmt, path):
        raise ValueError("Object 'Ghost' not found in document 'Doc'.")

    rpc_module._slice_model = fake_slice
    _install_document(rpc_module)
    rpc = rpc_module.FreeCADRPC()

    result = rpc.slice_model("Doc", "Ghost", 5.0)
    assert result["success"] is False
    assert "Ghost" in result["error"]


def test_printability_methods_stay_confined_to_the_listeners_own_documents(
        rpc_module) -> None:
    _install_document(rpc_module)
    rpc = rpc_module.FreeCADRPC({"restricted_mode": True, "project_roots": []})

    # Both methods are scoped, but the stub document is unsaved and was not
    # created by this listener, so the guards refuse it -- as denied results,
    # not raised faults.
    for call in (lambda: rpc.check_printability("Doc"),
                 lambda: rpc.slice_model("Doc", "Part", 5.0)):
        result = call()
        assert result["success"] is False
        assert result["code"] == "RESTRICTED_MODE"
        assert result["mutation_outcome"] == "not_started"


def test_protocol_version_matches_the_addon_contract(rpc_module) -> None:
    from freecad_mcp.version import PROTOCOL_VERSION as SERVER_PROTOCOL

    assert rpc_module.PROTOCOL_VERSION == SERVER_PROTOCOL