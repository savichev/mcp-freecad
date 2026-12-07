"""RPC-handler tests for the protocol-10 additions (FreeCAD stubbed)."""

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
    rpc_module.FreeCAD.getDocument = lambda name: (
        doc if name == "Doc" else (_ for _ in ()).throw(NameError(name))
    )
    return doc


def test_boolean_operation_dispatches_to_module(rpc_module, monkeypatch) -> None:
    captured = {}

    def fake(doc, operation, objects, name):
        captured.update(operation=operation, objects=objects, name=name)
        return {"success": True, "object_name": "Fuse", "type_id": "Part::MultiFuse",
                "operation": operation, "inputs": objects,
                "mutation_outcome": "completed"}

    monkeypatch.setattr(rpc_module, "_boolean_operation", fake)
    _install_document(rpc_module)
    rpc = rpc_module.FreeCADRPC()
    result = rpc.boolean_operation("Doc", "fuse", ["A", "B"])
    assert result["success"] is True and result["object_name"] == "Fuse"
    assert captured == {"operation": "fuse", "objects": ["A", "B"], "name": None}


def test_fillet_dispatches_to_module(rpc_module, monkeypatch) -> None:
    captured = {}

    def fake(doc, object_name, edges, radius, radius2, name):
        captured.update(obj=object_name, edges=edges, radius=radius,
                        radius2=radius2, name=name)
        return {"success": True, "object_name": "Box_Fillet", "type_id": "Part::Fillet",
                "base": object_name, "edges": edges, "radius": radius,
                "mutation_outcome": "completed"}

    monkeypatch.setattr(rpc_module, "_fillet", fake)
    _install_document(rpc_module)
    rpc = rpc_module.FreeCADRPC()
    result = rpc.fillet("Doc", "Box", [0, 1], 2.0)
    assert result["success"] is True and result["object_name"] == "Box_Fillet"
    assert captured == {"obj": "Box", "edges": [0, 1], "radius": 2.0,
                        "radius2": None, "name": None}


def test_chamfer_dispatches_to_module(rpc_module, monkeypatch) -> None:
    captured = {}

    def fake(doc, object_name, edges, distance, distance2, name):
        captured.update(obj=object_name, edges=edges, distance=distance,
                        distance2=distance2, name=name)
        return {"success": True, "object_name": "Box_Chamfer",
                "type_id": "Part::Chamfer", "base": object_name, "edges": edges,
                "distance": distance, "mutation_outcome": "completed"}

    monkeypatch.setattr(rpc_module, "_chamfer", fake)
    _install_document(rpc_module)
    rpc = rpc_module.FreeCADRPC()
    result = rpc.chamfer("Doc", "Box", [2], 1.5)
    assert result["success"] is True and result["object_name"] == "Box_Chamfer"
    assert captured == {"obj": "Box", "edges": [2], "distance": 1.5,
                        "distance2": None, "name": None}


def test_add_drawing_section_dispatches_to_module(rpc_module, monkeypatch) -> None:
    captured = {}

    def fake(doc, page_name, base_view_name, direction, origin, symbol,
             section_direction, x, y, scale):
        captured.update(page=page_name, view=base_view_name, direction=direction,
                        origin=origin, symbol=symbol,
                        section_direction=section_direction)
        return {"success": True, "section_name": "Section",
                "base_view": base_view_name, "page_name": page_name,
                "mutation_outcome": "completed"}

    monkeypatch.setattr(rpc_module, "_add_drawing_section_view", fake)
    _install_document(rpc_module)
    rpc = rpc_module.FreeCADRPC()
    result = rpc.add_drawing_section(
        "Doc", "Page", "View", {"x": 0, "y": 1, "z": 0}, {"x": 0, "y": 0, "z": 0},
        symbol="A",
    )
    assert result["success"] is True and result["section_name"] == "Section"
    assert captured["page"] == "Page" and captured["view"] == "View"
    assert captured["symbol"] == "A" and captured["section_direction"] is None


def test_add_drawing_bom_dispatches_to_module(rpc_module, monkeypatch) -> None:
    captured = {}

    def fake(doc, page_name, items, x, y, sheet_name):
        captured.update(page=page_name, items=items, sheet_name=sheet_name)
        return {"success": True, "bom_view_name": "BOM", "sheet_name": "Sheet",
                "rows": len(items or []) or 1, "page_name": page_name,
                "mutation_outcome": "completed"}

    monkeypatch.setattr(rpc_module, "_add_drawing_bom", fake)
    _install_document(rpc_module)
    rpc = rpc_module.FreeCADRPC()
    result = rpc.add_drawing_bom("Doc", "Page")
    assert result["success"] is True and result["bom_view_name"] == "BOM"
    assert captured == {"page": "Page", "items": None, "sheet_name": None}


def test_access_policy_classifies_protocol10_methods(rpc_module) -> None:
    scoped = {"boolean_operation", "fillet", "chamfer"}
    blocked = {"add_drawing_section", "add_drawing_bom"}
    assert scoped <= rpc_module.SCOPED_METHODS
    assert blocked <= rpc_module.BLOCKED_METHODS
    assert scoped.isdisjoint(rpc_module.BLOCKED_METHODS)
    assert blocked.isdisjoint(rpc_module.SCOPED_METHODS)


@pytest.mark.parametrize("method,args", [
    ("add_drawing_section",
     ["Doc", "Page", "View", {"x": 0, "y": 1, "z": 0}, {"x": 0, "y": 0, "z": 0}]),
    ("add_drawing_bom", ["Doc", "Page"]),
])
def test_restricted_blocks_protocol10_drawing_methods(rpc_module, method, args) -> None:
    rpc = rpc_module.FreeCADRPC({"restricted_mode": True})
    with pytest.raises(Fault) as exc_info:
        getattr(rpc, method)(*args)
    assert exc_info.value.faultCode == 403
    assert "RESTRICTED_MODE" in exc_info.value.faultString


@pytest.mark.parametrize("method,args", [
    ("boolean_operation", ["Doc", "fuse", ["A", "B"]]),
    ("fillet", ["Doc", "Box", [0], 2.0]),
    ("chamfer", ["Doc", "Box", [0], 1.0]),
])
def test_restricted_admits_solid_modelling_methods(rpc_module, monkeypatch, method, args) -> None:
    # Scoped methods must reach the module function under restricted mode
    # (require_mutable passes for a document of native primitives).
    monkeypatch.setattr(rpc_module, "_boolean_operation",
                        lambda *_a: {"success": True, "object_name": "X",
                                     "mutation_outcome": "completed"})
    monkeypatch.setattr(rpc_module, "_fillet",
                        lambda *_a: {"success": True, "object_name": "X",
                                     "mutation_outcome": "completed"})
    monkeypatch.setattr(rpc_module, "_chamfer",
                        lambda *_a: {"success": True, "object_name": "X",
                                     "mutation_outcome": "completed"})
    doc = _install_document(rpc_module, objects=[types.SimpleNamespace(
        Name="Box", TypeId="Part::Box")])
    rpc = rpc_module.FreeCADRPC({"restricted_mode": True})
    # Register the scratch document with the listener so its scope check passes.
    rpc._policy.created.append(doc)
    result = getattr(rpc, method)(*args)
    assert result["success"] is True, result