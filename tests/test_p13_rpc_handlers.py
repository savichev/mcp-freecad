"""RPC-handler tests for the protocol-13 additions (FreeCAD stubbed)."""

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


def test_fem_mesh_dispatches_to_module(rpc_module, monkeypatch) -> None:
    captured = {}

    def fake(doc_name, mesh_name, target_name, element_size, order, analysis_name):
        captured.update(doc_name=doc_name, mesh_name=mesh_name,
                        target_name=target_name, element_size=element_size,
                        order=order, analysis_name=analysis_name)
        return {"success": True, "mesh_object": mesh_name,
                "target_object": target_name, "node_count": 1234,
                "volume_element_count": 2000, "mutation_outcome": "completed"}

    monkeypatch.setattr(rpc_module, "_fem_mesh", fake)
    _install_document(rpc_module)
    rpc = rpc_module.FreeCADRPC()
    result = rpc.fem_mesh("Doc", "MeshGmsh", "Box", element_size=2.5,
                          order="2nd", analysis_name="Analysis")
    assert result["success"] is True and result["node_count"] == 1234
    assert captured == {"doc_name": "Doc", "mesh_name": "MeshGmsh",
                        "target_name": "Box", "element_size": 2.5,
                        "order": "2nd", "analysis_name": "Analysis"}


def test_access_policy_classifies_protocol13_methods(rpc_module) -> None:
    # FEM meshing shells out to Gmsh and creates analysis objects: blocked,
    # like the rest of the FEM family.
    assert "fem_mesh" in rpc_module.BLOCKED_METHODS
    assert "fem_mesh" not in rpc_module.SCOPED_METHODS


@pytest.mark.parametrize("method,args", [
    ("fem_mesh", ["Doc", "MeshGmsh", "Box"]),
])
def test_restricted_blocks_protocol13_methods(rpc_module, method, args) -> None:
    rpc = rpc_module.FreeCADRPC({"restricted_mode": True})
    with pytest.raises(Fault) as exc_info:
        getattr(rpc, method)(*args)
    assert exc_info.value.faultCode == 403
    assert "RESTRICTED_MODE" in exc_info.value.faultString

def test_create_joint_dispatches_to_module(rpc_module, monkeypatch) -> None:
    captured = {}

    def fake(doc_name, name, joint_type, reference1, reference2, assembly_name):
        captured.update(doc_name=doc_name, name=name, joint_type=joint_type,
                        reference1=reference1, reference2=reference2,
                        assembly_name=assembly_name)
        return {"success": True, "joint_name": name, "joint_type": joint_type,
                "assembly": "Assembly", "mutation_outcome": "completed"}

    monkeypatch.setattr(rpc_module, "_create_joint", fake)
    _install_document(rpc_module)
    rpc = rpc_module.FreeCADRPC()
    result = rpc.create_joint(
        "Doc", "Joint", "Fixed",
        {"object": "Box1", "element": "Face1", "vertex": "Vertex1"},
        {"object": "Box2", "element": "Face1", "vertex": "Vertex1"},
    )
    assert result["success"] is True and result["joint_name"] == "Joint"
    assert captured["joint_type"] == "Fixed"
    assert captured["reference1"]["object"] == "Box1"
    assert captured["assembly_name"] is None


def test_ground_component_dispatches_to_module(rpc_module, monkeypatch) -> None:
    captured = {}

    def fake(doc_name, object_name, assembly_name):
        captured.update(doc_name=doc_name, object_name=object_name,
                        assembly_name=assembly_name)
        return {"success": True, "ground_object": "Box1_Grounded",
                "grounded_object": object_name, "assembly": "Assembly",
                "mutation_outcome": "completed"}

    monkeypatch.setattr(rpc_module, "_ground_component", fake)
    _install_document(rpc_module)
    rpc = rpc_module.FreeCADRPC()
    result = rpc.ground_component("Doc", "Box1")
    assert result["success"] is True and result["grounded_object"] == "Box1"
    assert captured == {"doc_name": "Doc", "object_name": "Box1", "assembly_name": None}


def test_solve_assembly_dispatches_to_module(rpc_module, monkeypatch) -> None:
    captured = {}

    def fake(doc_name, assembly_name):
        captured.update(doc_name=doc_name, assembly_name=assembly_name)
        return {"success": True, "assembly": assembly_name or "Assembly",
                "solve_status": 0, "mutation_outcome": "completed"}

    monkeypatch.setattr(rpc_module, "_solve_assembly", fake)
    _install_document(rpc_module)
    rpc = rpc_module.FreeCADRPC()
    result = rpc.solve_assembly("Doc")
    assert result["success"] is True and result["solve_status"] == 0
    assert captured == {"doc_name": "Doc", "assembly_name": None}


def test_list_joints_dispatches_to_module(rpc_module, monkeypatch) -> None:
    captured = {}

    def fake(doc_name, assembly_name):
        captured.update(doc_name=doc_name, assembly_name=assembly_name)
        return {"success": True, "mutation_outcome": "completed",
                "assemblies": [{"assembly": "Assembly", "joints": [], "grounded": []}]}

    monkeypatch.setattr(rpc_module, "_list_joints", fake)
    _install_document(rpc_module)
    rpc = rpc_module.FreeCADRPC()
    result = rpc.list_joints("Doc")
    assert result["success"] is True
    assert result["assemblies"][0]["assembly"] == "Assembly"
    assert captured == {"doc_name": "Doc", "assembly_name": None}


def test_access_policy_classifies_assembly_methods(rpc_module) -> None:
    blocked = {"create_joint", "ground_component", "solve_assembly"}
    assert blocked <= rpc_module.BLOCKED_METHODS
    assert blocked.isdisjoint(rpc_module.SCOPED_METHODS)
    # The joint inventory is read-only and stays scoped.
    assert "list_joints" in rpc_module.SCOPED_METHODS
    assert "list_joints" not in rpc_module.BLOCKED_METHODS


@pytest.mark.parametrize("method,args", [
    ("create_joint", ["Doc", "Joint", "Fixed", {}, {}]),
    ("ground_component", ["Doc", "Box1"]),
    ("solve_assembly", ["Doc"]),
])
def test_restricted_blocks_assembly_mutations(rpc_module, method, args) -> None:
    rpc = rpc_module.FreeCADRPC({"restricted_mode": True})
    with pytest.raises(Fault) as exc_info:
        getattr(rpc, method)(*args)
    assert exc_info.value.faultCode == 403
    assert "RESTRICTED_MODE" in exc_info.value.faultString


def test_restricted_admits_list_joints(rpc_module, monkeypatch) -> None:
    monkeypatch.setattr(rpc_module, "_list_joints",
                        lambda *_a: {"success": True, "mutation_outcome": "completed",
                                     "assemblies": []})
    doc = _install_document(rpc_module, objects=[
        types.SimpleNamespace(Name="Assembly", TypeId="Assembly::AssemblyObject",
                              isDerivedFrom=lambda t: t == "Assembly::AssemblyObject",
                              Group=[]),
    ])
    rpc = rpc_module.FreeCADRPC({"restricted_mode": True})
    rpc._policy.created.append(doc)
    result = rpc.list_joints("Doc")
    assert result["success"] is True
