"""RPC-handler tests for the protocol-11 additions (FreeCAD stubbed)."""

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


def test_create_body_dispatches_to_module(rpc_module, monkeypatch) -> None:
    captured = {}

    def fake(doc, name):
        captured.update(name=name)
        return {"success": True, "body_name": name, "type_id": "PartDesign::Body",
                "mutation_outcome": "completed"}

    monkeypatch.setattr(rpc_module, "_create_body", fake)
    _install_document(rpc_module)
    rpc = rpc_module.FreeCADRPC()
    result = rpc.create_body("Doc", "Body")
    assert result["success"] is True and result["body_name"] == "Body"
    assert captured == {"name": "Body"}


def test_create_pad_dispatches_to_module(rpc_module, monkeypatch) -> None:
    captured = {}

    def fake(doc, body_name, profile, length, reversed_, midplane, name):
        captured.update(body=body_name, profile=profile, length=length,
                        reversed=reversed_, midplane=midplane, name=name)
        return {"success": True, "feature_name": "Pad", "type_id": "PartDesign::Pad",
                "body_name": body_name, "profile": profile, "length": length,
                "reversed": reversed_, "midplane": midplane,
                "mutation_outcome": "completed"}

    monkeypatch.setattr(rpc_module, "_create_pad", fake)
    _install_document(rpc_module)
    rpc = rpc_module.FreeCADRPC()
    result = rpc.create_pad("Doc", "Body", "Sketch", 10.0, True, False)
    assert result["success"] is True and result["feature_name"] == "Pad"
    assert captured == {"body": "Body", "profile": "Sketch", "length": 10.0,
                        "reversed": True, "midplane": False, "name": None}


def test_create_pocket_dispatches_to_module(rpc_module, monkeypatch) -> None:
    captured = {}

    def fake(doc, body_name, profile, length, reversed_, midplane, name):
        captured.update(body=body_name, profile=profile, length=length)
        return {"success": True, "feature_name": "Pocket", "type_id": "PartDesign::Pocket",
                "body_name": body_name, "profile": profile, "length": length,
                "reversed": reversed_, "midplane": midplane,
                "mutation_outcome": "completed"}

    monkeypatch.setattr(rpc_module, "_create_pocket", fake)
    _install_document(rpc_module)
    rpc = rpc_module.FreeCADRPC()
    result = rpc.create_pocket("Doc", "Body", "Sketch", 5.0)
    assert result["success"] is True and result["feature_name"] == "Pocket"
    assert captured == {"body": "Body", "profile": "Sketch", "length": 5.0}


def test_create_revolution_dispatches_to_module(rpc_module, monkeypatch) -> None:
    captured = {}

    def fake(doc, body_name, profile, axis_name, angle, reversed_, midplane, name):
        captured.update(body=body_name, profile=profile, axis_name=axis_name, angle=angle)
        return {"success": True, "feature_name": "Revolution",
                "type_id": "PartDesign::Revolution", "body_name": body_name,
                "profile": profile, "axis": axis_name, "angle": angle,
                "mutation_outcome": "completed"}

    monkeypatch.setattr(rpc_module, "_create_revolution", fake)
    _install_document(rpc_module)
    rpc = rpc_module.FreeCADRPC()
    result = rpc.create_revolution("Doc", "Body", "Sketch")
    assert result["success"] is True and result["feature_name"] == "Revolution"
    assert captured["axis_name"] == "V_Axis" and captured["angle"] == 360.0


def test_create_pattern_dispatches_to_module(rpc_module, monkeypatch) -> None:
    captured = {}

    def fake(doc, body_name, pattern_type, originals, direction, axis,
             length, angle, occurrences, reversed_, name):
        captured.update(body=body_name, pattern_type=pattern_type,
                        originals=originals, direction=direction,
                        occurrences=occurrences)
        return {"success": True, "feature_name": "LinearPattern",
                "type_id": "PartDesign::LinearPattern", "body_name": body_name,
                "pattern_type": pattern_type, "originals": originals,
                "occurrences": occurrences, "length": length,
                "mutation_outcome": "completed"}

    monkeypatch.setattr(rpc_module, "_create_pattern", fake)
    _install_document(rpc_module)
    rpc = rpc_module.FreeCADRPC()
    result = rpc.create_pattern(
        "Doc", "Body", "linear", ["Boss"],
        direction={"object": "BossSketch", "subelement": "H_Axis"},
        length=20.0, occurrences=3)
    assert result["success"] is True and result["feature_name"] == "LinearPattern"
    assert captured["pattern_type"] == "linear" and captured["occurrences"] == 3
    assert captured["direction"] == {"object": "BossSketch", "subelement": "H_Axis"}


def test_measure_distance_dispatches_to_module(rpc_module, monkeypatch) -> None:
    captured = {}

    def fake(doc, object1, object2):
        captured.update(object1=object1, object2=object2)
        return {"success": True, "distance": 10.0, "object1": object1,
                "object2": object2, "closest_points": [[[0, 0, 0], [10, 0, 0]]]}

    monkeypatch.setattr(rpc_module, "_measure_distance", fake)
    _install_document(rpc_module)
    rpc = rpc_module.FreeCADRPC()
    result = rpc.measure_distance("Doc", "B1", "B2")
    assert result["success"] is True and result["distance"] == 10.0
    assert captured == {"object1": "B1", "object2": "B2"}


def test_measure_angle_dispatches_to_module(rpc_module, monkeypatch) -> None:
    captured = {}

    def fake(doc, object1, object2, sub1, sub2):
        captured.update(object1=object1, object2=object2, sub1=sub1, sub2=sub2)
        return {"success": True, "angle_degrees": 45.0,
                "object1": {"name": object1, "reference": "Face0 (default)",
                            "direction": [0.0, 0.0, 1.0]},
                "object2": {"name": object2, "reference": "Face0 (default)",
                            "direction": [0.7, 0.0, 0.7]}}

    monkeypatch.setattr(rpc_module, "_measure_angle", fake)
    _install_document(rpc_module)
    rpc = rpc_module.FreeCADRPC()
    result = rpc.measure_angle("Doc", "B1", "B2")
    assert result["success"] is True and result["angle_degrees"] == 45.0
    assert captured == {"object1": "B1", "object2": "B2", "sub1": None, "sub2": None}


def test_access_policy_classifies_protocol11_methods(rpc_module) -> None:
    blocked = {"create_body", "create_pad", "create_pocket", "create_revolution",
               "create_pattern"}
    scoped = {"measure_distance", "measure_angle"}
    assert blocked <= rpc_module.BLOCKED_METHODS
    assert scoped <= rpc_module.SCOPED_METHODS
    assert blocked.isdisjoint(rpc_module.SCOPED_METHODS)
    assert scoped.isdisjoint(rpc_module.BLOCKED_METHODS)


@pytest.mark.parametrize("method,args", [
    ("create_body", ["Doc", "Body"]),
    ("create_pad", ["Doc", "Body", "Sketch", 10.0]),
    ("create_pocket", ["Doc", "Body", "Sketch", 5.0]),
    ("create_revolution", ["Doc", "Body", "Sketch"]),
    ("create_pattern", ["Doc", "Body", "linear", ["Boss"]]),
])
def test_restricted_blocks_protocol11_part_design_methods(rpc_module, method, args) -> None:
    rpc = rpc_module.FreeCADRPC({"restricted_mode": True})
    with pytest.raises(Fault) as exc_info:
        getattr(rpc, method)(*args)
    assert exc_info.value.faultCode == 403
    assert "RESTRICTED_MODE" in exc_info.value.faultString


@pytest.mark.parametrize("method,args", [
    ("measure_distance", ["Doc", "B1", "B2"]),
    ("measure_angle", ["Doc", "B1", "B2", None, None]),
])
def test_restricted_admits_protocol11_measurements(rpc_module, monkeypatch, method, args) -> None:
    # Scoped read-only measurements must reach the module function under
    # restricted mode (the document must simply be in scope).
    monkeypatch.setattr(rpc_module, "_measure_distance",
                        lambda *_a: {"success": True, "distance": 1.0,
                                     "mutation_outcome": "completed"})
    monkeypatch.setattr(rpc_module, "_measure_angle",
                        lambda *_a: {"success": True, "angle_degrees": 1.0,
                                     "mutation_outcome": "completed"})
    doc = _install_document(rpc_module, objects=[
        types.SimpleNamespace(Name="B1", TypeId="Part::Box"),
        types.SimpleNamespace(Name="B2", TypeId="Part::Box"),
    ])
    rpc = rpc_module.FreeCADRPC({"restricted_mode": True})
    rpc._policy.created.append(doc)
    result = getattr(rpc, method)(*args)
    assert result["success"] is True, result