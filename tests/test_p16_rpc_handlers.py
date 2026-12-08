"""RPC-handler tests for the protocol-16 additions (FreeCAD stubbed)."""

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


def test_cam_profile_dispatches_to_module(rpc_module, monkeypatch) -> None:
    captured = {}

    def fake(doc_name, target_name, name, tool_diameter, final_depth,
             stepover, stepdown, postprocessor, path):
        captured.update(doc_name=doc_name, target_name=target_name, name=name,
                        tool_diameter=tool_diameter, final_depth=final_depth,
                        stepover=stepover, stepdown=stepdown,
                        postprocessor=postprocessor, path=path)
        return {"success": True, "mutation_outcome": "completed",
                "job": "CamProfile_Job", "operation": "CamProfile_Op",
                "toolpath": {"segments": 3, "length_mm": 16.0},
                "gcode": {"path": "/tmp/out.nc", "size": 1234}}

    monkeypatch.setattr(rpc_module, "_cam_profile", fake)
    _install_document(rpc_module)
    rpc = rpc_module.FreeCADRPC()
    result = rpc.cam_profile("Doc", "Box", "CamProfile", 6.0, -5.0,
                             None, None, "fanuc", "/tmp/out.nc")
    assert result["success"] is True and result["toolpath"]["segments"] == 3
    assert captured == {"doc_name": "Doc", "target_name": "Box",
                        "name": "CamProfile", "tool_diameter": 6.0,
                        "final_depth": -5.0, "stepover": None, "stepdown": None,
                        "postprocessor": "fanuc", "path": "/tmp/out.nc"}


def test_access_policy_classifies_cam_profile(rpc_module) -> None:
    # CAM operations run the kernel and create objects: blocked.
    assert "cam_profile" in rpc_module.BLOCKED_METHODS
    assert "cam_profile" not in rpc_module.SCOPED_METHODS


@pytest.mark.parametrize("method,args", [
    ("cam_profile", ["Doc", "Box"]),
])
def test_restricted_blocks_cam_profile(rpc_module, method, args) -> None:
    rpc = rpc_module.FreeCADRPC({"restricted_mode": True})
    with pytest.raises(Fault) as exc_info:
        getattr(rpc, method)(*args)
    assert exc_info.value.faultCode == 403
    assert "RESTRICTED_MODE" in exc_info.value.faultString