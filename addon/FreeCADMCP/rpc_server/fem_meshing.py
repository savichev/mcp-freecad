"""Gmsh-driven FEM mesh generation for the RPC server."""

import traceback
from typing import Any


def _mesh_counts(mesh_obj: Any) -> dict[str, Any]:
    """Node/element statistics of the generated FemMesh result."""
    result = getattr(mesh_obj, "FemMesh", None)
    if result is None:
        return {}
    counts: dict[str, Any] = {"node_count": int(getattr(result, "NodeCount", 0) or 0)}
    for key, attr in (
        ("volume_element_count", "VolumeCount"),
        ("tetra_count", "TetraCount"),
        ("hexa_count", "HexaCount"),
    ):
        value = getattr(result, attr, None)
        if value is not None:
            counts[key] = int(value)
    volume = getattr(result, "Volume", None)
    if isinstance(volume, (int, float)):
        counts["mesh_volume_mm3"] = float(volume)
    return counts


def fem_mesh(
    doc_name: str,
    mesh_name: str,
    target_name: str,
    element_size: float | None = None,
    order: str = "1st",
    analysis_name: str | None = None,
) -> dict:
    """Generate a Gmsh mesh of a solid and store it as a Fem::FemMeshGmsh object.

    ``element_size`` sets CharacteristicLengthMax in millimetres; ``None``
    keeps the automatic sizing. ``order`` selects 1st/2nd order elements. When
    ``analysis_name`` names a Fem::FemAnalysis container, the finished mesh
    joins it, ready for ``run_fem_analysis``.

    The Gmsh binary must be reachable (FEM preferences or PATH); a missing
    binary fails with GmshTools' own diagnostics.
    """
    import FreeCAD

    stage = "initialization"
    mesh_obj = None
    try:
        stage = "document lookup"
        try:
            doc = FreeCAD.getDocument(doc_name)
        except Exception:
            return {"success": False, "mutation_outcome": "not_started",
                    "error": f"Document '{doc_name}' not found."}

        stage = "target lookup"
        target = doc.getObject(target_name)
        if target is None:
            return {"success": False, "mutation_outcome": "not_started",
                    "error": f"Target object '{target_name}' not found."}
        shape = getattr(target, "Shape", None)
        if shape is None or shape.isNull():
            return {"success": False, "mutation_outcome": "not_started",
                    "error": f"Object '{target_name}' has no usable shape to mesh."}

        analysis = None
        if analysis_name is not None:
            stage = "analysis lookup"
            analysis = doc.getObject(analysis_name)
            if analysis is None:
                return {"success": False, "mutation_outcome": "not_started",
                        "error": f"Analysis '{analysis_name}' not found."}
            if analysis.TypeId not in ("Fem::FemAnalysis", "Fem::FemAnalysisPython"):
                return {"success": False, "mutation_outcome": "not_started",
                        "error": f"'{analysis_name}' is not a FEM analysis (TypeId={analysis.TypeId})."}

        if element_size is not None:
            if isinstance(element_size, bool) or not isinstance(element_size, (int, float)):
                return {"success": False, "mutation_outcome": "not_started",
                        "error": f"element_size must be a number or null, got {element_size!r}"}
            if element_size <= 0:
                return {"success": False, "mutation_outcome": "not_started",
                        "error": f"element_size must be positive, got {element_size}"}
        if order not in ("1st", "2nd"):
            return {"success": False, "mutation_outcome": "not_started",
                    "error": f"order must be '1st' or '2nd', got {order!r}"}

        stage = "mesh object creation"
        import ObjectsFem
        mesh_obj = ObjectsFem.makeMeshGmsh(doc, mesh_name)
        mesh_obj.Shape = target
        if element_size is not None:
            mesh_obj.CharacteristicLengthMax = float(element_size)
        mesh_obj.ElementOrder = order

        stage = "gmsh meshing"
        from femmesh.gmshtools import GmshTools
        error = GmshTools(mesh_obj).create_mesh()
        if error:
            return {"success": False, "mutation_outcome": "not_started",
                    "error": f"Gmsh meshing failed: {error}"}

        stage = "result collection"
        counts = _mesh_counts(mesh_obj)
        if not counts.get("node_count"):
            return {"success": False, "mutation_outcome": "partial_or_unknown",
                    "error": "Gmsh produced an empty mesh; check the target shape and element size."}

        if analysis is not None:
            stage = "analysis membership"
            analysis.addObject(mesh_obj)
        doc.recompute()

        FreeCAD.Console.PrintMessage(
            f"FEM mesh '{mesh_obj.Name}' generated for '{target.Name}' via RPC "
            f"({counts['node_count']} nodes).\n"
        )
        return {
            "success": True, "mutation_outcome": "completed",
            "mesh_object": mesh_obj.Name,
            "target_object": target.Name,
            "analysis": analysis.Name if analysis is not None else None,
            "element_size_mm": element_size,
            "order": order,
            **counts,
        }
    except Exception as e:
        if mesh_obj is not None:
            try:
                FreeCAD.getDocument(doc_name).removeObject(mesh_obj.Name)
            except Exception:
                pass
        return {
            "success": False, "mutation_outcome": "partial_or_unknown",
            "error": f"FEM meshing failed during {stage}: {type(e).__name__}: {e}",
            "traceback": traceback.format_exc(),
        }