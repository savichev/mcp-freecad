"""RPC-handler tests for the protocol-8 additions (FreeCAD stubbed)."""

import types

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


def test_find_objects_returns_filtered_matches(rpc_module) -> None:
    box = types.SimpleNamespace(Name="Box", TypeId="Part::Box", Label="Box",
                                Shape=types.SimpleNamespace(Volume=8000.0))
    cyl = types.SimpleNamespace(Name="Cyl", TypeId="Part::Cylinder", Label="Cyl",
                                Shape=types.SimpleNamespace(Volume=500.0))
    _install_document(rpc_module, objects=[box, cyl])
    rpc = rpc_module.FreeCADRPC()
    result = rpc.find_objects("Doc", type_id="Part::Box")
    assert result["success"] is True
    assert [m["name"] for m in result["matches"]] == ["Box"]
    assert result["count"] == 1
    assert rpc.find_objects("Doc")["count"] == 2


def test_set_appearance_updates_viewobject(rpc_module) -> None:
    view = types.SimpleNamespace(ShapeColor=None, Transparency=None,
                                 LineColor=None, LineWidth=None)
    box = types.SimpleNamespace(Name="Box", TypeId="Part::Box", Label="Box",
                                ViewObject=view)
    _install_document(rpc_module, objects=[box])
    rpc = rpc_module.FreeCADRPC()
    result = rpc.set_appearance("Doc", "Box", color=[1.0, 0.0, 0.0], transparency=40)
    assert result["success"] is True
    assert result["changed"] == ["ShapeColor", "Transparency"]
    assert view.ShapeColor == (1.0, 0.0, 0.0, 1.0)
    assert view.Transparency == 40.0


def test_set_appearance_requires_at_least_one_field(rpc_module) -> None:
    box = types.SimpleNamespace(Name="Box", TypeId="Part::Box", Label="Box",
                                ViewObject=types.SimpleNamespace())
    _install_document(rpc_module, objects=[box])
    rpc = rpc_module.FreeCADRPC()
    result = rpc.set_appearance("Doc", "Box")
    assert result["success"] is False
    assert "At least one" in result["error"]


def test_create_array_dispatches_to_module(rpc_module, monkeypatch) -> None:
    captured = {}

    def fake_create_array(doc, base_name, array_type, *args, **kwargs):
        captured["base_name"] = base_name
        captured["array_type"] = array_type
        return {"success": True, "array_name": "Array",
                "type_id": "Part::FeaturePython", "array_type": array_type,
                "elements": 6, "fuse": False, "mutation_outcome": "completed"}

    monkeypatch.setattr(rpc_module, "_create_draft_array", fake_create_array)
    box = types.SimpleNamespace(Name="Box", TypeId="Part::Box", Label="Box")
    _install_document(rpc_module, objects=[box])
    rpc = rpc_module.FreeCADRPC()
    result = rpc.create_array("Doc", "Box", array_type="linear", count_x=3, count_y=2)
    assert result["success"] is True
    assert result["elements"] == 6
    assert captured == {"base_name": "Box", "array_type": "linear"}


def test_access_policy_classifies_protocol8_methods(rpc_module) -> None:
    assert "create_array" in rpc_module.BLOCKED_METHODS
    assert "find_objects" in rpc_module.SCOPED_METHODS
    assert "set_appearance" in rpc_module.SCOPED_METHODS
    assert rpc_module.BLOCKED_METHODS.isdisjoint(rpc_module.SCOPED_METHODS)