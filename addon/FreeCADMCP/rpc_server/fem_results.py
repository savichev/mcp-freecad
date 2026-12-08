"""Deeper result analysis for a solved FEM analysis."""

import os
import traceback
from typing import Any


def _percentile(sorted_values: list[float], fraction: float) -> float:
    """Linear-interpolation percentile of an ascending list."""
    if not sorted_values:
        return 0.0
    position = fraction * (len(sorted_values) - 1)
    lower = int(position)
    upper = min(lower + 1, len(sorted_values) - 1)
    weight = position - lower
    return sorted_values[lower] * (1.0 - weight) + sorted_values[upper] * weight


def _node_position(result_obj: Any, node_id: Any) -> dict[str, float] | None:
    """The 3D position of a mesh node, if the result carries its mesh."""
    try:
        mesh_obj = getattr(result_obj, "Mesh", None)
        fem_mesh = getattr(mesh_obj, "FemMesh", None)
        nodes = getattr(fem_mesh, "Nodes", None)
        if nodes is None or not hasattr(nodes, "get"):
            return None
        point = nodes.get(node_id)
        if point is None:
            return None
        return {"x": float(point.x), "y": float(point.y), "z": float(point.z)}
    except Exception:
        return None


def fem_results(
    doc_name: str,
    analysis_name: str,
    yield_strength: float | None = None,
    csv_path: str | None = None,
) -> dict:
    """Analyse the results of a solved FEM analysis.

    Reads the mechanical result object (von Mises stress, displacement
    lengths, principal stresses) from the analysis and reports statistics:
    max/min/mean and the p50/p90/p99 percentiles of the von Mises stress,
    the node and its position at the maximum stress, displacement statistics
    and the safety factor against ``yield_strength`` (MPa) when given.
    ``csv_path`` optionally exports the per-node table (node id, von Mises
    MPa, displacement mm) on the FreeCAD machine.

    Run ``run_fem_analysis`` first; an analysis without results fails with a
    hint. The analysis is not modified.
    """
    stage = "initialization"
    try:
        if yield_strength is not None:
            if isinstance(yield_strength, bool) or not isinstance(yield_strength, (int, float)):
                return {"success": False, "mutation_outcome": "not_started",
                        "error": f"yield_strength must be a number or null, got {yield_strength!r}"}
            if yield_strength <= 0:
                return {"success": False, "mutation_outcome": "not_started",
                        "error": f"yield_strength must be positive, got {yield_strength}"}
        if csv_path is not None and (not isinstance(csv_path, str) or not csv_path):
            return {"success": False, "mutation_outcome": "not_started",
                    "error": "csv_path must be a non-empty string or null"}

        stage = "document lookup"
        import FreeCAD
        from rpc_server.fem_executor import _mechanical_results
        try:
            doc = FreeCAD.getDocument(doc_name)
        except Exception:
            return {"success": False, "mutation_outcome": "not_started",
                    "error": f"Document '{doc_name}' not found."}
        analysis = doc.getObject(analysis_name)
        if analysis is None:
            return {"success": False, "mutation_outcome": "not_started",
                    "error": f"Analysis '{analysis_name}' not found."}
        if analysis.TypeId not in ("Fem::FemAnalysis", "Fem::FemAnalysisPython"):
            return {"success": False, "mutation_outcome": "not_started",
                    "error": f"'{analysis_name}' is not a FEM analysis (TypeId={analysis.TypeId})."}

        stage = "result lookup"
        results = _mechanical_results(analysis)
        if not results:
            return {"success": False, "mutation_outcome": "not_started",
                    "error": f"Analysis '{analysis_name}' has no results; "
                             "run run_fem_analysis first."}
        result_obj = results[0]

        stage = "result extraction"
        von_mises = [float(value) for value in (getattr(result_obj, "vonMises", None) or [])]
        displacement = [float(value) for value in (getattr(result_obj, "DisplacementLengths", None) or [])]
        node_ids = list(getattr(result_obj, "NodeNumbers", None) or [])
        if not von_mises:
            return {"success": False, "mutation_outcome": "not_started",
                    "error": "The result object carries no von Mises data; "
                             "the analysis may not have been solved successfully."}

        stage = "statistics"
        sorted_vm = sorted(von_mises)
        max_vm = sorted_vm[-1]
        max_index = von_mises.index(max_vm)
        max_node = node_ids[max_index] if max_index < len(node_ids) else None
        position = _node_position(result_obj, max_node) if max_node is not None else None

        report: dict[str, Any] = {
            "success": True,
            "mutation_outcome": "completed",
            "document": doc.Name,
            "analysis": analysis.Name,
            "result_object": result_obj.Name,
            "node_count": len(von_mises),
            "von_mises_MPa": {
                "max": max_vm,
                "min": sorted_vm[0],
                "mean": sum(von_mises) / len(von_mises),
                "p50": _percentile(sorted_vm, 0.50),
                "p90": _percentile(sorted_vm, 0.90),
                "p99": _percentile(sorted_vm, 0.99),
            },
        }
        if max_node is not None:
            report["von_mises_max_node"] = max_node
        if position is not None:
            report["von_mises_max_position"] = position
        if displacement:
            report["displacement_mm"] = {
                "max": max(displacement),
                "min": min(displacement),
                "mean": sum(displacement) / len(displacement),
            }
            disp_max = max(displacement)
            disp_index = displacement.index(disp_max)
            report["displacement_max_node"] = (
                node_ids[disp_index] if disp_index < len(node_ids) else None
            )
        principal_max = getattr(result_obj, "PrincipalMax", None)
        if principal_max:
            report["principal_max_MPa"] = max(float(value) for value in principal_max)
        if yield_strength is not None:
            report["yield_strength_MPa"] = float(yield_strength)
            report["safety_factor"] = float(yield_strength) / max_vm if max_vm > 0 else None

        if csv_path is not None:
            stage = "csv export"
            from rpc_server.drawings import resolve_export_path
            target = resolve_export_path(csv_path, doc, ".csv")
            lines = ["node_id,von_mises_MPa,displacement_mm"]
            for index, value in enumerate(von_mises):
                node = node_ids[index] if index < len(node_ids) else ""
                disp_value = displacement[index] if index < len(displacement) else ""
                lines.append(f"{node},{value:.6f},{disp_value}")
            with open(target, "w", encoding="utf-8", newline="") as handle:
                handle.write("\n".join(lines) + "\n")
            report["csv"] = {"path": target, "size": os.path.getsize(target)}

        FreeCAD.Console.PrintMessage(
            f"FEM results of '{analysis.Name}' analysed via RPC "
            f"({len(von_mises)} nodes).\n"
        )
        return report
    except Exception as e:
        return {"success": False, "mutation_outcome": "partial_or_unknown",
                "error": f"FEM result analysis failed during {stage}: "
                         f"{type(e).__name__}: {e}",
                "traceback": traceback.format_exc()}