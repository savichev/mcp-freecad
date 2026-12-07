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