"""RPC-handler tests for the protocol-9 additions (FreeCAD stubbed)."""

import types
from xmlrpc.client import Fault

import pytest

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


def test_add_drawing_dimension_dispatches_to_module(rpc_module, monkeypatch) -> None:
    captured = {}

    def fake(doc, page_name, view_name, dim_type, references, *rest):
        captured.update(page=page_name, view=view_name, type=dim_type, refs=references)
        return {"success": True, "dimension_name": "Dim", "type": dim_type,
                "references": references, "page_name": page_name, "view_name": view_name,
                "mutation_outcome": "completed"}

    monkeypatch.setattr(rpc_module, "_add_drawing_dimension", fake)
    _install_document(rpc_module)
    rpc = rpc_module.FreeCADRPC()
    result = rpc.add_drawing_dimension("Doc", "Page", "View", "Distance",
                                       ["Vertex0", "Vertex1"])
    assert result["success"] is True and result["dimension_name"] == "Dim"
    assert captured == {"page": "Page", "view": "View", "type": "Distance",
                        "refs": ["Vertex0", "Vertex1"]}


def test_add_drawing_annotation_dispatches_to_module(rpc_module, monkeypatch) -> None:
    captured = {}

    def fake(doc, page_name, text, x, y, text_size):
        captured.update(page=page_name, text=text)
        return {"success": True, "annotation_names": ["Note"], "lines": [text],
                "page_name": page_name, "mutation_outcome": "completed"}

    monkeypatch.setattr(rpc_module, "_add_drawing_annotation", fake)
    _install_document(rpc_module)
    rpc = rpc_module.FreeCADRPC()
    result = rpc.add_drawing_annotation("Doc", "Page", "note")
    assert result["success"] is True and result["annotation_names"] == ["Note"]
    assert captured == {"page": "Page", "text": "note"}


def test_create_sketch_dispatches_to_module(rpc_module, monkeypatch) -> None:
    captured = {}

    def fake(doc, name, geometry, constraints, attachment, body_name=None):
        captured.update(name=name, geometry=geometry, body_name=body_name)
        return {"success": True, "sketch_name": "Sketch", "geometry_count": len(geometry),
                "constraint_count": 0, "fully_constrained": False, "dof": 4,
                "solve_status": 0, "body_name": None, "mutation_outcome": "completed"}

    monkeypatch.setattr(rpc_module, "_create_sketch", fake)
    _install_document(rpc_module)
    rpc = rpc_module.FreeCADRPC()
    geo = [{"type": "line", "start": [0, 0], "end": [1, 1]}]
    result = rpc.create_sketch("Doc", "Sketch", geo)
    assert result["success"] is True and result["sketch_name"] == "Sketch"
    assert captured == {"name": "Sketch", "geometry": geo, "body_name": None}


def test_create_assembly_dispatches_to_module(rpc_module, monkeypatch) -> None:
    captured = {}

    def fake(doc, name, members):
        captured.update(name=name, members=members)
        return {"success": True, "assembly_name": name, "members": members or [],
                "mutation_outcome": "completed"}

    monkeypatch.setattr(rpc_module, "_create_assembly", fake)
    _install_document(rpc_module)
    rpc = rpc_module.FreeCADRPC()
    result = rpc.create_assembly("Doc", "Asm", ["Box"])
    assert result["success"] is True and result["assembly_name"] == "Asm"
    assert captured == {"name": "Asm", "members": ["Box"]}


def test_create_link_dispatches_to_module(rpc_module, monkeypatch) -> None:
    captured = {}

    def fake(doc, name, linked_object, position, rotation, scale):
        captured.update(name=name, linked=linked_object, position=position)
        return {"success": True, "link_name": name, "linked_object": linked_object,
                "mutation_outcome": "completed"}

    monkeypatch.setattr(rpc_module, "_create_link", fake)
    _install_document(rpc_module)
    rpc = rpc_module.FreeCADRPC()
    result = rpc.create_link("Doc", "Link", "Box", position=[1, 2, 3])
    assert result["success"] is True and result["link_name"] == "Link"
    assert captured == {"name": "Link", "linked": "Box", "position": [1, 2, 3]}


def test_set_placement_dispatches_to_module(rpc_module, monkeypatch) -> None:
    captured = {}

    def fake(doc, obj_name, position, rotation):
        captured.update(obj=obj_name, position=position, rotation=rotation)
        return {"success": True, "object": obj_name,
                "placement": {"base": [1.0, 2.0, 3.0], "rotation_axis": [0.0, 0.0, 1.0],
                              "rotation_angle_deg": 0.0},
                "mutation_outcome": "completed"}

    monkeypatch.setattr(rpc_module, "_set_placement", fake)
    _install_document(rpc_module)
    rpc = rpc_module.FreeCADRPC()
    result = rpc.set_placement("Doc", "Box", position=[1, 2, 3])
    assert result["success"] is True and result["object"] == "Box"
    assert captured == {"obj": "Box", "position": [1, 2, 3], "rotation": None}


def test_access_policy_classifies_protocol9_methods(rpc_module) -> None:
    blocked = {"add_drawing_dimension", "add_drawing_annotation",
               "create_sketch", "create_assembly", "create_link"}
    assert blocked <= rpc_module.BLOCKED_METHODS
    assert "set_placement" in rpc_module.SCOPED_METHODS
    assert blocked.isdisjoint(rpc_module.SCOPED_METHODS)
    assert rpc_module.BLOCKED_METHODS.isdisjoint(rpc_module.SCOPED_METHODS)


@pytest.mark.parametrize("method,args", [
    ("add_drawing_dimension", ["Doc", "Page", "View", "Distance", ["Vertex0", "Vertex1"]]),
    ("add_drawing_annotation", ["Doc", "Page", "note"]),
    ("create_sketch", ["Doc", "Sketch", [{"type": "line", "start": [0, 0], "end": [1, 1]}]]),
    ("create_assembly", ["Doc", "Asm"]),
    ("create_link", ["Doc", "Link", "Box"]),
])
def test_restricted_blocks_protocol9_creation_methods(rpc_module, method, args) -> None:
    rpc = rpc_module.FreeCADRPC({"restricted_mode": True})
    with pytest.raises(Fault) as exc_info:
        getattr(rpc, method)(*args)
    assert exc_info.value.faultCode == 403
    assert "RESTRICTED_MODE" in exc_info.value.faultString