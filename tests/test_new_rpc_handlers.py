"""RPC-handler tests for the protocol-7 additions (FreeCAD stubbed)."""

import types

import pytest
from xmlrpc.client import Fault

from test_rpc_handlers import rpc_module  # noqa: F401 - shared fixture


def _install_document(rpc_module, **attributes) -> types.SimpleNamespace:
    """Replace the stubbed getDocument with a configurable document."""
    doc = types.SimpleNamespace(
        Name="Doc",
        Objects=attributes.pop("objects", []),
        FileName=attributes.pop("FileName", ""),
        recompute=lambda: None,
        **attributes,
    )
    doc.getObject = lambda name: next(
        (obj for obj in doc.Objects if obj.Name == name), None
    )
    rpc_module.FreeCAD.getDocument = lambda name: doc if name == "Doc" else (_ for _ in ()).throw(NameError(name))
    return doc


def test_save_document_requires_an_existing_file(rpc_module) -> None:
    doc = _install_document(rpc_module)
    rpc = rpc_module.FreeCADRPC()
    result = rpc.save_document("Doc")
    assert result["success"] is False
    assert "save_document_as" in result["error"]

    saved = []
    doc.FileName = "/tmp/model.FCStd"
    doc.save = lambda: saved.append(doc.FileName)
    result = rpc.save_document("Doc")
    assert result["success"] is True
    assert result["file_name"] == "/tmp/model.FCStd"
    assert saved == ["/tmp/model.FCStd"]


def test_save_document_as_records_the_new_path(rpc_module) -> None:
    doc = _install_document(rpc_module)
    saved = []
    doc.saveAs = lambda path: (saved.append(path), setattr(doc, "FileName", path))
    rpc = rpc_module.FreeCADRPC()
    result = rpc.save_document_as("Doc", "/tmp/new.FCStd")
    assert result["success"] is True and saved == ["/tmp/new.FCStd"]
    result = rpc.save_document_as("Missing", "/tmp/x.FCStd")
    assert result["success"] is False and "not found" in result["error"]


def test_close_document_closes_through_freecad(rpc_module) -> None:
    _install_document(rpc_module)
    closed = []
    rpc_module.FreeCAD.closeDocument = lambda name: closed.append(name)
    rpc = rpc_module.FreeCADRPC()
    result = rpc.close_document("Doc")
    assert result["success"] is True and closed == ["Doc"]


def test_mass_properties_measure_shape_objects(rpc_module, monkeypatch) -> None:
    box = types.SimpleNamespace(Name="Box", TypeId="Part::Feature", Shape=object())
    plain = types.SimpleNamespace(Name="Note", TypeId="App::FeaturePython")
    _install_document(rpc_module, objects=[box, plain])
    monkeypatch.setattr(rpc_module, "_shape_report",
                        lambda shape: {"Volume": 8000.0})
    monkeypatch.setattr(rpc_module, "_interference_pairs",
                        lambda entries: [{"objects": [e[0] for e in entries]}])
    rpc = rpc_module.FreeCADRPC()
    result = rpc.get_mass_properties("Doc", check_interference=True)
    assert result["success"] is True
    assert result["measured"] == ["Box"]
    assert result["objects"]["Box"]["Volume"] == 8000.0
    assert "Note" not in result["objects"]
    assert result["interference"] == [{"objects": ["Box"]}]

    scoped = rpc.get_mass_properties("Doc", obj_names=["Box"])
    assert scoped["measured"] == ["Box"]
    with pytest.raises(Fault, match="not found"):
        rpc.get_mass_properties("Doc", obj_names=["Ghost"])


def test_mass_properties_without_shapes_says_so(rpc_module) -> None:
    _install_document(rpc_module, objects=[
        types.SimpleNamespace(Name="Note", TypeId="App::FeaturePython"),
    ])
    rpc = rpc_module.FreeCADRPC()
    result = rpc.get_mass_properties("Doc")
    assert result["success"] is True
    assert "No objects with a Shape" in result["message"]


def test_drawing_handlers_route_to_the_module(rpc_module, monkeypatch) -> None:
    page = types.SimpleNamespace(Name="Page", TypeId="TechDraw::DrawPage")
    _install_document(rpc_module, objects=[page])

    def get_object(name):
        return page if name == "Page" else None

    rpc_module.FreeCAD.getDocument("Doc").getObject = get_object
    created = {}
    monkeypatch.setattr(rpc_module, "_create_drawing_page",
                        lambda doc, page_name, template, views: created.update(
                            {"page_name": page_name, "template": template, "views": views})
                        or {"success": True, "page_name": "Page",
                            "template": "A3.svg", "views": ["Page_View"]})
    exported = {}
    monkeypatch.setattr(rpc_module, "_export_drawing_page",
                        lambda obj, fmt, path, doc: exported.update({"fmt": fmt, "path": path})
                        or {"success": True, "format": fmt, "path": path or "tmp",
                            "size": 10, "page_name": "Page"})
    rpc = rpc_module.FreeCADRPC()
    result = rpc.create_drawing_page("Doc", "Page", None, [{"object_name": "Box"}])
    assert result["success"] is True and created["views"] == [{"object_name": "Box"}]
    result = rpc.export_drawing("Doc", "Page", "dxf", "/tmp/p.dxf")
    assert result["success"] is True and exported == {"fmt": "dxf", "path": "/tmp/p.dxf"}

    # A non-page object must be rejected before any export runs.
    not_a_page = types.SimpleNamespace(Name="Box", TypeId="Part::Feature")
    rpc_module.FreeCAD.getDocument("Doc").getObject = lambda name: not_a_page
    result = rpc.export_drawing("Doc", "Box", "dxf")
    assert result["success"] is False
    assert "not a TechDraw::DrawPage" in result["error"]


def test_file_transfer_handlers_route_to_the_module(rpc_module, monkeypatch) -> None:
    _install_document(rpc_module)
    imported = {}
    monkeypatch.setattr(rpc_module, "_import_file_into",
                        lambda doc, path: imported.update({"path": path})
                        or [{"name": "Imported", "type_id": "Part::Feature"}])
    exported = {}
    monkeypatch.setattr(rpc_module, "_export_objects_from",
                        lambda doc, names, path, fmt: exported.update({"names": names, "fmt": fmt})
                        or {"success": True, "path": path, "size": 5,
                            "format": "step", "objects": names})
    rpc = rpc_module.FreeCADRPC()
    result = rpc.import_file("Doc", "/tmp/in.step")
    assert result["success"] is True and imported == {"path": "/tmp/in.step"}
    assert result["objects"] == [{"name": "Imported", "type_id": "Part::Feature"}]
    result = rpc.export_objects("Doc", ["Box"], "/tmp/out.step", None)
    assert result["success"] is True and exported == {"names": ["Box"], "fmt": None}


def test_spreadsheet_handlers_check_the_object_type(rpc_module, monkeypatch) -> None:
    sheet = types.SimpleNamespace(Name="Sheet", TypeId="Spreadsheet::Sheet")
    not_a_sheet = types.SimpleNamespace(Name="Box", TypeId="Part::Feature")

    class Doc:
        Name = "Doc"

        def __init__(self):
            self.objects = {"Sheet": sheet, "Box": not_a_sheet}

        def getObject(self, name):
            return self.objects.get(name)

        def recompute(self):
            pass

    doc = Doc()
    rpc_module.FreeCAD.getDocument = lambda name: doc if name == "Doc" else (_ for _ in ()).throw(NameError(name))
    read = {}
    monkeypatch.setattr(rpc_module, "_read_sheet",
                        lambda obj: read.update({"name": obj.Name})
                        or {"success": True, "sheet": obj.Name, "cells": {}})
    written = {}
    monkeypatch.setattr(rpc_module, "_write_cells",
                        lambda obj, cells: written.update({"cells": cells})
                        or {"success": True, "sheet": obj.Name, "updated": cells})
    rpc = rpc_module.FreeCADRPC()
    result = rpc.get_spreadsheet("Doc", "Sheet")
    assert result["success"] is True and read == {"name": "Sheet"}
    with pytest.raises(Fault, match="not a Spreadsheet::Sheet"):
        rpc.get_spreadsheet("Doc", "Box")
    result = rpc.set_spreadsheet("Doc", "Sheet", {"A1": 1})
    assert result["success"] is True and written == {"cells": {"A1": 1}}


def test_set_expression_sets_clears_and_reports_value(rpc_module) -> None:
    tracker = {"bound": [], "cleared": []}

    def set_expression(path, expression):  # noqa: N802 - FreeCAD API name
        tracker["bound"].append((path, expression))

    def clear_expression(path):  # noqa: N802 - FreeCAD API name
        tracker["cleared"].append(path)

    obj = types.SimpleNamespace(
        Name="Box", TypeId="Part::Box", Radius=10.0, ExpressionEngine=[],
        setExpression=set_expression, clearExpression=clear_expression,
    )
    _install_document(rpc_module)
    rpc_module.FreeCAD.getDocument("Doc").getObject = lambda name: obj if name == "Box" else None
    rpc = rpc_module.FreeCADRPC()
    result = rpc.set_expression("Doc", "Box", "Radius", "Sheet.width / 2")
    assert result["success"] is True
    assert tracker["bound"] == [("Radius", "Sheet.width / 2")]
    assert result["value"] == "10.0"
    result = rpc.set_expression("Doc", "Box", "Radius", "")
    assert result["success"] is True and result["cleared"] is True
    assert tracker["cleared"] == ["Radius"]
    result = rpc.set_expression("Doc", "Ghost", "Radius", "1")
    assert result["success"] is False and "not found" in result["error"]


@pytest.mark.parametrize("method,args", [
    ("create_drawing_page", ["Doc", "Page", None, []]),
    ("export_drawing", ["Doc", "Page", "dxf", None]),
    ("import_file", ["Doc", "/tmp/in.step"]),
    ("export_objects", ["Doc", ["Box"], "/tmp/out.step", None]),
    ("get_spreadsheet", ["Doc", "Sheet"]),
    ("set_spreadsheet", ["Doc", "Sheet", {"A1": 1}]),
    ("set_expression", ["Doc", "Box", "Radius", "1"]),
])
def test_restricted_listeners_block_protocol7_methods(rpc_module, method, args) -> None:
    rpc = rpc_module.FreeCADRPC({"restricted_mode": True})
    with pytest.raises(Fault, match="RESTRICTED_MODE"):
        getattr(rpc, method)(*args)


@pytest.mark.parametrize("method,args", [
    ("save_document", ["Doc"]),
    ("close_document", ["Doc"]),
    ("get_mass_properties", ["Doc"]),
])
def test_restricted_listeners_keep_scoped_protocol7_methods(
    rpc_module, monkeypatch, method, args
) -> None:
    _install_document(rpc_module)
    monkeypatch.setattr(rpc_module, "_shape_report", lambda shape: {})
    rpc = rpc_module.FreeCADRPC({"restricted_mode": True})
    # The document was not created by this listener, so the scope check refuses it.
    if method == "get_mass_properties":
        # Query methods surface the refusal as an RPC fault.
        with pytest.raises(Fault, match="restricted listener"):
            getattr(rpc, method)(*args)
    else:
        result = getattr(rpc, method)(*args)
        assert result["success"] is False
        assert result["code"] == "RESTRICTED_MODE"