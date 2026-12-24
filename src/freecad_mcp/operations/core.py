import logging
from typing import Any

from mcp.types import ImageContent

from ..freecad_client import FreeCADConnection
from ..responses import (
    ErrorResponse,
    ToolResponse,
    add_screenshot_if_available,
    error_response,
    json_response,
    text_response,
)
from ..version import addon_version_warning, is_missing_method_fault


logger = logging.getLogger("FreeCADMCPserver")


def _failure(message: str, details: dict[str, Any]) -> ErrorResponse:
    """Preserve task IDs and mutation outcomes across the MCP boundary."""
    if not any(key in details for key in ("task_id", "mutation_outcome", "code", "remaining_objects")):
        return error_response(message)
    return ErrorResponse([*error_response(message), *json_response(details)])


def get_task_status_operation(freecad: FreeCADConnection, task_id: str | None = None) -> ToolResponse:
    try:
        result = freecad.get_task_status(task_id)
        if not result.get("success"):
            return _failure(result.get("error", "Task status unavailable"), result)
        return json_response(result)
    except Exception as exc:
        return error_response(f"Failed to get GUI task status: {exc}")


def _optional_screenshot(
    freecad: FreeCADConnection, view_name: str, doc_name: str | None = None,
) -> str | None:
    """A failed optional image must not turn a completed edit into a failure."""
    try:
        if doc_name is None:
            return freecad.get_active_screenshot(view_name)
        return freecad.get_active_screenshot(view_name, doc_name=doc_name)
    except Exception as exc:
        logger.warning("Optional screenshot unavailable: %s", exc)
        return None


def create_document_operation(freecad: FreeCADConnection, name: str,
                              on_created: Any = None) -> ToolResponse:
    try:
        res = freecad.create_document(name)
        if res["success"]:
            actual_name = res["document_name"]
            if on_created is not None:
                # Pool affinity bookkeeping; never let it fail the creation.
                try:
                    on_created(actual_name)
                except Exception:
                    logger.exception("on_created hook failed for document '%s'", actual_name)
            return text_response(f"Document '{actual_name}' created successfully")
        return _failure(f"Failed to create document: {res['error']}", res)
    except Exception as e:
        logger.error(f"Failed to create document: {str(e)}")
        return error_response(f"Failed to create document: {str(e)}")


def create_object_operation(
    freecad: FreeCADConnection,
    only_text_feedback: bool,
    doc_name: str,
    obj_type: str,
    obj_name: str,
    analysis_name: str | None = None,
    obj_properties: dict[str, Any] | None = None,
    include_screenshot: bool = True,
    view_name: str = "Isometric",
) -> ToolResponse:
    try:
        obj_data = {
            "Name": obj_name,
            "Type": obj_type,
            "Properties": obj_properties or {},
            "Analysis": analysis_name,
        }
        res = freecad.create_object(doc_name, obj_data)
        if res["success"]:
            response = text_response(f"Object '{res['object_name']}' created successfully")
        else:
            return _failure(f"Failed to create object: {res['error']}", res)
        skip_screenshot = only_text_feedback or not include_screenshot
        screenshot = None if skip_screenshot else _optional_screenshot(freecad, view_name, doc_name)
        return add_screenshot_if_available(response, screenshot, skip_screenshot)
    except Exception as e:
        logger.error(f"Failed to create object: {str(e)}")
        return error_response(f"Failed to create object: {str(e)}")


def edit_object_operation(
    freecad: FreeCADConnection,
    only_text_feedback: bool,
    doc_name: str,
    obj_name: str,
    obj_properties: dict[str, Any],
    include_screenshot: bool = True,
    view_name: str = "Isometric",
) -> ToolResponse:
    try:
        res = freecad.edit_object(doc_name, obj_name, {"Properties": obj_properties})
        if res["success"]:
            response = text_response(f"Object '{res['object_name']}' edited successfully")
        else:
            return _failure(f"Failed to edit object: {res['error']}", res)
        skip_screenshot = only_text_feedback or not include_screenshot
        screenshot = None if skip_screenshot else _optional_screenshot(freecad, view_name, doc_name)
        return add_screenshot_if_available(response, screenshot, skip_screenshot)
    except Exception as e:
        logger.error(f"Failed to edit object: {str(e)}")
        return error_response(f"Failed to edit object: {str(e)}")


def delete_object_operation(
    freecad: FreeCADConnection,
    only_text_feedback: bool,
    doc_name: str,
    obj_name: str,
    include_screenshot: bool = True,
    view_name: str = "Isometric",
) -> ToolResponse:
    try:
        res = freecad.delete_object(doc_name, obj_name)
        if res["success"]:
            response = text_response(f"Object '{res['object_name']}' deleted successfully")
        else:
            return _failure(f"Failed to delete object: {res['error']}", res)
        skip_screenshot = only_text_feedback or not include_screenshot
        screenshot = None if skip_screenshot else _optional_screenshot(freecad, view_name, doc_name)
        return add_screenshot_if_available(response, screenshot, skip_screenshot)
    except Exception as e:
        logger.error(f"Failed to delete object: {str(e)}")
        return error_response(f"Failed to delete object: {str(e)}")


def execute_code_operation(
    freecad: FreeCADConnection,
    only_text_feedback: bool,
    code: str,
    include_screenshot: bool = True,
    view_name: str = "Isometric",
    timeout: float | None = None,
    rollback: bool = False,
) -> ToolResponse:
    try:
        res = freecad.execute_code(code, timeout, rollback) if rollback else freecad.execute_code(code, timeout)
        if res["success"]:
            response = text_response(f"Code executed successfully: {res['message']}")
            # Only attempt screenshot when code completed and screenshots are wanted.
            # Skipping on failure avoids a second hanging call while the worker thread
            # may still be running.
            skip_screenshot = only_text_feedback or not include_screenshot
            screenshot = None if skip_screenshot else _optional_screenshot(freecad, view_name)
            return add_screenshot_if_available(response, screenshot, skip_screenshot)
        message = f"Failed to execute code: {res['error']}"
        if res.get("mutation_outcome") == "rolled_back":
            message += "\nUndo-recorded document changes were rolled back. Python state, files and view settings are not restored."
        elif res.get("mutation_outcome") == "cleanup_incomplete":
            message += "\nRollback incomplete: " + "; ".join(res.get("cleanup_errors", []))
        if res.get("output"):
            message += "\nOutput before failure:\n" + res["output"]
        return _failure(message, res)
    except Exception as e:
        logger.error(f"Failed to execute code: {str(e)}")
        return error_response(f"Failed to execute code: {str(e)}")


def execute_code_async_operation(
    freecad: FreeCADConnection,
    code: str,
) -> ToolResponse:
    try:
        res = freecad.execute_code_async(code)
        if res["success"]:
            job_id = res.get("job_id", "")
            if not job_id:
                return text_response(
                    "Code execution started in background.\n"
                    "This addon does not report job IDs; use get_object to poll "
                    "a document status object and inspect FreeCAD's Report View for errors."
                )
            return text_response(
                f"Code execution started in background (job_id: {job_id}).\n"
                f"Poll get_async_status(job_id=\"{job_id}\") for state, error "
                "and traceback. "
                "FreeCAD's Report View shows printed output when done."
            )
        return _failure(f"Failed to start async execution: {res.get('error', 'unknown')}", res)
    except Exception as e:
        logger.error(f"Failed to start async code execution: {str(e)}")
        return error_response(f"Failed to start async code execution: {str(e)}")


def format_headless_result(res: dict) -> str:
    if res.get("success"):
        text = "Headless FreeCAD script finished (exit 0)."
    else:
        text = f"Headless FreeCAD script FAILED: {res.get('error', 'unknown error')}"
    if res.get("output"):
        text += "\nOutput:\n" + str(res["output"]).rstrip()
    if res.get("success"):
        text += "\nIf the script saved a document that is open in the GUI, call reload_document to see the result."
    return text


def execute_code_headless_operation(
    command: list[str] | None, code: str, timeout: float
) -> ToolResponse:
    from ..headless import run_headless

    try:
        res = run_headless(code, timeout, command)
        if not res.get("success"):
            return _failure(format_headless_result(res), res)
        return text_response(format_headless_result(res))
    except Exception as e:
        logger.error(f"Failed to run headless code: {str(e)}")
        return error_response(f"Failed to run headless code: {str(e)}")


def get_async_status_operation(
    freecad: FreeCADConnection, job_id: str = ""
) -> ToolResponse:
    try:
        res = freecad.get_async_status(job_id)
        if not res.get("success"):
            return _failure(f"Failed to get async status: {res.get('error', 'unknown')}", res)
        job = res.get("job")
        if job is None:
            return json_response(res.get("jobs", []))
        text = f"Async job {job['id']}: {job.get('state', 'unknown')}"
        if job.get("error"):
            text += f"\nError: {job['error']}"
        if job.get("traceback"):
            text += f"\n{job['traceback']}"
        if job.get("mutation_outcome"):
            text += f"\nMutation outcome: {job['mutation_outcome']}"
        return text_response(text)
    except Exception as e:
        logger.error(f"Failed to get async status: {str(e)}")
        return error_response(f"Failed to get async status: {str(e)}")


def get_view_operation(
    freecad: FreeCADConnection,
    view_name: str,
    width: int | None = None,
    height: int | None = None,
    focus_object: str | None = None,
    background: str | None = None,
    display_mode: str | None = None,
) -> ToolResponse:
    try:
        screenshot = freecad.get_active_screenshot(
            view_name, width, height, focus_object,
            background=background, display_mode=display_mode,
        )
        if screenshot is not None:
            return [ImageContent(type="image", data=screenshot, mimeType="image/png")]
        return error_response("Cannot get screenshot in the current view type (such as TechDraw or Spreadsheet)")
    except Exception as e:
        logger.error(f"Failed to get view: {str(e)}")
        return error_response(f"Failed to get view: {str(e)}")


def insert_part_from_library_operation(
    freecad: FreeCADConnection,
    only_text_feedback: bool,
    relative_path: str,
    include_screenshot: bool = True,
    view_name: str = "Isometric",
) -> ToolResponse:
    try:
        res = freecad.insert_part_from_library(relative_path)
        if res["success"]:
            response = text_response(f"Part inserted from library: {res['message']}")
        else:
            return _failure(f"Failed to insert part from library: {res['error']}", res)
        skip_screenshot = only_text_feedback or not include_screenshot
        screenshot = None if skip_screenshot else _optional_screenshot(freecad, view_name)
        return add_screenshot_if_available(response, screenshot, skip_screenshot)
    except Exception as e:
        logger.error(f"Failed to insert part from library: {str(e)}")
        return error_response(f"Failed to insert part from library: {str(e)}")


def get_objects_operation(
    freecad: FreeCADConnection,
    only_text_feedback: bool,
    doc_name: str,
    include_screenshot: bool = True,
    view_name: str = "Isometric",
) -> ToolResponse:
    try:
        response = json_response(freecad.get_objects(doc_name))
        skip_screenshot = only_text_feedback or not include_screenshot
        screenshot = None if skip_screenshot else _optional_screenshot(freecad, view_name, doc_name)
        return add_screenshot_if_available(response, screenshot, skip_screenshot)
    except Exception as e:
        logger.error(f"Failed to get objects: {str(e)}")
        return error_response(f"Failed to get objects: {str(e)}")


def get_object_operation(
    freecad: FreeCADConnection,
    only_text_feedback: bool,
    doc_name: str,
    obj_name: str,
    include_screenshot: bool = True,
    view_name: str = "Isometric",
) -> ToolResponse:
    try:
        response = json_response(freecad.get_object(doc_name, obj_name))
        skip_screenshot = only_text_feedback or not include_screenshot
        screenshot = None if skip_screenshot else _optional_screenshot(freecad, view_name, doc_name)
        return add_screenshot_if_available(response, screenshot, skip_screenshot)
    except Exception as e:
        logger.error(f"Failed to get object: {str(e)}")
        return error_response(f"Failed to get object: {str(e)}")


def get_parts_list_operation(freecad: FreeCADConnection) -> ToolResponse:
    try:
        parts = freecad.get_parts_list()
    except Exception as e:
        logger.error(f"Failed to get parts list: {str(e)}")
        return error_response(f"Failed to get parts list: {str(e)}")
    if parts:
        return json_response(parts)
    return text_response("No parts found in the parts library. You must add parts_library addon.")


def list_documents_operation(freecad: FreeCADConnection) -> ToolResponse:
    try:
        return json_response(freecad.list_documents())
    except Exception as exc:
        logger.error("Failed to list documents: %s", exc)
        return error_response(f"Failed to list documents: {exc}")


def get_rpc_status_operation(freecad: FreeCADConnection) -> ToolResponse:
    """Get bridge health through the GUI-independent RPC status method."""
    try:
        status = freecad.get_rpc_status()
        if isinstance(status, dict):
            status["version_check"] = addon_version_warning(status) or "ok"
        return json_response(status)
    except Exception as e:
        if is_missing_method_fault(e):
            return error_response(addon_version_warning(None))
        logger.error(f"Failed to get RPC status: {str(e)}")
        return error_response(f"Failed to get RPC status: {str(e)}")


def _describe_loads(loads: list[dict[str, Any]] | None) -> str:
    if loads is None:
        return " Applied loads unavailable: update the FreeCAD addon and verify the inputs."
    if not loads:
        return " No force, pressure or fixed constraints were reported."
    parts = []
    for load in loads:
        where = ", ".join(load.get("references", [])) or "no face"
        if load["kind"] == "force":
            parts.append(f"{load['name']} = {load['newtons']:.6g} N on {where}, direction {load['direction']} ({load['direction_from']})")
        elif load["kind"] == "pressure":
            parts.append(f"{load['name']} = {load['megapascals']:.6g} MPa on {where}")
        else:
            parts.append(f"{load['name']} fixed on {where}")
    note = (" Check these loads: native FreeCAD unitless Force values use millinewtons; set Force with its unit, e.g. '1000 N'."
            if any(load["kind"] == "force" for load in loads) else "")
    return " Loads applied: " + "; ".join(parts) + "." + note


def run_fem_analysis_operation(
    freecad: FreeCADConnection,
    only_text_feedback: bool,
    doc_name: str,
    analysis_name: str,
    timeout: int = 600,
    include_screenshot: bool = True,
    view_name: str = "Isometric",
) -> ToolResponse:
    try:
        res = freecad.run_fem_analysis(doc_name, analysis_name, timeout)
        if res.get("success"):
            def fmt(v, unit):
                return f"{v:.4g} {unit}" if isinstance(v, (int, float)) else f"unavailable ({unit})"
            loads = res.get("applied_loads")
            skip_screenshot = only_text_feedback or not include_screenshot
            screenshot = None if skip_screenshot else _optional_screenshot(freecad, view_name, doc_name)
            response = json_response({
                "summary": (
                    f"FEM analysis '{analysis_name}' solved. "
                    f"max von Mises = {fmt(res.get('max_von_mises_MPa'), 'MPa')}, "
                    f"max displacement = {fmt(res.get('max_displacement_mm'), 'mm')} "
                    f"({res.get('node_count')} nodes)."
                    + _describe_loads(loads)
                ),
                **res,
                "applied_loads": loads,
            })
            return add_screenshot_if_available(response, screenshot, skip_screenshot)
        return ErrorResponse(json_response({
            "summary": f"FEM analysis '{analysis_name}' failed: {res.get('error')}",
            **res,
        }))
    except Exception as e:
        logger.error(f"Failed to run FEM analysis: {str(e)}")
        return error_response(f"Failed to run FEM analysis: {str(e)}")


def fem_mesh_operation(
    freecad: FreeCADConnection,
    only_text_feedback: bool,
    doc_name: str,
    target_object: str,
    mesh_name: str = "FemMeshGmsh",
    element_size: float | None = None,
    order: str = "1st",
    analysis_name: str | None = None,
    include_screenshot: bool = True,
    view_name: str = "Isometric",
) -> ToolResponse:
    try:
        res = freecad.fem_mesh(
            doc_name, mesh_name, target_object, element_size, order, analysis_name,
        )
        if res.get("success"):
            skip_screenshot = only_text_feedback or not include_screenshot
            screenshot = None if skip_screenshot else _optional_screenshot(freecad, view_name, doc_name)
            volume_elements = res.get("volume_element_count")
            summary = (
                f"FEM mesh '{res['mesh_object']}' generated for '{res['target_object']}', "
                f"{res.get('node_count')} nodes"
                + (f", {volume_elements} volume elements" if volume_elements is not None else "")
                + "."
            )
            if res.get("analysis"):
                summary += f" Added to analysis '{res['analysis']}'."
            response = json_response({"summary": summary, **res})
            return add_screenshot_if_available(response, screenshot, skip_screenshot)
        return ErrorResponse(json_response({
            "summary": f"FEM meshing of '{target_object}' failed: {res.get('error')}",
            **res,
        }))
    except Exception as e:
        logger.error(f"Failed to generate FEM mesh: {str(e)}")
        return error_response(f"Failed to generate FEM mesh: {str(e)}")


def fem_results_operation(
    freecad: FreeCADConnection,
    doc_name: str,
    analysis_name: str,
    yield_strength: float | None = None,
    csv_path: str | None = None,
) -> ToolResponse:
    try:
        res = freecad.fem_results(doc_name, analysis_name, yield_strength, csv_path)
        if res.get("success"):
            vm = res.get("von_mises_MPa") or {}
            displacement = res.get("displacement_mm") or {}
            summary = (
                f"FEM results of '{res.get('analysis')}': max von Mises "
                f"{vm.get('max', 0.0):.2f} MPa (p99 {vm.get('p99', 0.0):.2f}), "
                f"max displacement {displacement.get('max', 0.0):.3f} mm, "
                f"{res.get('node_count')} nodes."
            )
            if res.get("safety_factor") is not None:
                summary += f" Safety factor {res['safety_factor']:.2f}."
            if res.get("csv"):
                summary += f" CSV: {res['csv']['path']}."
            return json_response({"summary": summary, **res})
        return ErrorResponse(json_response({
            "summary": f"FEM result analysis failed: {res.get('error')}",
            **res,
        }))
    except Exception as e:
        logger.error(f"Failed to analyse FEM results: {str(e)}")
        return error_response(f"Failed to analyse FEM results: {str(e)}")


def create_joint_operation(
    freecad: FreeCADConnection,
    only_text_feedback: bool,
    doc_name: str,
    name: str,
    joint_type: str,
    reference1: dict[str, Any],
    reference2: dict[str, Any],
    assembly_name: str | None = None,
    include_screenshot: bool = True,
    view_name: str = "Isometric",
) -> ToolResponse:
    try:
        res = freecad.create_joint(
            doc_name, name, joint_type, reference1, reference2, assembly_name,
        )
        if res.get("success"):
            skip_screenshot = only_text_feedback or not include_screenshot
            screenshot = None if skip_screenshot else _optional_screenshot(freecad, view_name, doc_name)
            summary = (
                f"Joint '{res['joint_name']}' ({res['joint_type']}) created in "
                f"assembly '{res['assembly']}'."
            )
            response = json_response({"summary": summary, **res})
            return add_screenshot_if_available(response, screenshot, skip_screenshot)
        return ErrorResponse(json_response({
            "summary": f"Joint creation failed: {res.get('error')}",
            **res,
        }))
    except Exception as e:
        logger.error(f"Failed to create joint: {str(e)}")
        return error_response(f"Failed to create joint: {str(e)}")


def auto_mate_operation(
    freecad: FreeCADConnection,
    only_text_feedback: bool,
    doc_name: str,
    reference1: dict[str, Any],
    reference2: dict[str, Any],
    joint_type: str | None = None,
    name: str | None = None,
    assembly_name: str | None = None,
    include_screenshot: bool = True,
    view_name: str = "Isometric",
) -> ToolResponse:
    try:
        res = freecad.auto_mate(
            doc_name, reference1, reference2, joint_type, name, assembly_name,
        )
        if res.get("success"):
            skip_screenshot = only_text_feedback or not include_screenshot
            screenshot = None if skip_screenshot else _optional_screenshot(freecad, view_name, doc_name)
            inferred = " (inferred)" if res.get("joint_type_inferred") else ""
            summary = (
                f"Auto-mate joint '{res['joint_name']}' ({res['joint_type']}{inferred}) "
                f"created in assembly '{res['assembly']}' and solved."
            )
            response = json_response({"summary": summary, **res})
            return add_screenshot_if_available(response, screenshot, skip_screenshot)
        return ErrorResponse(json_response({
            "summary": f"Auto-mate failed: {res.get('error')}",
            **res,
        }))
    except Exception as e:
        logger.error(f"Failed to auto-mate: {str(e)}")
        return error_response(f"Failed to auto-mate: {str(e)}")


def ground_component_operation(
    freecad: FreeCADConnection,
    only_text_feedback: bool,
    doc_name: str,
    object_name: str,
    assembly_name: str | None = None,
    include_screenshot: bool = True,
    view_name: str = "Isometric",
) -> ToolResponse:
    try:
        res = freecad.ground_component(doc_name, object_name, assembly_name)
        if res.get("success"):
            skip_screenshot = only_text_feedback or not include_screenshot
            screenshot = None if skip_screenshot else _optional_screenshot(freecad, view_name, doc_name)
            summary = (
                f"Component '{res['grounded_object']}' grounded in assembly "
                f"'{res['assembly']}'."
            )
            response = json_response({"summary": summary, **res})
            return add_screenshot_if_available(response, screenshot, skip_screenshot)
        return ErrorResponse(json_response({
            "summary": f"Grounding failed: {res.get('error')}",
            **res,
        }))
    except Exception as e:
        logger.error(f"Failed to ground component: {str(e)}")
        return error_response(f"Failed to ground component: {str(e)}")


def solve_assembly_operation(
    freecad: FreeCADConnection,
    only_text_feedback: bool,
    doc_name: str,
    assembly_name: str | None = None,
    include_screenshot: bool = True,
    view_name: str = "Isometric",
) -> ToolResponse:
    try:
        res = freecad.solve_assembly(doc_name, assembly_name)
        if res.get("success"):
            skip_screenshot = only_text_feedback or not include_screenshot
            screenshot = None if skip_screenshot else _optional_screenshot(freecad, view_name, doc_name)
            summary = f"Assembly '{res['assembly']}' solved (status {res.get('solve_status')})."
            response = json_response({"summary": summary, **res})
            return add_screenshot_if_available(response, screenshot, skip_screenshot)
        return ErrorResponse(json_response({
            "summary": f"Assembly solve failed: {res.get('error')}",
            **res,
        }))
    except Exception as e:
        logger.error(f"Failed to solve assembly: {str(e)}")
        return error_response(f"Failed to solve assembly: {str(e)}")


def list_joints_operation(
    freecad: FreeCADConnection,
    doc_name: str,
    assembly_name: str | None = None,
) -> ToolResponse:
    try:
        res = freecad.list_joints(doc_name, assembly_name)
        if res.get("success"):
            return json_response(res)
        return ErrorResponse(json_response({
            "summary": f"Listing joints failed: {res.get('error')}",
            **res,
        }))
    except Exception as e:
        logger.error(f"Failed to list joints: {str(e)}")
        return error_response(f"Failed to list joints: {str(e)}")


def dxf_to_solid_operation(
    freecad: FreeCADConnection,
    only_text_feedback: bool,
    doc_name: str,
    path: str,
    name: str = "DxfSolid",
    height: float = 10.0,
    include_screenshot: bool = True,
    view_name: str = "Isometric",
) -> ToolResponse:
    try:
        res = freecad.dxf_to_solid(doc_name, path, name, height)
        if res.get("success"):
            skip_screenshot = only_text_feedback or not include_screenshot
            screenshot = None if skip_screenshot else _optional_screenshot(freecad, view_name, doc_name)
            solid_count = len(res.get("solids", []))
            summary = (
                f"DXF extruded into {solid_count} solid(s) "
                f"({res.get('closed_regions')} closed region(s), "
                f"{res.get('open_wires_skipped')} open contour(s) skipped)."
            )
            response = json_response({"summary": summary, **res})
            return add_screenshot_if_available(response, screenshot, skip_screenshot)
        return ErrorResponse(json_response({
            "summary": f"DXF solid creation failed: {res.get('error')}",
            **res,
        }))
    except Exception as e:
        logger.error(f"Failed to create solids from DXF: {str(e)}")
        return error_response(f"Failed to create solids from DXF: {str(e)}")


def export_dxf_operation(
    freecad: FreeCADConnection,
    doc_name: str,
    object_names: list[str],
    path: str | None = None,
) -> ToolResponse:
    try:
        res = freecad.export_dxf(doc_name, object_names, path)
        if res.get("success"):
            return json_response({
                "summary": (
                    f"DXF written to '{res['path']}' ({res['size']} bytes) "
                    f"from {len(res.get('objects', []))} object(s)."
                ),
                **res,
            })
        return ErrorResponse(json_response({
            "summary": f"DXF export failed: {res.get('error')}",
            **res,
        }))
    except Exception as e:
        logger.error(f"Failed to export DXF: {str(e)}")
        return error_response(f"Failed to export DXF: {str(e)}")


def check_interference_operation(
    freecad: FreeCADConnection,
    doc_name: str,
    object_names: list[str],
) -> ToolResponse:
    try:
        res = freecad.check_interference(doc_name, object_names)
        if res.get("success"):
            count = res.get("interfering_pairs", 0)
            detail = "; ".join(
                f"{' & '.join(pair['objects'])}: {pair.get('common_volume', 0.0):.2f} mm3"
                for pair in res.get("findings", [])
            )
            summary = (
                f"Checked {res.get('pairs_checked', 0)} pair(s): {count} interfering."
                + (f" {detail}." if detail else "")
            )
            return json_response({"summary": summary, **res})
        return ErrorResponse(json_response({
            "summary": f"Interference check failed: {res.get('error')}",
            **res,
        }))
    except Exception as e:
        logger.error(f"Failed to check interference: {str(e)}")
        return error_response(f"Failed to check interference: {str(e)}")


def export_bom_operation(
    freecad: FreeCADConnection,
    doc_name: str,
    path: str | None = None,
) -> ToolResponse:
    try:
        res = freecad.export_bom(doc_name, path)
        if res.get("success"):
            csv_info = res.get("csv") or {}
            return json_response({
                "summary": (
                    f"BOM with {res.get('rows', 0)} row(s) written to "
                    f"'{csv_info.get('path', '?')}' ({csv_info.get('size', 0)} bytes)."
                ),
                **res,
            })
        return ErrorResponse(json_response({
            "summary": f"BOM export failed: {res.get('error')}",
            **res,
        }))
    except Exception as e:
        logger.error(f"Failed to export BOM: {str(e)}")
        return error_response(f"Failed to export BOM: {str(e)}")


def inspect_model_operation(
    freecad: FreeCADConnection,
    doc_name: str,
) -> ToolResponse:
    try:
        res = freecad.inspect_model(doc_name)
        if res.get("success"):
            return json_response({
                "summary": (
                    f"Document '{res.get('document')}': {res.get('object_count')} object(s), "
                    f"{len(res.get('interference', []))} interfering pair(s), "
                    f"{len(res.get('drawing_pages', []))} drawing page(s), "
                    f"{len(res.get('fem_analyses', []))} FEM analysis."
                ),
                **res,
            })
        return ErrorResponse(json_response({
            "summary": f"Model inspection failed: {res.get('error')}",
            **res,
        }))
    except Exception as e:
        logger.error(f"Failed to inspect model: {str(e)}")
        return error_response(f"Failed to inspect model: {str(e)}")


def reload_document_operation(
    freecad: FreeCADConnection,
    doc_name: str,
) -> ToolResponse:
    """Close and re-open a document so the GUI picks up external file
    changes (e.g. headless edits via `freecadcmd`).
    """
    try:
        res = freecad.reload_document(doc_name)
        if res.get("success"):
            name = res.get("document_name", doc_name)
            if name == doc_name:
                return text_response(f"Document '{doc_name}' reloaded from disk.")
            return text_response(
                f"Document '{doc_name}' was reopened by FreeCAD as '{name}'."
                f" Use '{name}' in later calls."
            )
        return _failure(f"Failed to reload document: {res.get('error')}", res)
    except Exception as e:
        logger.error(f"Failed to reload document: {str(e)}")
        return error_response(f"Failed to reload document: {str(e)}")


def save_document_operation(freecad: FreeCADConnection, doc_name: str) -> ToolResponse:
    try:
        res = freecad.save_document(doc_name)
        if res.get("success"):
            return text_response(f"Document '{res.get('document_name', doc_name)}' saved to '{res['file_name']}'.")
        return _failure(f"Failed to save document: {res.get('error')}", res)
    except Exception as e:
        logger.error(f"Failed to save document: {str(e)}")
        return error_response(f"Failed to save document: {str(e)}")


def save_document_as_operation(freecad: FreeCADConnection, doc_name: str, path: str) -> ToolResponse:
    try:
        res = freecad.save_document_as(doc_name, path)
        if res.get("success"):
            return text_response(
                f"Document '{res.get('document_name', doc_name)}' saved as '{res['file_name']}'."
            )
        return _failure(f"Failed to save document: {res.get('error')}", res)
    except Exception as e:
        logger.error(f"Failed to save document as: {str(e)}")
        return error_response(f"Failed to save document as: {str(e)}")


def close_document_operation(freecad: FreeCADConnection, doc_name: str) -> ToolResponse:
    try:
        res = freecad.close_document(doc_name)
        if res.get("success"):
            return text_response(f"Document '{doc_name}' closed.")
        return _failure(f"Failed to close document: {res.get('error')}", res)
    except Exception as e:
        logger.error(f"Failed to close document: {str(e)}")
        return error_response(f"Failed to close document: {str(e)}")


def get_mass_properties_operation(
    freecad: FreeCADConnection,
    doc_name: str,
    obj_names: list[str] | None = None,
    check_interference: bool = False,
) -> ToolResponse:
    try:
        res = freecad.get_mass_properties(doc_name, obj_names, check_interference)
        if not res.get("success"):
            return _failure(f"Failed to measure objects: {res.get('error')}", res)
        measured = res.get("objects", {})
        if not measured:
            return text_response(res.get("message", "No objects with a Shape were found."))
        interference = res.get("interference")
        return json_response({**res, "measured": res.get("measured", list(measured)),
                              "interference": interference if interference is not None else []})
    except Exception as e:
        logger.error(f"Failed to get mass properties: {str(e)}")
        return error_response(f"Failed to get mass properties: {str(e)}")


def create_drawing_page_operation(
    freecad: FreeCADConnection,
    doc_name: str,
    page_name: str,
    template: str | None,
    views: list[dict[str, Any]] | None,
) -> ToolResponse:
    try:
        res = freecad.create_drawing_page(doc_name, page_name, template, views)
        if res.get("success"):
            return text_response(
                f"Drawing page '{res['page_name']}' created in document '{doc_name}' "
                f"with template '{res['template']}' and views: {', '.join(res['views'])}."
            )
        return _failure(f"Failed to create drawing page: {res.get('error')}", res)
    except Exception as e:
        logger.error(f"Failed to create drawing page: {str(e)}")
        return error_response(f"Failed to create drawing page: {str(e)}")


def create_drawing_package_operation(
    freecad: FreeCADConnection,
    doc_name: str,
    source_object: str,
    page_name: str,
    views: list[str] | None,
    template: str | None,
    title_block: dict[str, str] | None,
    bom: bool,
    export_formats: list[str] | None,
    export_dir: str | None,
) -> ToolResponse:
    try:
        res = freecad.create_drawing_package(
            doc_name, source_object, page_name, views, template,
            title_block, bom, export_formats, export_dir,
        )
        if res.get("success"):
            exports = res.get("exports") or []
            export_text = ", ".join(
                f"{item.get('format', '?').upper()} {item.get('path', '?')} "
                f"({item.get('size', 0)} bytes)"
                for item in exports
            ) or "none"
            bom_info = res.get("bom") or {}
            bom_text = (
                f"BOM with {bom_info.get('rows', 0)} row(s)" if bom_info else "no BOM"
            )
            ignored = res.get("ignored_title_keys") or []
            ignored_text = (
                f" ignored title keys: {', '.join(ignored)}" if ignored else ""
            )
            return text_response(
                f"Drawing package '{res['page_name']}' created for "
                f"'{res.get('source_object', source_object)}' in document "
                f"'{doc_name}' with template '{res['template']}'; "
                f"views: {', '.join(res.get('view_names', []))}; {bom_text}; "
                f"exports: {export_text}{ignored_text}."
            )
        return _failure(f"Failed to create drawing package: {res.get('error')}", res)
    except Exception as e:
        logger.error(f"Failed to create drawing package: {str(e)}")
        return error_response(f"Failed to create drawing package: {str(e)}")


def export_drawing_operation(
    freecad: FreeCADConnection,
    doc_name: str,
    page_name: str,
    fmt: str,
    path: str | None,
) -> ToolResponse:
    try:
        res = freecad.export_drawing(doc_name, page_name, fmt, path)
        if res.get("success"):
            return text_response(
                f"Drawing page '{res['page_name']}' exported to {res['format'].upper()}: "
                f"'{res['path']}' ({res['size']} bytes). The file is on the FreeCAD machine."
            )
        return _failure(f"Failed to export drawing: {res.get('error')}", res)
    except Exception as e:
        logger.error(f"Failed to export drawing: {str(e)}")
        return error_response(f"Failed to export drawing: {str(e)}")


def import_file_operation(freecad: FreeCADConnection, doc_name: str, path: str) -> ToolResponse:
    try:
        res = freecad.import_file(doc_name, path)
        if res.get("success"):
            names = ", ".join(obj["name"] for obj in res.get("objects", []))
            return text_response(
                f"Imported '{path}' into document '{res['document']}' "
                f"({res['object_count']} object(s)): {names}."
            )
        return _failure(f"Failed to import file: {res.get('error')}", res)
    except Exception as e:
        logger.error(f"Failed to import file: {str(e)}")
        return error_response(f"Failed to import file: {str(e)}")


def export_objects_operation(
    freecad: FreeCADConnection,
    doc_name: str,
    obj_names: list[str],
    path: str,
    fmt: str | None,
) -> ToolResponse:
    try:
        res = freecad.export_objects(doc_name, obj_names, path, fmt)
        if res.get("success"):
            return text_response(
                f"Exported {len(res['objects'])} object(s) to '{res['path']}' "
                f"({res['format'].upper()}, {res['size']} bytes). "
                "The file is on the FreeCAD machine."
            )
        return _failure(f"Failed to export objects: {res.get('error')}", res)
    except Exception as e:
        logger.error(f"Failed to export objects: {str(e)}")
        return error_response(f"Failed to export objects: {str(e)}")


def get_spreadsheet_operation(freecad: FreeCADConnection, doc_name: str, sheet_name: str) -> ToolResponse:
    try:
        res = freecad.get_spreadsheet(doc_name, sheet_name)
        if not res.get("success"):
            return _failure(f"Failed to read spreadsheet: {res.get('error')}", res)
        cells = res.get("cells", {})
        if not cells:
            return text_response(f"Spreadsheet '{sheet_name}' has no content in used cells.")
        return json_response(res)
    except Exception as e:
        logger.error(f"Failed to get spreadsheet: {str(e)}")
        return error_response(f"Failed to get spreadsheet: {str(e)}")


def set_spreadsheet_operation(
    freecad: FreeCADConnection, doc_name: str, sheet_name: str, cells: dict[str, Any],
) -> ToolResponse:
    try:
        res = freecad.set_spreadsheet(doc_name, sheet_name, cells)
        if res.get("success"):
            updated = ", ".join(f"{key}={value!r}" for key, value in res.get("updated", {}).items())
            return text_response(f"Spreadsheet '{res['sheet']}' updated: {updated}.")
        return _failure(f"Failed to write spreadsheet: {res.get('error')}", res)
    except Exception as e:
        logger.error(f"Failed to set spreadsheet: {str(e)}")
        return error_response(f"Failed to set spreadsheet: {str(e)}")


def set_expression_operation(
    freecad: FreeCADConnection,
    doc_name: str,
    obj_name: str,
    property_path: str,
    expression: str,
) -> ToolResponse:
    try:
        res = freecad.set_expression(doc_name, obj_name, property_path, expression)
        if res.get("success"):
            if res.get("cleared"):
                return text_response(f"Expression cleared on '{obj_name}.{property_path}'.")
            value = res.get("value")
            suffix = f" (value: {value})" if value is not None else ""
            return text_response(
                f"Expression '{expression}' bound to '{obj_name}.{property_path}'{suffix}."
            )
        return _failure(f"Failed to set expression: {res.get('error')}", res)
    except Exception as e:
        logger.error(f"Failed to set expression: {str(e)}")
        return error_response(f"Failed to set expression: {str(e)}")


def find_objects_operation(
    freecad: FreeCADConnection,
    only_text_feedback: bool,
    doc_name: str,
    type_id: str | None = None,
    name_contains: str | None = None,
    has_shape: bool | None = None,
    volume_min: float | None = None,
    volume_max: float | None = None,
    limit: int = 100,
    include_screenshot: bool = True,
    view_name: str = "Isometric",
) -> ToolResponse:
    try:
        res = freecad.find_objects(doc_name, type_id, name_contains, has_shape,
                                   volume_min, volume_max, limit)
        if not res.get("success"):
            return _failure(f"Failed to search objects: {res.get('error')}", res)
        if not res.get("matches"):
            response = text_response(f"No objects in '{doc_name}' matched the filters.")
        else:
            response = json_response(res)
        skip_screenshot = only_text_feedback or not include_screenshot
        screenshot = None if skip_screenshot else _optional_screenshot(freecad, view_name, doc_name)
        return add_screenshot_if_available(response, screenshot, skip_screenshot)
    except Exception as e:
        logger.error(f"Failed to find objects: {str(e)}")
        return error_response(f"Failed to find objects: {str(e)}")


def create_array_operation(
    freecad: FreeCADConnection,
    only_text_feedback: bool,
    doc_name: str,
    base_name: str,
    array_type: str,
    count_x: int,
    count_y: int,
    count_z: int,
    spacing_x: list[float] | None,
    spacing_y: list[float] | None,
    spacing_z: list[float] | None,
    count: int | None,
    angle: float,
    center: list[float] | None,
    fuse: bool,
    include_screenshot: bool = True,
    view_name: str = "Isometric",
) -> ToolResponse:
    try:
        res = freecad.create_array(doc_name, base_name, array_type, count_x, count_y, count_z,
                                   spacing_x, spacing_y, spacing_z, count, angle, center, fuse)
        if not res.get("success"):
            return _failure(f"Failed to create array: {res.get('error')}", res)
        response = text_response(
            f"Created {res['array_type']} array '{res['array_name']}' "
            f"({res['elements']} element(s), {res['type_id']}) from '{base_name}'."
        )
        skip_screenshot = only_text_feedback or not include_screenshot
        screenshot = None if skip_screenshot else _optional_screenshot(freecad, view_name, doc_name)
        return add_screenshot_if_available(response, screenshot, skip_screenshot)
    except Exception as e:
        logger.error(f"Failed to create array: {str(e)}")
        return error_response(f"Failed to create array: {str(e)}")


def set_appearance_operation(
    freecad: FreeCADConnection,
    only_text_feedback: bool,
    doc_name: str,
    obj_name: str,
    color: list[float] | None,
    transparency: float | None,
    line_color: list[float] | None,
    line_width: float | None,
    include_screenshot: bool = True,
    view_name: str = "Isometric",
) -> ToolResponse:
    try:
        res = freecad.set_appearance(doc_name, obj_name, color, transparency,
                                     line_color, line_width)
        if not res.get("success"):
            return _failure(f"Failed to set appearance: {res.get('error')}", res)
        changed = ", ".join(res.get("changed", []))
        response = text_response(f"Updated appearance of '{res['object']}': {changed}.")
        skip_screenshot = only_text_feedback or not include_screenshot
        screenshot = None if skip_screenshot else _optional_screenshot(freecad, view_name, doc_name)
        return add_screenshot_if_available(response, screenshot, skip_screenshot)
    except Exception as e:
        logger.error(f"Failed to set appearance: {str(e)}")
        return error_response(f"Failed to set appearance: {str(e)}")


def add_drawing_dimension_operation(
    freecad: FreeCADConnection,
    doc_name: str,
    page_name: str,
    view_name: str,
    dim_type: str,
    references: list[str],
    format_spec: str | None,
    arbitrary: bool | None,
    x: float | None,
    y: float | None,
) -> ToolResponse:
    # Text-only: the dimension lives on a 2D drawing page, so a 3D viewport
    # screenshot would not show it. The value renders in DXF/SVG/PDF export.
    try:
        res = freecad.add_drawing_dimension(
            doc_name, page_name, view_name, dim_type, references,
            format_spec, arbitrary, x, y,
        )
        if not res.get("success"):
            return _failure(f"Failed to add dimension: {res.get('error')}", res)
        return text_response(
            f"Added {res['type']} dimension '{res['dimension_name']}' to view "
            f"'{res['view_name']}' on page '{res['page_name']}'."
        )
    except Exception as e:
        logger.error(f"Failed to add drawing dimension: {str(e)}")
        return error_response(f"Failed to add drawing dimension: {str(e)}")


def add_drawing_annotation_operation(
    freecad: FreeCADConnection,
    doc_name: str,
    page_name: str,
    text: Any,
    x: float | None,
    y: float | None,
    text_size: float | None,
) -> ToolResponse:
    # Text-only: annotations live on a 2D drawing page (see above).
    try:
        res = freecad.add_drawing_annotation(doc_name, page_name, text, x, y, text_size)
        if not res.get("success"):
            return _failure(f"Failed to add annotation: {res.get('error')}", res)
        names = ", ".join(res.get("annotation_names", []))
        return text_response(
            f"Added {len(res.get('annotation_names', []))} annotation(s) to page "
            f"'{res['page_name']}': {names}."
        )
    except Exception as e:
        logger.error(f"Failed to add drawing annotation: {str(e)}")
        return error_response(f"Failed to add drawing annotation: {str(e)}")


def auto_dimension_operation(
    freecad: FreeCADConnection,
    doc_name: str,
    page_name: str,
    view_name: str,
    overall: bool = True,
    diameters: bool = True,
    centers: bool = True,
) -> ToolResponse:
    # Text-only: the dimensions live on a 2D drawing page, so a 3D viewport
    # screenshot would not show them (see add_drawing_dimension_operation).
    try:
        res = freecad.auto_dimension(
            doc_name, page_name, view_name, overall, diameters, centers,
        )
        if not res.get("success"):
            return _failure(f"Failed to auto-dimension view: {res.get('error')}", res)
        dimensions = res.get("dimensions", [])
        skipped = res.get("skipped", [])
        if dimensions:
            parts = []
            for dim in dimensions:
                refs = "+".join(dim.get("references", []))
                value = dim.get("value")
                value_text = f" = {value:g}" if isinstance(value, (int, float)) else ""
                parts.append(f"{dim.get('type')}({refs}){value_text}")
            summary = (
                f"Auto-dimensioned view '{res.get('view_name')}' on page "
                f"'{res.get('page_name')}': " + "; ".join(parts) + "."
            )
        else:
            summary = (
                f"Auto-dimensioning view '{res.get('view_name')}' on page "
                f"'{res.get('page_name')}' created no dimensions."
            )
        if skipped:
            reasons = "; ".join(
                f"{entry.get('group')}: {entry.get('reason')}" for entry in skipped
            )
            summary += f" Skipped: {reasons}."
        return text_response(summary)
    except Exception as e:
        logger.error(f"Failed to auto-dimension view: {str(e)}")
        return error_response(f"Failed to auto-dimension view: {str(e)}")


def create_sketch_operation(
    freecad: FreeCADConnection,
    only_text_feedback: bool,
    doc_name: str,
    name: str,
    geometry: list[Any],
    constraints: list[Any] | None,
    attachment: Any,
    body_name: str | None,
    include_screenshot: bool = True,
    view_name: str = "Isometric",
) -> ToolResponse:
    try:
        res = freecad.create_sketch(doc_name, name, geometry, constraints, attachment,
                                    body_name)
        if not res.get("success"):
            return _failure(f"Failed to create sketch: {res.get('error')}", res)
        message = (
            f"Created sketch '{res['sketch_name']}' ({res['geometry_count']} geometries, "
            f"{res['constraint_count']} constraints, DoF {res['dof']}, "
            f"fully constrained: {res['fully_constrained']})."
        )
        if res.get("body_name"):
            message = f"{message} Inside Body '{res['body_name']}'."
        if res.get("warning"):
            message = f"{message} Warning: {res['warning']}"
        response = text_response(message)
        skip_screenshot = only_text_feedback or not include_screenshot
        screenshot = None if skip_screenshot else _optional_screenshot(freecad, view_name, doc_name)
        return add_screenshot_if_available(response, screenshot, skip_screenshot)
    except Exception as e:
        logger.error(f"Failed to create sketch: {str(e)}")
        return error_response(f"Failed to create sketch: {str(e)}")


def create_assembly_operation(
    freecad: FreeCADConnection,
    only_text_feedback: bool,
    doc_name: str,
    name: str,
    members: list[Any] | None,
    include_screenshot: bool = True,
    view_name: str = "Isometric",
) -> ToolResponse:
    try:
        res = freecad.create_assembly(doc_name, name, members)
        if not res.get("success"):
            return _failure(f"Failed to create assembly: {res.get('error')}", res)
        response = text_response(
            f"Created assembly '{res['assembly_name']}' with "
            f"{len(res.get('members', []))} member(s)."
        )
        skip_screenshot = only_text_feedback or not include_screenshot
        screenshot = None if skip_screenshot else _optional_screenshot(freecad, view_name, doc_name)
        return add_screenshot_if_available(response, screenshot, skip_screenshot)
    except Exception as e:
        logger.error(f"Failed to create assembly: {str(e)}")
        return error_response(f"Failed to create assembly: {str(e)}")


def create_link_operation(
    freecad: FreeCADConnection,
    only_text_feedback: bool,
    doc_name: str,
    name: str,
    linked_object: str,
    position: Any,
    rotation: Any,
    scale: float | None,
    include_screenshot: bool = True,
    view_name: str = "Isometric",
) -> ToolResponse:
    try:
        res = freecad.create_link(doc_name, name, linked_object, position, rotation, scale)
        if not res.get("success"):
            return _failure(f"Failed to create link: {res.get('error')}", res)
        response = text_response(
            f"Created link '{res['link_name']}' -> '{res['linked_object']}'."
        )
        skip_screenshot = only_text_feedback or not include_screenshot
        screenshot = None if skip_screenshot else _optional_screenshot(freecad, view_name, doc_name)
        return add_screenshot_if_available(response, screenshot, skip_screenshot)
    except Exception as e:
        logger.error(f"Failed to create link: {str(e)}")
        return error_response(f"Failed to create link: {str(e)}")


def set_placement_operation(
    freecad: FreeCADConnection,
    only_text_feedback: bool,
    doc_name: str,
    obj_name: str,
    position: Any,
    rotation: Any,
    include_screenshot: bool = True,
    view_name: str = "Isometric",
) -> ToolResponse:
    try:
        res = freecad.set_placement(doc_name, obj_name, position, rotation)
        if not res.get("success"):
            return _failure(f"Failed to set placement: {res.get('error')}", res)
        placement = res.get("placement", {})
        base = placement.get("base", [])
        angle = placement.get("rotation_angle_deg", 0)
        response = text_response(
            f"Set placement of '{res['object']}': base {tuple(round(c, 3) for c in base)}, "
            f"rotation {round(angle, 3)} deg."
        )
        skip_screenshot = only_text_feedback or not include_screenshot
        screenshot = None if skip_screenshot else _optional_screenshot(freecad, view_name, doc_name)
        return add_screenshot_if_available(response, screenshot, skip_screenshot)
    except Exception as e:
        logger.error(f"Failed to set placement: {str(e)}")
        return error_response(f"Failed to set placement: {str(e)}")


def cam_profile_operation(
    freecad: FreeCADConnection,
    only_text_feedback: bool,
    doc_name: str,
    target_object: str,
    name: str = "CamProfile",
    tool_diameter: float = 6.0,
    final_depth: float | None = None,
    stepover: float | None = None,
    stepdown: float | None = None,
    postprocessor: str = "fanuc",
    path: str | None = None,
) -> ToolResponse:
    try:
        res = freecad.cam_profile(
            doc_name, target_object, name, tool_diameter, final_depth,
            stepover, stepdown, postprocessor, path,
        )
        if res.get("success"):
            gcode = res.get("gcode") or {}
            toolpath = res.get("toolpath") or {}
            summary = (
                f"CAM profile '{res.get('operation')}' generated G-code "
                f"({toolpath.get('segments', 0)} toolpath segments, "
                f"{gcode.get('size', 0)} bytes) at '{gcode.get('path', '?')}' "
                f"via post processor '{res.get('postprocessor')}'."
            )
            return json_response({"summary": summary, **res})
        return ErrorResponse(json_response({
            "summary": f"CAM profile failed: {res.get('error')}",
            **res,
        }))
    except Exception as e:
        logger.error(f"Failed to generate CAM G-code: {str(e)}")
        return error_response(f"Failed to generate CAM G-code: {str(e)}")


def boolean_operation_operation(
    freecad: FreeCADConnection,
    only_text_feedback: bool,
    doc_name: str,
    operation: str,
    objects: list[str],
    name: str | None,
    include_screenshot: bool = True,
    view_name: str = "Isometric",
) -> ToolResponse:
    try:
        res = freecad.boolean_operation(doc_name, operation, objects, name)
        if not res.get("success"):
            return _failure(f"Failed to apply boolean {operation}: {res.get('error')}", res)
        message = (
            f"Boolean {res.get('operation', operation)} created '{res['object_name']}' "
            f"({res.get('type_id', '?')}) from {len(res.get('inputs', []))} object(s)."
        )
        auxiliary = res.get("auxiliary_objects")
        if auxiliary:
            message = f"{message} Intermediate objects: {', '.join(auxiliary)}."
        response = text_response(message)
        skip_screenshot = only_text_feedback or not include_screenshot
        screenshot = None if skip_screenshot else _optional_screenshot(freecad, view_name, doc_name)
        return add_screenshot_if_available(response, screenshot, skip_screenshot)
    except Exception as e:
        logger.error(f"Failed to apply boolean operation: {str(e)}")
        return error_response(f"Failed to apply boolean operation: {str(e)}")


def fillet_operation(
    freecad: FreeCADConnection,
    only_text_feedback: bool,
    doc_name: str,
    object_name: str,
    edges: list[int],
    radius: float,
    radius2: float | None,
    name: str | None,
    include_screenshot: bool = True,
    view_name: str = "Isometric",
) -> ToolResponse:
    try:
        res = freecad.fillet(doc_name, object_name, edges, radius, radius2, name)
        if not res.get("success"):
            return _failure(f"Failed to fillet: {res.get('error')}", res)
        message = (
            f"Fillet '{res['object_name']}' applied to {len(res.get('edges', []))} edge(s) "
            f"of '{res['base']}' (radius {res.get('radius')})."
        )
        if res.get("warning"):
            message = f"{message} Warning: {res['warning']}"
        response = text_response(message)
        skip_screenshot = only_text_feedback or not include_screenshot
        screenshot = None if skip_screenshot else _optional_screenshot(freecad, view_name, doc_name)
        return add_screenshot_if_available(response, screenshot, skip_screenshot)
    except Exception as e:
        logger.error(f"Failed to fillet: {str(e)}")
        return error_response(f"Failed to fillet: {str(e)}")


def chamfer_operation(
    freecad: FreeCADConnection,
    only_text_feedback: bool,
    doc_name: str,
    object_name: str,
    edges: list[int],
    distance: float,
    distance2: float | None,
    name: str | None,
    include_screenshot: bool = True,
    view_name: str = "Isometric",
) -> ToolResponse:
    try:
        res = freecad.chamfer(doc_name, object_name, edges, distance, distance2, name)
        if not res.get("success"):
            return _failure(f"Failed to chamfer: {res.get('error')}", res)
        message = (
            f"Chamfer '{res['object_name']}' applied to {len(res.get('edges', []))} edge(s) "
            f"of '{res['base']}' (distance {res.get('distance')})."
        )
        if res.get("warning"):
            message = f"{message} Warning: {res['warning']}"
        response = text_response(message)
        skip_screenshot = only_text_feedback or not include_screenshot
        screenshot = None if skip_screenshot else _optional_screenshot(freecad, view_name, doc_name)
        return add_screenshot_if_available(response, screenshot, skip_screenshot)
    except Exception as e:
        logger.error(f"Failed to chamfer: {str(e)}")
        return error_response(f"Failed to chamfer: {str(e)}")


def add_drawing_section_operation(
    freecad: FreeCADConnection,
    doc_name: str,
    page_name: str,
    base_view_name: str,
    direction: Any,
    origin: Any,
    symbol: str | None,
    section_direction: str | None,
    x: float | None,
    y: float | None,
    scale: float | None,
) -> ToolResponse:
    # Text-only: the section lives on a 2D drawing page, so a 3D viewport
    # screenshot would not show it (see add_drawing_dimension_operation).
    try:
        res = freecad.add_drawing_section(
            doc_name, page_name, base_view_name, direction, origin,
            symbol, section_direction, x, y, scale,
        )
        if not res.get("success"):
            return _failure(f"Failed to add section: {res.get('error')}", res)
        return text_response(
            f"Added section view '{res['section_name']}' from '{res['base_view']}' "
            f"on page '{res['page_name']}'."
        )
    except Exception as e:
        logger.error(f"Failed to add drawing section: {str(e)}")
        return error_response(f"Failed to add drawing section: {str(e)}")


def add_drawing_bom_operation(
    freecad: FreeCADConnection,
    doc_name: str,
    page_name: str,
    items: list[Any] | None,
    x: float | None,
    y: float | None,
    sheet_name: str | None,
) -> ToolResponse:
    # Text-only: the BOM lives on a 2D drawing page (see above).
    try:
        res = freecad.add_drawing_bom(doc_name, page_name, items, x, y, sheet_name)
        if not res.get("success"):
            return _failure(f"Failed to add BOM: {res.get('error')}", res)
        return text_response(
            f"Added BOM '{res['bom_view_name']}' ({res['rows']} row(s), sheet "
            f"'{res['sheet_name']}') to page '{res['page_name']}'."
        )
    except Exception as e:
        logger.error(f"Failed to add drawing BOM: {str(e)}")
        return error_response(f"Failed to add drawing BOM: {str(e)}")


def create_body_operation(
    freecad: FreeCADConnection,
    only_text_feedback: bool,
    doc_name: str,
    name: str,
    include_screenshot: bool = True,
    view_name: str = "Isometric",
) -> ToolResponse:
    try:
        res = freecad.create_body(doc_name, name)
        if not res.get("success"):
            return _failure(f"Failed to create body: {res.get('error')}", res)
        response = text_response(f"Created PartDesign body '{res['body_name']}'.")
        skip_screenshot = only_text_feedback or not include_screenshot
        screenshot = None if skip_screenshot else _optional_screenshot(freecad, view_name, doc_name)
        return add_screenshot_if_available(response, screenshot, skip_screenshot)
    except Exception as e:
        logger.error(f"Failed to create body: {str(e)}")
        return error_response(f"Failed to create body: {str(e)}")


def create_pad_operation(
    freecad: FreeCADConnection,
    only_text_feedback: bool,
    doc_name: str,
    body_name: str,
    profile: str,
    length: float,
    reversed: bool,
    midplane: bool,
    name: str | None,
    include_screenshot: bool = True,
    view_name: str = "Isometric",
) -> ToolResponse:
    try:
        res = freecad.create_pad(doc_name, body_name, profile, length,
                                 reversed, midplane, name)
        detail = f"length {res['length']}, midplane {res['midplane']}"
        response = text_response(
            f"Created pad '{res['feature_name']}' on body '{res['body_name']}' "
            f"(profile '{res['profile']}', {detail})."
        )
        skip_screenshot = only_text_feedback or not include_screenshot
        screenshot = None if skip_screenshot else _optional_screenshot(freecad, view_name, doc_name)
        return add_screenshot_if_available(response, screenshot, skip_screenshot)
    except Exception as e:
        logger.error(f"Failed to create pad: {str(e)}")
        return error_response(f"Failed to create pad: {str(e)}")


def create_pocket_operation(
    freecad: FreeCADConnection,
    only_text_feedback: bool,
    doc_name: str,
    body_name: str,
    profile: str,
    length: float,
    reversed: bool,
    midplane: bool,
    name: str | None,
    include_screenshot: bool = True,
    view_name: str = "Isometric",
) -> ToolResponse:
    try:
        res = freecad.create_pocket(doc_name, body_name, profile, length,
                                    reversed, midplane, name)
        detail = f"length {res['length']}, midplane {res['midplane']}"
        response = text_response(
            f"Created pocket '{res['feature_name']}' on body '{res['body_name']}' "
            f"(profile '{res['profile']}', {detail})."
        )
        skip_screenshot = only_text_feedback or not include_screenshot
        screenshot = None if skip_screenshot else _optional_screenshot(freecad, view_name, doc_name)
        return add_screenshot_if_available(response, screenshot, skip_screenshot)
    except Exception as e:
        logger.error(f"Failed to create pocket: {str(e)}")
        return error_response(f"Failed to create pocket: {str(e)}")


def create_revolution_operation(
    freecad: FreeCADConnection,
    only_text_feedback: bool,
    doc_name: str,
    body_name: str,
    profile: str,
    axis_name: str,
    angle: float,
    reversed: bool,
    midplane: bool,
    name: str | None,
    include_screenshot: bool = True,
    view_name: str = "Isometric",
) -> ToolResponse:
    try:
        res = freecad.create_revolution(doc_name, body_name, profile, axis_name,
                                        angle, reversed, midplane, name)
        detail = f"angle {res['angle']} deg"
        response = text_response(
            f"Created revolution '{res['feature_name']}' on body '{res['body_name']}' "
            f"(profile '{res['profile']}', {detail})."
        )
        skip_screenshot = only_text_feedback or not include_screenshot
        screenshot = None if skip_screenshot else _optional_screenshot(freecad, view_name, doc_name)
        return add_screenshot_if_available(response, screenshot, skip_screenshot)
    except Exception as e:
        logger.error(f"Failed to create revolution: {str(e)}")
        return error_response(f"Failed to create revolution: {str(e)}")


def create_pattern_operation(
    freecad: FreeCADConnection,
    only_text_feedback: bool,
    doc_name: str,
    body_name: str,
    pattern_type: str,
    originals: list[str],
    direction: Any,
    axis: Any,
    length: float | None,
    angle: float | None,
    occurrences: int,
    reversed: bool,
    name: str | None,
    include_screenshot: bool = True,
    view_name: str = "Isometric",
) -> ToolResponse:
    try:
        res = freecad.create_pattern(doc_name, body_name, pattern_type, originals,
                                     direction, axis, length, angle, occurrences,
                                     reversed, name)
        detail = (f"length {res['length']}" if "length" in res
                  else f"angle {res['angle']} deg")
        response = text_response(
            f"Created {res['pattern_type']} pattern '{res['feature_name']}' on body "
            f"'{res['body_name']}' ({len(res['originals'])} original(s), "
            f"{res['occurrences']} occurrences, {detail})."
        )
        skip_screenshot = only_text_feedback or not include_screenshot
        screenshot = None if skip_screenshot else _optional_screenshot(freecad, view_name, doc_name)
        return add_screenshot_if_available(response, screenshot, skip_screenshot)
    except Exception as e:
        logger.error(f"Failed to create pattern: {str(e)}")
        return error_response(f"Failed to create pattern: {str(e)}")


def measure_distance_operation(
    freecad: FreeCADConnection,
    doc_name: str,
    object1: str,
    object2: str,
) -> ToolResponse:
    # Text-only: a read-only measurement, like get_mass_properties.
    try:
        res = freecad.measure_distance(doc_name, object1, object2)
        if not res.get("success"):
            return _failure(f"Failed to measure distance: {res.get('error')}", res)
        return text_response(
            f"Distance between '{res['object1']}' and '{res['object2']}': "
            f"{res['distance']}."
        )
    except Exception as e:
        logger.error(f"Failed to measure distance: {str(e)}")
        return error_response(f"Failed to measure distance: {str(e)}")


def measure_angle_operation(
    freecad: FreeCADConnection,
    doc_name: str,
    object1: str,
    object2: str,
    sub1: Any,
    sub2: Any,
) -> ToolResponse:
    # Text-only: a read-only measurement, like get_mass_properties.
    try:
        res = freecad.measure_angle(doc_name, object1, object2, sub1, sub2)
        if not res.get("success"):
            return _failure(f"Failed to measure angle: {res.get('error')}", res)
        first, second = res["object1"], res["object2"]
        return text_response(
            f"Angle between '{first['name']}' ({first['reference']}) and "
            f"'{second['name']}' ({second['reference']}): {res['angle_degrees']} deg."
        )
    except Exception as e:
        logger.error(f"Failed to measure angle: {str(e)}")
        return error_response(f"Failed to measure angle: {str(e)}")


def get_undo_state_operation(
    freecad: FreeCADConnection,
    doc_name: str,
) -> ToolResponse:
    try:
        res = freecad.get_undo_state(doc_name)
        if res.get("success"):
            return json_response({
                "summary": (
                    f"Document '{res.get('document')}': {res.get('undo_count')} undo "
                    f"and {res.get('redo_count')} redo step(s) available"
                    + ("" if res.get("undo_recorded") else
                       " (undo is not being recorded: UndoMode is off)").rstrip() + "."
                ),
                **res,
            })
        return ErrorResponse(json_response({
            "summary": f"Undo state unavailable: {res.get('error')}",
            **res,
        }))
    except Exception as e:
        logger.error(f"Failed to read undo state: {str(e)}")
        return error_response(f"Failed to read undo state: {str(e)}")


def undo_operation(
    freecad: FreeCADConnection,
    doc_name: str,
    steps: int,
) -> ToolResponse:
    try:
        res = freecad.undo(doc_name, steps)
        return _step_response(res, "undo", "Undid")
    except Exception as e:
        logger.error(f"Failed to undo: {str(e)}")
        return error_response(f"Failed to undo: {str(e)}")


def redo_operation(
    freecad: FreeCADConnection,
    doc_name: str,
    steps: int,
) -> ToolResponse:
    try:
        res = freecad.redo(doc_name, steps)
        return _step_response(res, "redo", "Redid")
    except Exception as e:
        logger.error(f"Failed to redo: {str(e)}")
        return error_response(f"Failed to redo: {str(e)}")


def _step_response(res: dict[str, Any], direction: str, verb: str) -> ToolResponse:
    """Report a partial undo as partial: the steps applied are what matters."""
    applied = res.get("steps_applied", 0)
    labels = res.get("applied_labels", [])
    detail = ", ".join(reversed(labels)) if labels else "no named step"
    if res.get("success"):
        return json_response({
            "summary": (
                f"{verb} {applied} step(s) in '{res.get('document')}': {detail}. "
                f"{res.get('state_after', {}).get('undo_count', '?')} undo step(s) remain."
            ),
            **res,
        })
    # A step that failed midway left the document changed; say so explicitly
    # rather than reporting the whole call as a no-op.
    summary = f"{direction.capitalize()} failed: {res.get('error')}"
    if applied:
        summary += f" {applied} step(s) were already applied: {detail}."
    return ErrorResponse(json_response({"summary": summary, **res}))


def create_design_table_operation(
    freecad: FreeCADConnection,
    doc_name: str,
    name: str,
    parameters: dict[str, Any],
) -> ToolResponse:
    try:
        res = freecad.create_design_table(doc_name, name, parameters)
        if res.get("success"):
            count = len(res.get("parameters", {}))
            return json_response({
                "summary": (
                    f"Created design table '{res.get('sheet')}' with {count} "
                    f"parameter(s); reference them as "
                    f"'{res.get('expression_prefix')}<alias>'."
                ),
                **res,
            })
        return ErrorResponse(json_response({
            "summary": f"Failed to create design table: {res.get('error')}",
            **res,
        }))
    except Exception as e:
        logger.error(f"Failed to create design table: {str(e)}")
        return error_response(f"Failed to create design table: {str(e)}")


def bind_expressions_operation(
    freecad: FreeCADConnection,
    doc_name: str,
    bindings: list[Any],
) -> ToolResponse:
    try:
        res = freecad.bind_expressions(doc_name, bindings)
        if res.get("success"):
            return json_response({
                "summary": f"Bound {res.get('count')} expression(s).",
                **res,
            })
        # A failed batch is rolled back; name the binding that broke it.
        index = res.get("failed_index")
        where = f" at binding {index}" if index is not None else ""
        return ErrorResponse(json_response({
            "summary": f"Failed to bind expressions{where}: {res.get('error')} "
                       f"(the batch was rolled back).",
            **res,
        }))
    except Exception as e:
        logger.error(f"Failed to bind expressions: {str(e)}")
        return error_response(f"Failed to bind expressions: {str(e)}")


def regenerate_operation(
    freecad: FreeCADConnection,
    doc_name: str,
) -> ToolResponse:
    try:
        res = freecad.regenerate(doc_name)
        if res.get("success"):
            count = res.get("recomputed", 0)
            return json_response({
                "summary": (
                    f"Recomputed '{res.get('document')}': {count} object(s) "
                    f"updated." if count else
                    f"Recomputed '{res.get('document')}': already up to date."
                ),
                **res,
            })
        return ErrorResponse(json_response({
            "summary": f"Recompute failed: {res.get('error')}",
            **res,
        }))
    except Exception as e:
        logger.error(f"Failed to recompute: {str(e)}")
        return error_response(f"Failed to recompute: {str(e)}")


def diff_design_operation(
    freecad: FreeCADConnection,
    doc_name: str,
    changes: dict[str, Any],
    table: str | None = None,
    objects: list[str] | None = None,
) -> ToolResponse:
    try:
        res = freecad.diff_design(doc_name, changes, table, objects)
        if res.get("success"):
            changed = [o["name"] for o in res.get("objects", []) if o.get("changed")]
            summary = (
                f"Previewed changes to {', '.join(res.get('changes', {}))} on "
                f"'{res.get('table')}': {len(changed)} object(s) would change"
                + (f" ({', '.join(changed)})" if changed else "") + "."
            )
            if not res.get("restored"):
                summary += " WARNING: the document was not fully restored."
            return json_response({"summary": summary, **res})
        return ErrorResponse(json_response({
            "summary": f"Design diff failed: {res.get('error')}",
            **res,
        }))
    except Exception as e:
        logger.error(f"Failed to diff design: {str(e)}")
        return error_response(f"Failed to diff design: {str(e)}")


def diff_models_operation(
    freecad: FreeCADConnection,
    doc_name: str,
    other_doc: str | None = None,
    file_path: str | None = None,
    objects: list[str] | None = None,
) -> ToolResponse:
    try:
        res = freecad.diff_models(doc_name, other_doc, file_path, objects)
        if res.get("success"):
            reference = res.get("reference", {})
            if reference.get("kind") == "file":
                against = f"file '{reference.get('path')}'"
            else:
                against = f"document '{reference.get('name')}'"
            summary_out = res.get("summary", {})
            if res.get("identical"):
                summary = f"'{res.get('document')}' is identical to {against}."
            else:
                parts = [
                    f"{summary_out.get('changed', 0)} changed",
                    f"{summary_out.get('added', 0)} added",
                    f"{summary_out.get('removed', 0)} removed",
                    f"{summary_out.get('renamed', 0)} renamed",
                ]
                summary = (
                    f"Compared '{res.get('document')}' against {against}: "
                    + ", ".join(parts) + "."
                )
            return json_response({"summary": summary, **res})
        return ErrorResponse(json_response({
            "summary": f"Model comparison failed: {res.get('error')}",
            **res,
        }))
    except Exception as e:
        logger.error(f"Failed to compare models: {str(e)}")
        return error_response(f"Failed to compare models: {str(e)}")


def validate_drawing_operation(
    freecad: FreeCADConnection,
    doc_name: str,
    page: str | None = None,
) -> ToolResponse:
    try:
        res = freecad.validate_drawing(doc_name, page)
        if res.get("success"):
            pages_checked = res.get("pages_checked", 0)
            issue_count = res.get("issue_count", 0)
            if res.get("valid"):
                summary = (
                    f"Drawing validation passed: {pages_checked} page(s) "
                    "checked, no issues found."
                )
            else:
                parts = [
                    f"{count} {kind}"
                    for kind, count in sorted(res.get("summary", {}).items())
                ]
                summary = (
                    f"Drawing validation found {issue_count} issue(s) across "
                    f"{pages_checked} page(s): " + ", ".join(parts) + "."
                )
            return json_response({"summary": summary, **res})
        return ErrorResponse(json_response({
            "summary": f"Drawing validation failed: {res.get('error')}",
            **res,
        }))
    except Exception as e:
        logger.error(f"Failed to validate drawing: {str(e)}")
        return error_response(f"Failed to validate drawing: {str(e)}")


def check_mesh_operation(
    freecad: FreeCADConnection,
    doc_name: str,
    mesh: str | None = None,
) -> ToolResponse:
    try:
        res = freecad.check_mesh(doc_name, mesh)
        if res.get("success"):
            checked = res.get("objects_checked", 0)
            if res.get("ok"):
                summary = (
                    f"Mesh check passed: {checked} object(s) checked, "
                    "all healthy."
                )
            else:
                problems = [
                    entry["name"] for entry in res.get("objects", [])
                    if not entry.get("ok")
                ]
                summary = (
                    f"Mesh check found problems in {len(problems)} of "
                    f"{checked} object(s): " + ", ".join(problems) + "."
                )
            return json_response({"summary": summary, **res})
        return ErrorResponse(json_response({
            "summary": f"Mesh check failed: {res.get('error')}",
            **res,
        }))
    except Exception as e:
        logger.error(f"Failed to check mesh: {str(e)}")
        return error_response(f"Failed to check mesh: {str(e)}")


def repair_mesh_operation(
    freecad: FreeCADConnection,
    doc_name: str,
    mesh: str | None = None,
    max_hole_edges: int = 1000,
) -> ToolResponse:
    try:
        res = freecad.repair_mesh(doc_name, mesh, max_hole_edges)
        if res.get("success"):
            repaired = res.get("objects_repaired", 0)
            fixed = sum(1 for entry in res.get("meshes", [])
                        if entry.get("fixed"))
            summary = (
                f"Repaired {repaired} mesh object(s): {fixed} healthy now, "
                f"{repaired - fixed} still need attention."
            )
            return json_response({"summary": summary, **res})
        return ErrorResponse(json_response({
            "summary": f"Mesh repair failed: {res.get('error')}",
            **res,
        }))
    except Exception as e:
        logger.error(f"Failed to repair mesh: {str(e)}")
        return error_response(f"Failed to repair mesh: {str(e)}")


def heal_shape_operation(
    freecad: FreeCADConnection,
    doc_name: str,
    shape: str | None = None,
) -> ToolResponse:
    try:
        res = freecad.heal_shape(doc_name, shape)
        if res.get("success"):
            checked = res.get("objects_healed", 0)
            if res.get("healed"):
                summary = (
                    f"Shape healing passed: {checked} object(s) checked, "
                    "all healthy."
                )
            else:
                problems = [
                    entry["name"] for entry in res.get("shapes", [])
                    if not entry.get("healed")
                ]
                summary = (
                    f"Shape healing found problems in {len(problems)} of "
                    f"{checked} object(s): " + ", ".join(problems) + "."
                )
            return json_response({"summary": summary, **res})
        return ErrorResponse(json_response({
            "summary": f"Shape healing failed: {res.get('error')}",
            **res,
        }))
    except Exception as e:
        logger.error(f"Failed to heal shape: {str(e)}")
        return error_response(f"Failed to heal shape: {str(e)}")


def audit_model_operation(
    freecad: FreeCADConnection,
    doc_name: str,
) -> ToolResponse:
    try:
        res = freecad.audit_model(doc_name)
        if res.get("success"):
            verdict = res.get("verdict")
            errors = res.get("error_count", 0)
            warnings = res.get("warning_count", 0)
            infos = res.get("info_count", 0)
            if verdict == "pass":
                summary = "Model audit passed: no issues found."
            elif verdict == "warn":
                summary = (
                    f"Model audit passed with warnings: {warnings} "
                    f"warning(s), {infos} info."
                )
            else:
                summary = (
                    f"Model audit failed: {errors} error(s), "
                    f"{warnings} warning(s), {infos} info."
                )
            return json_response({"summary": summary, **res})
        return ErrorResponse(json_response({
            "summary": f"Model audit failed: {res.get('error')}",
            **res,
        }))
    except Exception as e:
        logger.error(f"Failed to audit model: {str(e)}")
        return error_response(f"Failed to audit model: {str(e)}")


def parameter_study_operation(
    freecad: FreeCADConnection,
    doc_name: str,
    mode: str,
    table: str | None = None,
    variants: list[dict[str, Any]] | None = None,
    parameter: str | None = None,
    values: list[Any] | None = None,
    objects: list[str] | None = None,
) -> ToolResponse:
    try:
        res = freecad.parameter_study(doc_name, mode, table, variants,
                                      parameter, values, objects)
        if res.get("success"):
            studies = res.get("studies", [])
            failed = [s["label"] for s in studies if s.get("error")]
            moved = sum(
                1 for s in studies
                if any(o.get("changed") for o in s.get("objects", []))
            )
            parts = [f"{len(studies)} experiment(s)", f"{moved} moved geometry"]
            if failed:
                parts.append(f"{len(failed)} failed")
            if not res.get("restored"):
                parts.append("restore incomplete")
            if res.get("recompute_errors"):
                parts.append("recompute errors")
            summary = (
                f"Parameter study ({res.get('mode')}) on '{res.get('table')}': "
                + ", ".join(parts) + "."
            )
            return json_response({"summary": summary, **res})
        return ErrorResponse(json_response({
            "summary": f"Parameter study failed: {res.get('error')}",
            **res,
        }))
    except Exception as e:
        logger.error(f"Failed to run parameter study: {str(e)}")
        return error_response(f"Failed to run parameter study: {str(e)}")


def export_validate_operation(
    freecad: FreeCADConnection,
    doc_name: str,
    objects: list[str] | None = None,
    formats: list[str] | None = None,
    cad_tolerance_percent: float = 0.5,
    mesh_tolerance_percent: float = 5.0,
) -> ToolResponse:
    try:
        res = freecad.export_validate(doc_name, objects, formats,
                                      cad_tolerance_percent,
                                      mesh_tolerance_percent)
        if res.get("success"):
            run = res.get("checks_run", 0)
            failures = res.get("failures", [])
            if res.get("ok"):
                summary = (
                    f"Export validation passed: {run} round-trip(s) within "
                    "tolerance."
                )
            else:
                labels = ", ".join(
                    f"{c['object']} ({c['format']})" for c in failures)
                summary = (
                    f"Export validation found {len(failures)} of {run} "
                    f"round-trip(s) outside tolerance: {labels}."
                )
            return json_response({"summary": summary, **res})
        return ErrorResponse(json_response({
            "summary": f"Export validation failed: {res.get('error')}",
            **res,
        }))
    except Exception as e:
        logger.error(f"Failed to validate export: {str(e)}")
        return error_response(f"Failed to validate export: {str(e)}")


def create_standard_part_operation(
    freecad: FreeCADConnection,
    doc_name: str,
    kind: str,
    name: str = "StdPart",
    size: str | None = None,
    params: dict[str, Any] | None = None,
) -> ToolResponse:
    try:
        res = freecad.create_standard_part(doc_name, kind, name, size, params)
        if res.get("success"):
            summary = (
                f"Created {res.get('kind')} '{res.get('object')}' "
                f"({res.get('volume_mm3')} mm3, "
                f"{res.get('solids')} solid(s))."
            )
            return json_response({"summary": summary, **res})
        return ErrorResponse(json_response({
            "summary": f"Standard part creation failed: {res.get('error')}",
            **res,
        }))
    except Exception as e:
        logger.error(f"Failed to create standard part: {str(e)}")
        return error_response(f"Failed to create standard part: {str(e)}")


def check_printability_operation(
    freecad: FreeCADConnection,
    doc_name: str,
    object_names: list[str] | None = None,
    overhang_angle: float = 45.0,
    min_wall_thickness: float = 0.0,
    max_thickness_samples: int = 120,
) -> ToolResponse:
    try:
        res = freecad.check_printability(doc_name, object_names,
                                         overhang_angle, min_wall_thickness,
                                         max_thickness_samples)
        if res.get("success"):
            checked = res.get("objects_checked", 0)
            verdict = res.get("verdict", "pass")
            problems = [entry for entry in res.get("objects", [])
                        if entry.get("verdict") != "pass"]
            if not problems:
                summary = (f"Printability check passed: {checked} object(s) "
                           "checked, all ready.")
            else:
                detail = "; ".join(
                    f"{entry['name']}: {entry.get('verdict')}"
                    + (f" ({'; '.join(entry.get('findings', []))})"
                       if entry.get("findings") else "")
                    for entry in problems)
                summary = (f"Printability check: {verdict} -- "
                           f"{len(problems)} of {checked} object(s) need "
                           f"attention: {detail}.")
            return json_response({"summary": summary, **res})
        return ErrorResponse(json_response({
            "summary": f"Printability check failed: {res.get('error')}",
            **res,
        }))
    except Exception as e:
        logger.error(f"Failed to check printability: {str(e)}")
        return error_response(f"Failed to check printability: {str(e)}")


def slice_model_operation(
    freecad: FreeCADConnection,
    doc_name: str,
    object_name: str,
    height: float,
    fmt: str = "dxf",
    path: str | None = None,
) -> ToolResponse:
    try:
        res = freecad.slice_model(doc_name, object_name, height, fmt, path)
        if res.get("success"):
            summary = (
                f"{res['format'].upper()} cross-section of "
                f"'{res.get('object')}' at z={res.get('height'):g} written "
                f"to '{res['path']}' ({res['size']} bytes): "
                f"{res.get('wires')} wire(s), area "
                f"{res.get('area', 0.0):.2f} mm2."
            )
            return json_response({"summary": summary, **res})
        return ErrorResponse(json_response({
            "summary": f"Cross-section slicing failed: {res.get('error')}",
            **res,
        }))
    except Exception as e:
        logger.error(f"Failed to slice model: {str(e)}")
        return error_response(f"Failed to slice model: {str(e)}")
