import FreeCAD
import FreeCADGui

import base64
import io
import json
import math
import os
import tempfile
import threading
import time
import uuid
from collections.abc import Callable
from typing import Any
from xmlrpc.client import Fault

from rpc_server.commands import register_commands, schedule_toggle_sync
from rpc_server.fem_executor import run_fem_analysis as _run_fem_analysis
from rpc_server.fem_meshing import fem_mesh as _fem_mesh
from rpc_server.fem_results import fem_results as _fem_results
from rpc_server.assembly_joints import (
    create_joint as _create_joint,
    ground_component as _ground_component,
    list_joints as _list_joints,
    solve_assembly as _solve_assembly,
)
from rpc_server.auto_mate import auto_mate as _auto_mate
from rpc_server.dxf_solid import dxf_to_solid as _dxf_to_solid
from rpc_server.cam import cam_profile as _cam_profile
from rpc_server.standard_parts import create_standard_part as _create_standard_part
from rpc_server.gui_dispatch import (
    cleanup_waker,
    dispatch_to_gui,
    dispatch_generation,
    get_dispatch_status,
    get_task_status,
    init_waker,
    log_error,
    post_to_gui,
    request_shutdown,
    start_heartbeat,
)
from rpc_server.ip_filter import FilteredXMLRPCServer, validate_allowed_ips
from rpc_server.object_factory import create_object_gui, edit_object_gui
from rpc_server.parts_library import get_parts_list, insert_part_from_library
from rpc_server.property_mapper import Object
from rpc_server.serialize import serialize_object
from rpc_server.settings import load_settings, save_settings
from rpc_server.stdout_capture import capture_stdout
from rpc_server.script_state import ScriptState
from rpc_server.access_policy import AccessPolicy, BLOCKED_METHODS, SCOPED_METHODS, denied
from rpc_server.script_transaction import ScriptTransaction
from rpc_server.design_table import (
    bind_expressions as _bind_expressions,
    create_design_table as _create_design_table,
    diff_design as _diff_design,
    parameter_study as _parameter_study,
    regenerate as _regenerate,
)
from rpc_server.model_diff import diff_models as _diff_models
from rpc_server.drawing_validation import validate_drawing as _validate_drawing
from rpc_server.mesh_repair import check_mesh as _check_mesh, repair_mesh as _repair_mesh
from rpc_server.heal_shape import heal_shape as _heal_shape
from rpc_server.model_audit import audit_model as _audit_model
from rpc_server.printability import (
    check_printability as _check_printability,
    slice_model as _slice_model,
)
from rpc_server.undo_history import get_undo_state as _get_undo_state
from rpc_server.undo_history import redo as _redo_document, undo as _undo_document
from rpc_server.version import PROTOCOL_VERSION, __version__ as ADDON_VERSION
from rpc_server.view_manager import get_displayed_3d_view, save_active_screenshot
from rpc_server.drawings import (
    create_page as _create_drawing_page,
    export_page as _export_drawing_page,
    add_dimension as _add_drawing_dimension,
    add_annotation as _add_drawing_annotation,
    add_section_view as _add_drawing_section_view,
    add_bom as _add_drawing_bom,
    create_drawing_package as _create_drawing_package,
    export_bom as _export_bom,
)
from rpc_server.drawing_dimensions import auto_dimension as _auto_dimension
from rpc_server.solids import (
    boolean_operation as _boolean_operation,
    fillet as _fillet,
    chamfer as _chamfer,
)
from rpc_server.file_transfer import (
    export_dxf as _export_dxf,
    export_from as _export_objects_from,
    import_into as _import_file_into,
)
from rpc_server.export_validate import export_validate as _export_validate
from rpc_server.measurements import (
    check_interference as _check_interference,
    interference_pairs as _interference_pairs,
    inspect_model as _inspect_model,
    measure_angle as _measure_angle,
    measure_distance as _measure_distance,
    shape_report as _shape_report,
)
from rpc_server.sheets import read_sheet as _read_sheet, write_cells as _write_cells
from rpc_server.search import filter_objects as _filter_objects
from rpc_server.arrays import create_array as _create_draft_array
from rpc_server.appearance import apply_appearance as _apply_appearance
from rpc_server.sketches import create_sketch as _create_sketch
from rpc_server.part_design import (
    create_body as _create_body,
    create_pad as _create_pad,
    create_pocket as _create_pocket,
    create_pattern as _create_pattern,
    create_revolution as _create_revolution,
)
from rpc_server.assemblies import (
    create_assembly as _create_assembly,
    create_link as _create_link,
    set_placement as _set_placement,
)

rpc_server_thread = None
rpc_server_instance = None
_stop_thread = None  # drains shutdown off the GUI thread; see stop_rpc_server
_listener_state = "stopped"
_server_id = uuid.uuid4().hex
_applied_settings: dict[str, Any] | None = None
_scripts = ScriptState()
_job_status_message = ""

# Persistent namespace for execute_code / execute_code_async. A dedicated dict
# (instead of this module's globals()) keeps user code from shadowing server
# internals like dispatch_to_gui while preserving the documented pattern of
# sharing module-level variables between successive calls.
_EXEC_NAMESPACE: dict[str, Any] = {
    "FreeCAD": FreeCAD,
    "App": FreeCAD,
    "FreeCADGui": FreeCADGui,
    "Gui": FreeCADGui,
}
_async_execution = threading.local()

# Background jobs started by execute_code_async, newest last. Errors raised off
# the GUI thread used to reach only the Report View; the registry lets the
# client read them via get_async_status. Retain all running jobs and bound only
# completed history, in completion order.
_ASYNC_JOBS: dict[str, dict[str, Any]] = {}
_ASYNC_JOBS_LOCK = threading.Lock()
_ASYNC_JOBS_KEEP = 20


def _record_job(job_id: str, **fields: Any) -> None:
    with _ASYNC_JOBS_LOCK:
        job = _ASYNC_JOBS.pop(job_id, {"id": job_id})
        job.update(fields)
        _ASYNC_JOBS[job_id] = job
        finished = [
            key for key, value in _ASYNC_JOBS.items()
            if value.get("state") in {"done", "failed"}
        ]
        for key in finished[:max(0, len(finished) - _ASYNC_JOBS_KEEP)]:
            del _ASYNC_JOBS[key]


def _ok(res) -> bool:
    """True when a GUI-thread handler returned success."""
    return res is True


def _err(res) -> dict:
    """Convert any non-True result (error string or timeout dict) to a failure dict."""
    if isinstance(res, dict):
        return {"mutation_outcome": "partial_or_unknown", **res}
    return {"success": False, "error": str(res), "mutation_outcome": "partial_or_unknown"}


def _claim_script(owner: str, generation: int) -> dict[str, Any] | None:
    dispatch = get_dispatch_status()
    if not dispatch["accepting"] or generation != dispatch_generation() or dispatch["state"] == "stuck":
        return {"success": False, "code": "SCRIPT_UNAVAILABLE", "mutation_outcome": "not_started",
                "error": "Script execution unavailable while dispatch is stopped or stuck."}
    if not _scripts.claim(owner):
        return {"success": False, "code": "SCRIPT_BUSY", "mutation_outcome": "not_started",
                "error": "Another script owns the shared namespace; wait for it to finish before retrying.",
                "script_execution": _scripts.snapshot()}
    return None


def _refresh_job_status() -> None:
    """Reconcile the GUI indicator with live jobs instead of clearing by job."""
    def update() -> None:
        global _job_status_message
        with _ASYNC_JOBS_LOCK:
            count = sum(job.get("state") == "running" for job in _ASYNC_JOBS.values())
        bar = FreeCADGui.getMainWindow().statusBar()
        current = bar.currentMessage()
        if count:
            if current in ("", "MCP: processing…", _job_status_message):
                _job_status_message = f"MCP: {count} background task(s) running…"
                bar.showMessage(_job_status_message)
        elif _job_status_message and current == _job_status_message:
            bar.clearMessage()
            _job_status_message = ""
    post_to_gui(update)


def _commit_async(fn: Callable[[], Any], timeout: float = 120) -> Any:
    """Run an async script's document/view writes on the GUI thread."""
    if not getattr(_async_execution, "active", False):
        raise RuntimeError("commit() is only available inside execute_code_async workers")
    res = dispatch_to_gui(
        lambda: (fn(),), timeout=timeout, operation_name="async_commit",
        expected_generation=_async_execution.generation,
    )
    if isinstance(res, tuple):
        return res[0]
    error = _err(res)
    raise RuntimeError(f"commit() failed: {json.dumps(error, default=str)}")


# Keep one live namespace, including the helper: saved functions retain this
# dictionary as their globals. The thread-local guard prevents a GUI callback
# or synchronous script from waiting on its own GUI thread through commit().
_EXEC_NAMESPACE["commit"] = _commit_async


def _query_on_gui(task: Callable[[], Any], operation: str, generation: int | None = None) -> Any:
    """Preserve query results while reporting dispatch failures as RPC faults."""
    # A tuple distinguishes valid results (including None and empty lists)
    # from the dispatcher's error strings and failure dictionaries.
    res = dispatch_to_gui(lambda: (task(),), operation_name=operation, expected_generation=generation)
    if isinstance(res, tuple):
        return res[0]
    error = _err(res)
    code = error.get("code", "GUI_DISPATCH_FAILED")
    raise Fault(1, f"{code}: {json.dumps(error, default=str)}")


class FreeCADRPC:
    """RPC server for FreeCAD"""
    TIMEOUT = 60               # generous wait for GUI thread to become free
    EXECUTE_CODE_TIMEOUT = 90  # GUI-thread execution; use execute_code_async for heavy OCCT ops
    # Ceiling for a caller-supplied execute_code timeout. A GUI task cannot be
    # cancelled once started, so an unbounded wait would hide a wedged GUI
    # thread from the caller indefinitely.
    MAX_EXECUTE_CODE_TIMEOUT = 1800

    def __init__(self, settings: dict[str, Any] | None = None) -> None:
        self._policy = AccessPolicy.from_settings(load_settings() if settings is None else settings)
        self._policy_task_ids: set[str] = set()
        self._generation = dispatch_generation()

    def _dispatch_gui(self, task: Callable[[], Any], **kwargs: Any) -> Any:
        def checked() -> Any:
            try:
                return task()
            except PermissionError as exc:
                if not self._policy.restricted:
                    raise
                return denied(str(exc))
        result = dispatch_to_gui(checked, expected_generation=self._generation, **kwargs)
        if isinstance(result, dict) and isinstance(result.get("task_id"), str):
            self._policy_task_ids.add(result["task_id"])
        return result

    def restricted_call(self, method: str, params: list[Any]) -> Any:
        """Execute only on a restricted listener, without a check/call race."""
        if not self._policy.restricted:
            raise Fault(403, "RESTRICTED_MODE: enable restricted_mode in the FreeCAD addon")
        if not isinstance(method, str) or method not in SCOPED_METHODS or not isinstance(params, (list, tuple)):
            raise Fault(403, "RESTRICTED_MODE: method is unavailable")
        return getattr(self, method)(*params)

    def _require_method(self, method: str) -> None:
        if self._policy.restricted and method in BLOCKED_METHODS:
            raise Fault(403, f"RESTRICTED_MODE: {method} is disabled by the addon owner")

    def ping(self):
        return True

    def get_rpc_status(self) -> dict[str, Any]:
        """Report server and GUI-dispatch health without using the GUI thread."""
        dispatch = get_dispatch_status()
        scripts = _scripts.snapshot()
        with _ASYNC_JOBS_LOCK:
            running = [j["id"] for j in _ASYNC_JOBS.values() if j.get("state") == "running"]
        return {
            "success": True,
            "rpc_server": _listener_state,
            "server_id": _server_id,
            "gui_dispatch": dispatch,
            "async_jobs_running": running,
            "script_execution": scripts,
            "configuration": self._configuration_status(),
            "access_policy": self._policy.status(),
            "quiescent": not running and scripts["state"] == "idle"
                         and dispatch["state"] not in {"busy", "stuck"}
                         and dispatch["queued_tasks"] == 0,
            "addon_version": ADDON_VERSION,
            "protocol_version": PROTOCOL_VERSION,
            "execute_code_timeout": self.EXECUTE_CODE_TIMEOUT,
            "max_execute_code_timeout": self.MAX_EXECUTE_CODE_TIMEOUT,
        }

    def _configuration_status(self) -> dict[str, Any]:
        desired = load_settings()
        keys = ("remote_enabled", "allowed_ips", "auth_token", "restricted_mode", "project_roots")
        changed = [key for key in keys if _applied_settings is not None
                   and desired.get(key) != _applied_settings.get(key)]
        return {"restart_required": bool(changed), "changed_fields": changed,
                "applied": None if _applied_settings is None else {
                    "remote_enabled": bool(_applied_settings.get("remote_enabled")),
                    "allowed_ips": _applied_settings.get("allowed_ips", "127.0.0.1"),
                    "authentication_required": bool(_applied_settings.get("auth_token")),
                }}

    def get_task_status(self, task_id: str | None = None) -> dict[str, Any]:
        """Read pending/late GUI results without dispatching to the GUI thread."""
        if self._policy.restricted:
            if task_id is None:
                return {"success": True, "tasks": [t for t in get_task_status()["tasks"]
                        if t["task_id"] in self._policy_task_ids]}
            if task_id not in self._policy_task_ids:
                return denied("Task does not belong to this restricted listener")
        return get_task_status(task_id)

    def get_async_status(self, job_id: str = "") -> dict[str, Any]:
        """Report background jobs without using the GUI thread.

        With ``job_id`` returns that job (state ``running``/``done``/``failed``,
        error and traceback when failed). Without it returns all running jobs
        and up to 20 recently finished jobs. History resets when FreeCAD exits.
        """
        self._require_method("get_async_status")
        with _ASYNC_JOBS_LOCK:
            if job_id:
                job = _ASYNC_JOBS.get(job_id)
                if job is None:
                    return {"success": False, "error": f"unknown async job: {job_id}"}
                return {"success": True, "job": dict(job)}
            return {"success": True, "jobs": [dict(j) for j in _ASYNC_JOBS.values()]}

    def create_document(self, name="New_Document"):
        # The GUI handler reports the document's ACTUAL name — FreeCAD
        # sanitises requested names ("My Doc" -> "My_Doc") and de-duplicates
        # ("Doc" -> "Doc001"); reporting the requested name breaks every
        # follow-up call that uses it.
        res = self._dispatch_gui(
            lambda: self._create_document_gui(name),
            operation_name="create_document",
        )
        if isinstance(res, dict) and res.get("success"):
            return res
        return _err(res)

    def create_object(self, doc_name, obj_data: dict[str, Any]):
        obj = Object(
            name=obj_data.get("Name", "New_Object"),
            type=obj_data["Type"],
            analysis=obj_data.get("Analysis", None),
            properties=obj_data.get("Properties", {}),
        )
        # create_object_gui reports the created object's actual Name (see
        # its docstring) — same sanitise/de-duplicate concern as documents.
        res = self._dispatch_gui(
            lambda: self._create_object_gui(doc_name, obj),
            operation_name="create_object",
        )
        if isinstance(res, dict) and res.get("success"):
            return res
        return _err(res)

    def edit_object(self, doc_name: str, obj_name: str, properties: dict[str, Any]) -> dict[str, Any]:
        obj = Object(
            name=obj_name,
            properties=properties.get("Properties", {}),
        )
        res = self._dispatch_gui(
            lambda: self._edit_object_gui(doc_name, obj),
            operation_name="edit_object",
        )
        if _ok(res):
            return {"success": True, "object_name": obj.name}
        return _err(res)

    def delete_object(self, doc_name: str, obj_name: str):
        res = self._dispatch_gui(
            lambda: self._delete_object_gui(doc_name, obj_name),
            operation_name="delete_object",
        )
        if _ok(res):
            return {"success": True, "object_name": obj_name}
        return _err(res)


    def reload_document(self, doc_name: str) -> dict[str, Any]:
        """Close and re-open a document by name to pick up external file
        changes (e.g. edits made by another process such as `freecadcmd`
        running headlessly). Returns success once the new document is
        loaded from disk, with the name FreeCAD gave it: reopening uses the
        file stem, so it can differ from the requested name.
        """
        self._require_method("reload_document")
        res = self._dispatch_gui(
            lambda: self._reload_document_gui(doc_name),
            operation_name="reload_document",
        )
        if isinstance(res, dict) and res.get("success"):
            return res
        return _err(res)

    def run_fem_analysis(self, doc_name: str, analysis_name: str, timeout: int = 600) -> dict[str, Any]:
        """Run the CalculiX solver on an existing Fem::FemAnalysis and return summary results."""
        self._require_method("run_fem_analysis")
        if isinstance(timeout, bool) or not isinstance(timeout, int) or not 0 < timeout <= 2**31 - 1:
            return {"success": False, "mutation_outcome": "not_started",
                    "error": "timeout must be an integer between 1 and 2147483647 seconds"}
        timeout_s = timeout
        res = self._dispatch_gui(
            lambda: self._run_fem_analysis_gui(doc_name, analysis_name),
            timeout=timeout_s,
            operation_name="run_fem_analysis",
        )
        if isinstance(res, dict):
            return res
        return {"success": False, "error": str(res)}

    def fem_mesh(self, doc_name: str, mesh_name: str, target_name: str,
                 element_size: float | None = None, order: str = "1st",
                 analysis_name: str | None = None) -> dict[str, Any]:
        """Generate a Gmsh mesh of a solid and store it as Fem::FemMeshGmsh."""
        self._require_method("fem_mesh")
        res = self._dispatch_gui(
            lambda: self._fem_mesh_gui(
                doc_name, mesh_name, target_name, element_size, order, analysis_name,
            ),
            operation_name="fem_mesh",
        )
        if isinstance(res, dict):
            return res
        return {"success": False, "error": str(res)}

    def fem_results(self, doc_name: str, analysis_name: str,
                    yield_strength: float | None = None,
                    csv_path: str | None = None) -> dict[str, Any]:
        """Analyse the results of a solved FEM analysis."""
        self._require_method("fem_results")
        res = self._dispatch_gui(
            lambda: self._fem_results_gui(doc_name, analysis_name, yield_strength, csv_path),
            operation_name="fem_results",
        )
        if isinstance(res, dict):
            return res
        return {"success": False, "error": str(res)}

    def export_dxf(self, doc_name: str, obj_names: list[str],
                   path: str | None = None) -> dict[str, Any]:
        """Export document objects to a DXF file."""
        self._require_method("export_dxf")
        res = self._dispatch_gui(
            lambda: self._export_dxf_gui(doc_name, obj_names, path),
            timeout=120,
            operation_name="export_dxf",
        )
        if isinstance(res, dict):
            return res
        return {"success": False, "error": str(res)}

    def check_interference(self, doc_name: str,
                           obj_names: list[str]) -> dict[str, Any]:
        """Report overlapping object pairs with shared volume and distance."""
        self._require_method("check_interference")
        res = self._dispatch_gui(
            lambda: self._check_interference_gui(doc_name, obj_names),
            operation_name="check_interference",
        )
        if isinstance(res, dict):
            return res
        return {"success": False, "error": str(res)}

    def export_bom(self, doc_name: str, path: str | None = None) -> dict[str, Any]:
        """Collect the document's solids into a BOM and write a CSV."""
        self._require_method("export_bom")
        res = self._dispatch_gui(
            lambda: self._export_bom_gui(doc_name, path),
            operation_name="export_bom",
        )
        if isinstance(res, dict):
            return res
        return {"success": False, "error": str(res)}

    def inspect_model(self, doc_name: str) -> dict[str, Any]:
        """Read-only model report: objects, volumes, bounding boxes, interference."""
        self._require_method("inspect_model")
        res = self._dispatch_gui(
            lambda: self._inspect_model_gui(doc_name),
            operation_name="inspect_model",
        )
        if isinstance(res, dict):
            return res
        return {"success": False, "error": str(res)}

    def get_undo_state(self, doc_name: str) -> dict[str, Any]:
        """Report the document's undo/redo capacity and recent entry labels."""
        self._require_method("get_undo_state")
        res = self._dispatch_gui(
            lambda: self._get_undo_state_gui(doc_name),
            operation_name="get_undo_state",
        )
        if isinstance(res, dict):
            return res
        return {"success": False, "error": str(res)}

    def undo(self, doc_name: str, steps: int = 1) -> dict[str, Any]:
        """Undo committed changes; FreeCAD records one entry per transaction."""
        self._require_method("undo")
        res = self._dispatch_gui(
            lambda: self._undo_gui(doc_name, steps, "undo"),
            operation_name="undo",
        )
        if isinstance(res, dict):
            return res
        return {"success": False, "error": str(res)}

    def redo(self, doc_name: str, steps: int = 1) -> dict[str, Any]:
        """Redo changes that were undone."""
        self._require_method("redo")
        res = self._dispatch_gui(
            lambda: self._undo_gui(doc_name, steps, "redo"),
            operation_name="redo",
        )
        if isinstance(res, dict):
            return res
        return {"success": False, "error": str(res)}

    def create_design_table(
        self, doc_name: str, name: str, parameters: dict[str, Any],
    ) -> dict[str, Any]:
        """Create an aliased parameter spreadsheet driving model geometry."""
        self._require_method("create_design_table")
        res = self._dispatch_gui(
            lambda: self._create_design_table_gui(doc_name, name, parameters),
            operation_name="create_design_table",
        )
        if isinstance(res, dict):
            return res
        return {"success": False, "error": str(res)}

    def bind_expressions(self, doc_name: str, bindings: list[Any]) -> dict[str, Any]:
        """Bind object properties to expressions in one atomic transaction."""
        self._require_method("bind_expressions")
        res = self._dispatch_gui(
            lambda: self._bind_expressions_gui(doc_name, bindings),
            operation_name="bind_expressions",
        )
        if isinstance(res, dict):
            return res
        return {"success": False, "error": str(res)}

    def regenerate(self, doc_name: str) -> dict[str, Any]:
        """Recompute the document so spreadsheet-driven geometry refreshes."""
        self._require_method("regenerate")
        res = self._dispatch_gui(
            lambda: self._regenerate_gui(doc_name),
            operation_name="regenerate",
        )
        if isinstance(res, dict):
            return res
        return {"success": False, "error": str(res)}

    def diff_design(
        self, doc_name: str, changes: dict[str, Any],
        table: str | None = None, objects: list[str] | None = None,
    ) -> dict[str, Any]:
        """Preview parameter changes and report the geometric deltas."""
        self._require_method("diff_design")
        res = self._dispatch_gui(
            lambda: self._diff_design_gui(doc_name, changes, table, objects),
            operation_name="diff_design",
        )
        if isinstance(res, dict):
            return res
        return {"success": False, "error": str(res)}

    def parameter_study(
        self, doc_name: str, mode: str, table: str | None = None,
        variants: Any = None, parameter: str | None = None,
        values: Any = None, objects: list[str] | None = None,
    ) -> dict[str, Any]:
        """Run design-table experiments and report geometric sensitivity."""
        self._require_method("parameter_study")
        res = self._dispatch_gui(
            lambda: self._parameter_study_gui(
                doc_name, mode, table, variants, parameter, values, objects),
            operation_name="parameter_study",
        )
        if isinstance(res, dict):
            return res
        return {"success": False, "error": str(res)}

    def diff_models(
        self, doc_name: str, other_doc: str | None = None,
        file_path: str | None = None, objects: list[str] | None = None,
    ) -> dict[str, Any]:
        """Compare the document against another document or an FCStd file."""
        self._require_method("diff_models")
        res = self._dispatch_gui(
            lambda: self._diff_models_gui(doc_name, other_doc, file_path, objects),
            operation_name="diff_models",
        )
        if isinstance(res, dict):
            return res
        return {"success": False, "error": str(res)}

    def validate_drawing(self, doc_name: str, page: str | None = None) -> dict[str, Any]:
        """Run read-only design-rule checks over a drawing page or every page."""
        self._require_method("validate_drawing")
        res = self._dispatch_gui(
            lambda: self._validate_drawing_gui(doc_name, page),
            operation_name="validate_drawing",
        )
        if isinstance(res, dict):
            return res
        return {"success": False, "error": str(res)}

    def check_mesh(self, doc_name: str, mesh: str | None = None) -> dict[str, Any]:
        """Report the health of the document's meshes (read-only)."""
        self._require_method("check_mesh")
        res = self._dispatch_gui(
            lambda: self._check_mesh_gui(doc_name, mesh),
            operation_name="check_mesh",
        )
        if isinstance(res, dict):
            return res
        return {"success": False, "error": str(res)}

    def repair_mesh(self, doc_name: str, mesh: str | None = None,
                    max_hole_edges: int = 1000) -> dict[str, Any]:
        """Conservatively repair the document's meshes in one transaction."""
        self._require_method("repair_mesh")
        res = self._dispatch_gui(
            lambda: self._repair_mesh_gui(doc_name, mesh, max_hole_edges),
            operation_name="repair_mesh",
        )
        if isinstance(res, dict):
            return res
        return {"success": False, "error": str(res)}

    def heal_shape(self, doc_name: str, shape: str | None = None) -> dict[str, Any]:
        """Diagnose and guarded-repair the document's static shapes."""
        self._require_method("heal_shape")
        res = self._dispatch_gui(
            lambda: self._heal_shape_gui(doc_name, shape),
            operation_name="heal_shape",
        )
        if isinstance(res, dict):
            return res
        return {"success": False, "error": str(res)}

    def audit_model(self, doc_name: str) -> dict[str, Any]:
        """Run every read-only validator in one pass and report severity."""
        self._require_method("audit_model")
        res = self._dispatch_gui(
            lambda: self._audit_model_gui(doc_name),
            operation_name="audit_model",
        )
        if isinstance(res, dict):
            return res
        return {"success": False, "error": str(res)}

    def check_printability(self, doc_name: str,
                           object_names: list[str] | None = None,
                           overhang_angle: float = 45.0,
                           min_wall_thickness: float = 0.0,
                           max_thickness_samples: int = 120) -> dict[str, Any]:
        """Assess whether the document's solids are ready for 3D printing."""
        self._require_method("check_printability")
        res = self._dispatch_gui(
            lambda: self._check_printability_gui(
                doc_name, object_names, overhang_angle, min_wall_thickness,
                max_thickness_samples,
            ),
            operation_name="check_printability",
        )
        if isinstance(res, dict):
            return res
        return {"success": False, "error": str(res)}

    def slice_model(self, doc_name: str, object_name: str, height: float,
                    fmt: str = "dxf",
                    path: str | None = None) -> dict[str, Any]:
        """Cut one solid with a horizontal plane and export the section."""
        self._require_method("slice_model")
        res = self._dispatch_gui(
            lambda: self._slice_model_gui(doc_name, object_name, height,
                                          fmt, path),
            timeout=120,
            operation_name="slice_model",
        )
        if isinstance(res, dict):
            return res
        return {"success": False, "error": str(res)}

    def create_joint(self, doc_name: str, name: str, joint_type: str,
                     reference1: Any, reference2: Any,
                     assembly_name: str | None = None) -> dict[str, Any]:
        """Create an assembly joint (Fixed/Revolute/...) between two references."""
        self._require_method("create_joint")
        res = self._dispatch_gui(
            lambda: self._create_joint_gui(
                doc_name, name, joint_type, reference1, reference2, assembly_name,
            ),
            operation_name="create_joint",
        )
        if isinstance(res, dict):
            return res
        return {"success": False, "error": str(res)}

    def auto_mate(self, doc_name: str, reference1: Any, reference2: Any,
                  joint_type: str | None = None, name: str | None = None,
                  assembly_name: str | None = None) -> dict[str, Any]:
        """Infer a joint type from two element references, mate and solve."""
        self._require_method("auto_mate")
        res = self._dispatch_gui(
            lambda: self._auto_mate_gui(
                doc_name, reference1, reference2, joint_type, name, assembly_name,
            ),
            operation_name="auto_mate",
        )
        if isinstance(res, dict):
            return res
        return {"success": False, "error": str(res)}

    def ground_component(self, doc_name: str, object_name: str,
                         assembly_name: str | None = None) -> dict[str, Any]:
        """Fix one assembly component in place."""
        self._require_method("ground_component")
        res = self._dispatch_gui(
            lambda: self._ground_component_gui(doc_name, object_name, assembly_name),
            operation_name="ground_component",
        )
        if isinstance(res, dict):
            return res
        return {"success": False, "error": str(res)}

    def solve_assembly(self, doc_name: str, assembly_name: str | None = None) -> dict[str, Any]:
        """Run the assembly solver so the joints are satisfied."""
        self._require_method("solve_assembly")
        res = self._dispatch_gui(
            lambda: self._solve_assembly_gui(doc_name, assembly_name),
            operation_name="solve_assembly",
        )
        if isinstance(res, dict):
            return res
        return {"success": False, "error": str(res)}

    def list_joints(self, doc_name: str, assembly_name: str | None = None) -> dict[str, Any]:
        """Read-only inventory of the assembly's joints and grounded components."""
        self._require_method("list_joints")
        res = self._dispatch_gui(
            lambda: self._list_joints_gui(doc_name, assembly_name),
            operation_name="list_joints",
        )
        if isinstance(res, dict):
            return res
        return {"success": False, "error": str(res)}

    def dxf_to_solid(self, doc_name: str, path: str, name: str = "DxfSolid",
                     height: float = 10.0) -> dict[str, Any]:
        """Import a DXF profile and extrude its closed regions into solids."""
        self._require_method("dxf_to_solid")
        res = self._dispatch_gui(
            lambda: self._dxf_to_solid_gui(doc_name, path, name, height),
            operation_name="dxf_to_solid",
        )
        if isinstance(res, dict):
            return res
        return {"success": False, "error": str(res)}

    def cam_profile(self, doc_name: str, target_name: str, name: str = "CamProfile",
                    tool_diameter: float = 6.0, final_depth: float | None = None,
                    stepover: float | None = None, stepdown: float | None = None,
                    postprocessor: str = "fanuc", path: str | None = None) -> dict[str, Any]:
        """Create a CAM profile operation on a solid and post it to G-code."""
        self._require_method("cam_profile")
        res = self._dispatch_gui(
            lambda: self._cam_profile_gui(
                doc_name, target_name, name, tool_diameter, final_depth,
                stepover, stepdown, postprocessor, path,
            ),
            timeout=120,
            operation_name="cam_profile",
        )
        if isinstance(res, dict):
            return res
        return {"success": False, "error": str(res)}

    def create_standard_part(self, doc_name: str, kind: str,
                             name: str = "StdPart", size: str | None = None,
                             params: dict[str, Any] | None = None) -> dict[str, Any]:
        """Generate a standard part (bolt, nut, washer, gear, spring, bearing, beam)."""
        self._require_method("create_standard_part")
        res = self._dispatch_gui(
            lambda: self._create_standard_part_gui(doc_name, kind, name, size, params),
            operation_name="create_standard_part",
        )
        if isinstance(res, dict):
            return res
        return {"success": False, "error": str(res)}

    def execute_code_async(self, code: str) -> dict[str, Any]:
        """Start code execution in a background thread and return immediately.

        Use for long-running OCCT *geometry* work (fuse/cut/loft on shapes) that
        would otherwise exceed the MCP timeout. The caller should poll a document
        object for completion status (e.g. check SessionState.Label via get_object).

        Thread-safety contract — read before using this method:

        FreeCAD documents and the Coin3D scenegraph are NOT thread-safe. Code run
        here executes off the GUI thread, so it must not touch them directly.
        Assigning ``obj.Shape``, calling ``doc.recompute()``, ``doc.addObject()``,
        ``doc.save()`` or any ``ViewObject`` from this thread races the GUI thread
        and can wedge FreeCAD's event loop, after which the RPC server stops
        answering entirely.

        Safe pattern: build shapes in the background, then hand the document write
        to the GUI thread via the injected ``commit`` helper::

            box = Part.makeBox(10, 10, 10)          # background: fine
            fused = base.fuse(box).removeSplitter()  # background: fine, this is the slow part

            def apply():                             # runs on the GUI thread
                obj.Shape = fused
                doc.recompute()

            commit(apply)                            # blocks until the GUI thread ran it

        ``commit(fn, timeout=...)`` returns ``fn``'s value, or raises RuntimeError
        if the GUI dispatch failed or timed out. The helper persists so saved
        functions can reuse it in later async calls. It may only be called from
        an async worker, not from a synchronous script or GUI callback.
        """
        self._require_method("execute_code_async")
        if not isinstance(code, str):
            return {"success": False, "code": "INVALID_CODE", "mutation_outcome": "not_started",
                    "error": "code must be a string"}
        code_preview = code if len(code) <= 200 else code[:200] + "…"
        job_id = f"job-{uuid.uuid4().hex}"
        rejection = _claim_script(job_id, self._generation)
        if rejection:
            return rejection
        generation = self._generation

        def worker() -> None:
            # Synchronous capture routes only the GUI thread, so this worker's
            # prints stay on the console rather than entering another RPC reply.
            # Execute against the live dictionary. Merging a snapshot on exit
            # would restore stale values and lose deletions/concurrent writes.
            _async_execution.active = True
            _async_execution.generation = generation
            outcome: dict[str, Any] = {"state": "done", "mutation_outcome": "completed"}
            try:
                if generation != dispatch_generation() or not get_dispatch_status()["accepting"]:
                    outcome = {"state": "failed", "mutation_outcome": "not_started",
                               "error": "RPC stopped before the worker started"}
                    return
                exec(code, _EXEC_NAMESPACE)
            except BaseException as e:
                # SystemExit/KeyboardInterrupt raised by a worker script must
                # also finish its job record rather than leave it running.
                import traceback as _tb
                outcome = {
                    "state": "failed",
                    "mutation_outcome": "partial_or_unknown",
                    "error": f"{type(e).__name__}: {e}",
                    "traceback": _tb.format_exc().rstrip(),
                }
            finally:
                del _async_execution.active
                del _async_execution.generation
                _scripts.release(job_id)
                # Publish the result before best-effort GUI/log cleanup. A busy
                # GUI must not prevent a client from observing script failure.
                _record_job(job_id, finished=time.time(), **outcome)
                try:
                    if outcome["state"] == "done":
                        FreeCAD.Console.PrintMessage("Async code execution completed.\n")
                    else:
                        log_error(
                            f"Async code error ({job_id}): {outcome['error']}\n{outcome['traceback']}\n"
                        )
                except Exception:
                    pass
                try:
                    _refresh_job_status()
                except Exception:
                    pass  # never let status cleanup mask or outlive the real work

        try:
            _record_job(job_id, state="running", started=time.time(), code=code_preview)
            _refresh_job_status()
            threading.Thread(target=worker, daemon=True).start()
        except Exception as e:
            import traceback as _tb
            error = f"{type(e).__name__}: {e}"
            _scripts.release(job_id)
            _record_job(
                job_id, state="failed", finished=time.time(), error=error, mutation_outcome="not_started",
                traceback=_tb.format_exc().rstrip(),
            )
            _refresh_job_status()
            return {"success": False, "job_id": job_id, "error": error, "mutation_outcome": "not_started"}
        return {
            "success": True,
            "job_id": job_id,
            "message": (
                "Code execution started in background. Document writes "
                "(obj.Shape = ..., recompute, addObject, save, ViewObject) must "
                "go through commit(fn) — direct writes from this thread can wedge "
                "FreeCAD."
            ),
        }

    def execute_code(self, code: str, timeout: Any = None, rollback: Any = False) -> dict[str, Any]:
        """Execute Python code on the GUI thread and wait for the result.

        Runs on the GUI thread so that FreeCAD document operations
        (addObject, recompute, save) are safe and correctly ordered.
        Use execute_code_async for heavy OCCT boolean ops (fuse/cut)
        that would block the GUI thread too long.

        ``timeout`` overrides EXECUTE_CODE_TIMEOUT for this call only, capped at
        MAX_EXECUTE_CODE_TIMEOUT. Raise it for genuinely slow GUI-thread work
        that cannot move off the GUI thread, such as importing or exporting a
        large STEP assembly. Without it such a call reports a timeout while the
        task keeps running. Poll get_task_status with the returned task_id for
        the eventual result before retrying.

        ``rollback=True`` runs the script inside one transaction in every open
        document. On failure it attempts to restore undo-recorded changes.
        Scripts that commit/abort transactions, alter undo history or disable
        undo return ``cleanup_incomplete`` even when some changes were restored.
        Python variables, files, view settings and closed documents are not
        restored. An existing pending document transaction rejects execution.
        """
        if not isinstance(code, str):
            return {"success": False, "mutation_outcome": "not_started", "error": "code must be a string"}
        self._require_method("execute_code")
        if not isinstance(rollback, bool):
            return {"success": False, "mutation_outcome": "not_started", "error": f"invalid rollback: {rollback!r}"}
        timeout_s = self.EXECUTE_CODE_TIMEOUT
        if timeout is not None:
            try:
                timeout_s = float(timeout)
            except (TypeError, ValueError, OverflowError):
                return {"success": False, "mutation_outcome": "not_started", "error": f"invalid timeout: {timeout!r}"}
            if isinstance(timeout, bool) or not math.isfinite(timeout_s) or timeout_s <= 0:
                return {"success": False, "mutation_outcome": "not_started", "error": f"invalid timeout: {timeout!r}"}
            timeout_s = min(timeout_s, self.MAX_EXECUTE_CODE_TIMEOUT)

        owner = f"sync-{uuid.uuid4().hex}"
        rejection = _claim_script(owner, self._generation)
        if rejection:
            return rejection
        output_buffer = io.StringIO()

        def task() -> dict[str, Any]:
            txn = None
            try:
                if rollback:
                    txn = ScriptTransaction(FreeCAD, code.strip().splitlines()[0] if code.strip() else "")
                if txn:
                    txn.open()
                with capture_stdout(output_buffer):
                    exec(code, _EXEC_NAMESPACE)
                result = {"success": True, "mutation_outcome": "completed",
                          "message": "Python code executed successfully.\nOutput: " + output_buffer.getvalue()}
                if txn:
                    restore_errors = txn.commit()
                    if restore_errors:
                        return {"success": False, "mutation_outcome": "partial_or_unknown",
                                "error": "Script ran, but transaction finalization failed",
                                "cleanup_errors": restore_errors, "output": output_buffer.getvalue()}
                return result
            except BaseException as exc:
                failure = {"success": False, "mutation_outcome": "partial_or_unknown",
                           "error": f"{type(exc).__name__}: {exc}", "output": output_buffer.getvalue()}
                if txn:
                    try:
                        failure.update(txn.rollback())
                    except BaseException as cleanup_error:
                        failure.update(mutation_outcome="cleanup_incomplete",
                                       cleanup_errors=[f"Rollback failed: {cleanup_error}"])
                return failure
            finally:
                try:
                    if txn:
                        txn.close()
                finally:
                    _scripts.release(owner)

        res = self._dispatch_gui(
            task,
            timeout=timeout_s,
            operation_name="execute_code",
            on_cancel=lambda: _scripts.release(owner),
        )
        if isinstance(res, dict) and res.get("success"):
            FreeCAD.Console.PrintMessage("Python code executed successfully.\n")
            return res
        # Log the offending code (truncated) to make errors traceable
        code_preview = code if len(code) <= 800 else code[:800] + "\n...(truncated)"
        log_error(
            f"Error executing Python code: {res}\n"
            f"--- code ---\n{code_preview}\n--- end ---\n"
        )
        failure = _err(res)
        failure["output"] = output_buffer.getvalue()
        return failure

    def get_objects(self, doc_name: str) -> list[dict[str, Any]]:
        return _query_on_gui(lambda: self._get_objects_gui(doc_name), "get_objects", self._generation)

    def _get_objects_gui(self, doc_name: str) -> list[dict[str, Any]]:
        # FreeCAD.getDocument raises (not returns None) for an unknown name.
        try:
            doc = FreeCAD.getDocument(doc_name)
        except Exception as exc:
            raise ValueError(f"Document '{doc_name}' not found.") from exc
        self._policy.require_document(doc)
        return [serialize_object(obj) for obj in doc.Objects]

    def get_object(self, doc_name: str, obj_name: str) -> dict[str, Any]:
        return _query_on_gui(
            lambda: self._get_object_gui(doc_name, obj_name), "get_object", self._generation
        )

    def _get_object_gui(self, doc_name: str, obj_name: str) -> dict[str, Any]:
        # FreeCAD.getDocument raises (not returns None) for an unknown name.
        try:
            doc = FreeCAD.getDocument(doc_name)
        except Exception as exc:
            raise ValueError(f"Document '{doc_name}' not found.") from exc
        self._policy.require_document(doc)
        obj = doc.getObject(obj_name)
        if obj is None:
            raise ValueError(f"Object '{obj_name}' not found in document '{doc_name}'.")
        return serialize_object(obj)

    def insert_part_from_library(self, relative_path):
        self._require_method("insert_part_from_library")
        res = self._dispatch_gui(
            lambda: self._insert_part_from_library(relative_path),
            operation_name="insert_part_from_library",
        )
        if _ok(res):
            return {"success": True, "message": "Part inserted from library."}
        return _err(res)

    def list_documents(self) -> list[str]:
        return _query_on_gui(
            lambda: [name for name, doc in FreeCAD.listDocuments().items() if self._policy.can_access(doc)],
            "list_documents", self._generation
        )

    def get_parts_list(self):
        self._require_method("get_parts_list")
        return get_parts_list()

    def get_active_screenshot(
        self,
        view_name: str = "Isometric",
        width: int | None = None,
        height: int | None = None,
        focus_object: str | None = None,
        doc_name: str | None = None,
        background: str | None = None,
        display_mode: str | None = None,
    ) -> str | None:
        """Capture the displayed view, optionally restricted to its document.

        ``background``/``display_mode`` are forwarded to the capture (None
        keeps the current viewport background and display state). None means
        no matching displayed 3D view. Other failures are RPC faults.
        The GUI task owns the file, including cleanup after a caller timeout.
        """
        def task() -> dict[str, Any]:
            if self._policy.restricted:
                self._policy.require_document(FreeCAD.ActiveDocument)
            if doc_name is not None:
                active = FreeCAD.ActiveDocument
                if active is None or active.Name != doc_name:
                    return {"image": None}
            if get_displayed_3d_view() is None:
                return {"image": None}
            fd, tmp_path = tempfile.mkstemp(suffix=".png")
            os.close(fd)
            try:
                result = save_active_screenshot(
                    tmp_path, view_name, width, height, focus_object,
                    background, display_mode,
                )
                if result is not True:
                    raise RuntimeError(f"Screenshot failed: {result}")
                with open(tmp_path, "rb") as stream:
                    data = stream.read()
                if not data:
                    raise RuntimeError("Screenshot renderer produced an empty image")
                return {"image": base64.b64encode(data).decode("utf-8")}
            finally:
                os.unlink(tmp_path)

        result = self._dispatch_gui(task, operation_name="get_active_screenshot")
        if isinstance(result, dict) and "image" in result:
            return result["image"]
        raise Fault(1, json.dumps(_err(result), default=str))

    def _create_document_gui(self, name):
        self._policy.validate_name(name)
        doc = FreeCAD.newDocument(name)
        if self._policy.restricted:
            self._policy.created.append(doc)
        doc.recompute()
        FreeCAD.Console.PrintMessage(f"Document '{doc.Name}' created via RPC.\n")
        return {"success": True, "document_name": doc.Name}

    def _create_object_gui(self, doc_name, obj: Object):
        if self._policy.restricted:
            if obj.analysis is not None:
                return denied("Analysis membership is unavailable in restricted mode")
            self._policy.require_mutable(FreeCAD.getDocument(doc_name))
            self._policy.validate_name(obj.name)
            self._policy.validate_properties(obj.type, obj.properties)
        return create_object_gui(doc_name, obj)

    def _edit_object_gui(self, doc_name: str, obj: Object):
        if self._policy.restricted:
            doc = FreeCAD.getDocument(doc_name)
            self._policy.require_mutable(doc)
            target = doc.getObject(obj.name)
            if target is None:
                return denied("Object not found")
            self._policy.validate_properties(target.TypeId, obj.properties)
        return edit_object_gui(doc_name, obj)

    def _run_fem_analysis_gui(self, doc_name: str, analysis_name: str):
        return _run_fem_analysis(doc_name, analysis_name)

    def _fem_mesh_gui(self, doc_name: str, mesh_name: str, target_name: str,
                      element_size: float | None, order: str,
                      analysis_name: str | None):
        return _fem_mesh(doc_name, mesh_name, target_name, element_size, order, analysis_name)

    def _fem_results_gui(self, doc_name: str, analysis_name: str,
                         yield_strength: float | None, csv_path: str | None):
        try:
            doc = FreeCAD.getDocument(doc_name)
        except Exception as exc:
            raise ValueError(f"Document '{doc_name}' not found.") from exc
        self._policy.require_document(doc)
        return _fem_results(doc_name, analysis_name, yield_strength, csv_path)

    def _export_dxf_gui(self, doc_name: str, obj_names: list[str], path: str | None):
        try:
            doc = FreeCAD.getDocument(doc_name)
        except Exception as exc:
            raise ValueError(f"Document '{doc_name}' not found.") from exc
        self._policy.require_document(doc)
        return _export_dxf(doc, obj_names, path)

    def _check_interference_gui(self, doc_name: str, obj_names: list[str]):
        try:
            doc = FreeCAD.getDocument(doc_name)
        except Exception as exc:
            raise ValueError(f"Document '{doc_name}' not found.") from exc
        self._policy.require_document(doc)
        return _check_interference(doc, obj_names)

    def _export_bom_gui(self, doc_name: str, path: str | None):
        try:
            doc = FreeCAD.getDocument(doc_name)
        except Exception as exc:
            raise ValueError(f"Document '{doc_name}' not found.") from exc
        self._policy.require_document(doc)
        return _export_bom(doc, path)

    def _inspect_model_gui(self, doc_name: str):
        try:
            doc = FreeCAD.getDocument(doc_name)
        except Exception as exc:
            raise ValueError(f"Document '{doc_name}' not found.") from exc
        self._policy.require_document(doc)
        return _inspect_model(doc)

    def _get_undo_state_gui(self, doc_name: str):
        try:
            doc = FreeCAD.getDocument(doc_name)
        except Exception as exc:
            raise ValueError(f"Document '{doc_name}' not found.") from exc
        self._policy.require_document(doc)
        return _get_undo_state(doc)

    def _undo_gui(self, doc_name: str, steps: int, direction: str):
        try:
            doc = FreeCAD.getDocument(doc_name)
        except Exception as exc:
            raise ValueError(f"Document '{doc_name}' not found.") from exc
        # Undo reverts committed changes, which is a mutation like edit_object;
        # require_mutable also keeps a restricted listener inside its own
        # documents and primitive-only invariant.
        self._policy.require_mutable(doc)
        return _undo_document(doc, steps) if direction == "undo" else _redo_document(doc, steps)

    def _create_design_table_gui(self, doc_name: str, name: str, parameters: dict):
        try:
            doc = FreeCAD.getDocument(doc_name)
        except Exception as exc:
            raise ValueError(f"Document '{doc_name}' not found.") from exc
        # A design table is a Spreadsheet::Sheet plus expression bindings --
        # advanced parametric tooling, mutable like the rest of that family.
        self._policy.require_mutable(doc)
        return _create_design_table(doc, name, parameters)

    def _bind_expressions_gui(self, doc_name: str, bindings: list):
        try:
            doc = FreeCAD.getDocument(doc_name)
        except Exception as exc:
            raise ValueError(f"Document '{doc_name}' not found.") from exc
        self._policy.require_mutable(doc)
        return _bind_expressions(doc, bindings)

    def _regenerate_gui(self, doc_name: str):
        try:
            doc = FreeCAD.getDocument(doc_name)
        except Exception as exc:
            raise ValueError(f"Document '{doc_name}' not found.") from exc
        # Recompute settles the document without writing properties, so the
        # lighter require_document guard applies.
        self._policy.require_document(doc)
        return _regenerate(doc)

    def _diff_design_gui(self, doc_name: str, changes: dict, table, objects):
        try:
            doc = FreeCAD.getDocument(doc_name)
        except Exception as exc:
            raise ValueError(f"Document '{doc_name}' not found.") from exc
        # The experiment writes spreadsheet cells (restored afterwards), which
        # is a mutation, so it carries the full mutable guard.
        self._policy.require_mutable(doc)
        return _diff_design(doc, changes, table, objects)

    def _parameter_study_gui(self, doc_name: str, mode: str, table, variants,
                             parameter, values, objects):
        try:
            doc = FreeCAD.getDocument(doc_name)
        except Exception as exc:
            raise ValueError(f"Document '{doc_name}' not found.") from exc
        # A study writes spreadsheet cells (restored afterwards), which is a
        # mutation, so it carries the full mutable guard -- like diff_design.
        self._policy.require_mutable(doc)
        return _parameter_study(doc, mode, table, variants, parameter,
                                values, objects)

    def _diff_models_gui(self, doc_name: str, other_doc, file_path, objects):
        try:
            doc = FreeCAD.getDocument(doc_name)
        except Exception as exc:
            raise ValueError(f"Document '{doc_name}' not found.") from exc
        # Comparing two open documents only reads them, so the lighter
        # document guard applies; loading a model file is filesystem access
        # and stays out of restricted mode like import_file.
        self._policy.require_document(doc)
        if other_doc is not None and file_path is not None:
            raise ValueError("Provide either other_doc or file_path, not both.")
        if other_doc is None and file_path is None:
            raise ValueError(
                "Provide other_doc (an open document) or file_path (an FCStd file)."
            )
        if other_doc is not None:
            try:
                other = FreeCAD.getDocument(other_doc)
            except Exception as exc:
                raise ValueError(f"Document '{other_doc}' not found.") from exc
            if other.Name == doc.Name:
                raise ValueError("The two documents must differ.")
            self._policy.require_document(other)
            return _diff_models(doc, other, objects)
        if self._policy.restricted:
            raise PermissionError(
                "Loading a model file for comparison is disabled in restricted mode"
            )
        if not isinstance(file_path, str) or not file_path.strip():
            raise ValueError("file_path must be a non-empty path")
        path = file_path.strip()
        already_open = set(FreeCAD.listDocuments())
        try:
            loaded = FreeCAD.openDocument(path)
        except Exception as exc:
            raise ValueError(f"Cannot open '{path}': {exc}") from exc
        try:
            if loaded.Name == doc.Name:
                raise ValueError(
                    f"The file's document name '{loaded.Name}' collides with "
                    "the compared document."
                )
            result = _diff_models(doc, loaded, objects)
            result["reference"] = {"kind": "file", "path": path,
                                   "name": loaded.Name}
            return result
        finally:
            if loaded.Name not in already_open:
                try:
                    FreeCAD.closeDocument(loaded.Name)
                except Exception:
                    pass

    def _validate_drawing_gui(self, doc_name: str, page):
        try:
            doc = FreeCAD.getDocument(doc_name)
        except Exception as exc:
            raise ValueError(f"Document '{doc_name}' not found.") from exc
        # The checks only read the pages (a recompute settles them), so the
        # lighter require_document guard applies.
        self._policy.require_document(doc)
        return _validate_drawing(doc, page)

    def _check_mesh_gui(self, doc_name: str, mesh):
        try:
            doc = FreeCAD.getDocument(doc_name)
        except Exception as exc:
            raise ValueError(f"Document '{doc_name}' not found.") from exc
        # The check only reads the meshes (a recompute settles the document),
        # so the lighter require_document guard applies.
        self._policy.require_document(doc)
        return _check_mesh(doc, mesh)

    def _repair_mesh_gui(self, doc_name: str, mesh, max_hole_edges):
        try:
            doc = FreeCAD.getDocument(doc_name)
        except Exception as exc:
            raise ValueError(f"Document '{doc_name}' not found.") from exc
        # Repairing a mesh edits a non-primitive object, so the full mutable
        # guard applies -- like edit_object and undo/redo.
        self._policy.require_mutable(doc)
        return _repair_mesh(doc, mesh, max_hole_edges)

    def _heal_shape_gui(self, doc_name: str, shape):
        try:
            doc = FreeCAD.getDocument(doc_name)
        except Exception as exc:
            raise ValueError(f"Document '{doc_name}' not found.") from exc
        # Healing replaces shapes, so the full mutable guard applies -- like
        # edit_object and repair_mesh.
        self._policy.require_mutable(doc)
        return _heal_shape(doc, shape)

    def _audit_model_gui(self, doc_name: str):
        try:
            doc = FreeCAD.getDocument(doc_name)
        except Exception as exc:
            raise ValueError(f"Document '{doc_name}' not found.") from exc
        # The audit only reads (every check recomputes but changes no
        # geometry), so the lighter require_document guard applies.
        self._policy.require_document(doc)
        return _audit_model(doc)

    def _check_printability_gui(self, doc_name: str,
                                object_names: list[str] | None,
                                overhang_angle: float,
                                min_wall_thickness: float,
                                max_thickness_samples: int):
        try:
            doc = FreeCAD.getDocument(doc_name)
        except Exception as exc:
            raise ValueError(f"Document '{doc_name}' not found.") from exc
        # The check only measures (a recompute settles the document), so the
        # lighter require_document guard applies.
        self._policy.require_document(doc)
        return _check_printability(doc, object_names, overhang_angle,
                                   min_wall_thickness, max_thickness_samples)

    def _slice_model_gui(self, doc_name: str, object_name: str, height: float,
                         fmt: str, path: str | None):
        try:
            doc = FreeCAD.getDocument(doc_name)
        except Exception as exc:
            raise ValueError(f"Document '{doc_name}' not found.") from exc
        # The slice writes an export file without touching the document,
        # scoped like export_dxf.
        self._policy.require_document(doc)
        return _slice_model(doc, object_name, height, fmt, path)

    def _create_joint_gui(self, doc_name: str, name: str, joint_type: str,
                          reference1: Any, reference2: Any,
                          assembly_name: str | None):
        return _create_joint(doc_name, name, joint_type, reference1, reference2, assembly_name)

    def _auto_mate_gui(self, doc_name: str, reference1: Any, reference2: Any,
                       joint_type: str | None, name: str | None,
                       assembly_name: str | None):
        # Auto-mate is blocked before the helper runs (it creates and solves
        # joints); the module does its own document lookup like create_joint.
        return _auto_mate(doc_name, reference1, reference2, joint_type, name,
                          assembly_name)

    def _ground_component_gui(self, doc_name: str, object_name: str,
                              assembly_name: str | None):
        return _ground_component(doc_name, object_name, assembly_name)

    def _solve_assembly_gui(self, doc_name: str, assembly_name: str | None):
        return _solve_assembly(doc_name, assembly_name)

    def _list_joints_gui(self, doc_name: str, assembly_name: str | None):
        try:
            doc = FreeCAD.getDocument(doc_name)
        except Exception as exc:
            raise ValueError(f"Document '{doc_name}' not found.") from exc
        self._policy.require_document(doc)
        return _list_joints(doc_name, assembly_name)

    def _dxf_to_solid_gui(self, doc_name: str, path: str, name: str, height: float):
        return _dxf_to_solid(doc_name, path, name, height)

    def _cam_profile_gui(self, doc_name: str, target_name: str, name: str,
                         tool_diameter: float, final_depth: float | None,
                         stepover: float | None, stepdown: float | None,
                         postprocessor: str, path: str | None):
        return _cam_profile(doc_name, target_name, name, tool_diameter,
                            final_depth, stepover, stepdown, postprocessor, path)

    def _create_standard_part_gui(self, doc_name: str, kind: str, name: str,
                                  size, params):
        try:
            doc = FreeCAD.getDocument(doc_name)
        except Exception as exc:
            raise ValueError(f"Document '{doc_name}' not found.") from exc
        # Generated parts are static non-primitive geometry, so restricted
        # mode keeps this out like the rest of the geometry-creating family
        # (the method is blocked before the helper runs).
        return _create_standard_part(doc, kind, name, size, params)

    def _delete_object_gui(self, doc_name: str, obj_name: str):
        if self._policy.restricted:
            self._policy.require_mutable(FreeCAD.getDocument(doc_name))
        try:
            doc = FreeCAD.getDocument(doc_name)
        except Exception:
            FreeCAD.Console.PrintError(f"Document '{doc_name}' not found.\n")
            return {"success": False, "mutation_outcome": "not_started", "error": f"Document '{doc_name}' not found."}

        try:
            doc.removeObject(obj_name)
            doc.recompute()
            FreeCAD.Console.PrintMessage(f"Object '{obj_name}' deleted via RPC.\n")
            return True
        except Exception as e:
            return str(e)


    def _reload_document_gui(self, doc_name: str) -> dict[str, Any] | str:
        if doc_name not in FreeCAD.listDocuments():
            return {"success": False, "mutation_outcome": "not_started", "error": f"Document '{doc_name}' is not loaded."}
        doc = FreeCAD.getDocument(doc_name)
        file_path = doc.FileName
        if not file_path:
            return {"success": False, "mutation_outcome": "not_started", "error": (
                f"Document '{doc_name}' has no file on disk "
                "(unsaved scratch document); nothing to reload from.")}
        if not os.path.exists(file_path):
            return {"success": False, "mutation_outcome": "not_started", "error": f"File for '{doc_name}' not found at {file_path!r}."}
        # Close, then reopen from the same file. FreeCAD names the reopened
        # document after the file stem, not after the name it had before
        # ("HandleConcept3D" saved as handle-concept-3d.FCStd comes back as
        # handle_concept_3d), so the handler reports the name FreeCAD
        # actually used. Reporting the requested name breaks every follow-up
        # call that still uses it.
        FreeCAD.closeDocument(doc_name)
        try:
            reopened = FreeCAD.openDocument(file_path)
        except Exception as exc:
            return {"success": False, "mutation_outcome": "partial_or_unknown",
                    "error": f"Document '{doc_name}' was closed but reopening failed: {exc}",
                    "closed_document": doc_name, "file_path": file_path}
        FreeCAD.Console.PrintMessage(
            f"Document '{doc_name}' reloaded from '{file_path}' via RPC "
            f"(now '{reopened.Name}').\n"
        )
        return {"success": True, "document_name": reopened.Name}

    def save_document(self, doc_name: str) -> dict[str, Any]:
        """Write a saved document back to its file."""
        res = self._dispatch_gui(
            lambda: self._save_document_gui(doc_name),
            operation_name="save_document",
        )
        if isinstance(res, dict) and res.get("success"):
            return res
        return _err(res)

    def save_document_as(self, doc_name: str, path: str) -> dict[str, Any]:
        """Save a document under a new file name."""
        self._require_method("save_document_as")
        res = self._dispatch_gui(
            lambda: self._save_document_as_gui(doc_name, path),
            operation_name="save_document_as",
        )
        if isinstance(res, dict) and res.get("success"):
            return res
        return _err(res)

    def close_document(self, doc_name: str) -> dict[str, Any]:
        """Close an open document; unsaved changes are lost."""
        res = self._dispatch_gui(
            lambda: self._close_document_gui(doc_name),
            operation_name="close_document",
        )
        if isinstance(res, dict) and res.get("success"):
            return res
        return _err(res)

    def get_mass_properties(
        self, doc_name: str, obj_names: list[str] | None = None,
        check_interference: bool = False,
    ) -> dict[str, Any]:
        """Measure shapes: volume, area, centre of mass, inertia, bounding box."""
        return _query_on_gui(
            lambda: self._get_mass_properties_gui(doc_name, obj_names, check_interference),
            "get_mass_properties", self._generation,
        )

    def create_drawing_page(
        self, doc_name: str, page_name: str = "Page",
        template: str | None = None, views: list[Any] | None = None,
    ) -> dict[str, Any]:
        """Create a TechDraw page with projected views of existing objects."""
        self._require_method("create_drawing_page")
        res = self._dispatch_gui(
            lambda: self._create_drawing_page_gui(doc_name, page_name, template, views),
            operation_name="create_drawing_page",
        )
        if isinstance(res, dict) and res.get("success"):
            return res
        return _err(res)

    def export_drawing(
        self, doc_name: str, page_name: str, fmt: str = "dxf",
        path: str | None = None,
    ) -> dict[str, Any]:
        """Export a TechDraw page to DXF, SVG or PDF on the FreeCAD machine."""
        self._require_method("export_drawing")
        res = self._dispatch_gui(
            lambda: self._export_drawing_gui(doc_name, page_name, fmt, path),
            timeout=120,
            operation_name="export_drawing",
        )
        if isinstance(res, dict) and res.get("success"):
            return res
        return _err(res)

    def create_drawing_package(
        self, doc_name: str, source_object: str, page_name: str = "Package",
        views: list[Any] | None = None, template: str | None = None,
        title_block: dict[str, Any] | None = None, bom: bool = True,
        export_formats: list[Any] | None = None, export_dir: str | None = None,
    ) -> dict[str, Any]:
        """Create a documented drawing package (views + title block + BOM + export)."""
        self._require_method("create_drawing_package")
        res = self._dispatch_gui(
            lambda: self._create_drawing_package_gui(
                doc_name, source_object, page_name, views, template,
                title_block, bom, export_formats, export_dir,
            ),
            timeout=120,
            operation_name="create_drawing_package",
        )
        if isinstance(res, dict) and res.get("success"):
            return res
        return _err(res)

    def import_file(self, doc_name: str, path: str) -> dict[str, Any]:
        """Import a STEP/IGES/BREP/STL/OBJ/3MF/PLY file into a document."""
        self._require_method("import_file")
        res = self._dispatch_gui(
            lambda: self._import_file_gui(doc_name, path),
            timeout=120,
            operation_name="import_file",
        )
        if isinstance(res, dict) and res.get("success"):
            return res
        return _err(res)

    def export_objects(
        self, doc_name: str, obj_names: list[str], path: str,
        fmt: str | None = None,
    ) -> dict[str, Any]:
        """Export document objects to a CAD or mesh file on the FreeCAD machine."""
        self._require_method("export_objects")
        res = self._dispatch_gui(
            lambda: self._export_objects_gui(doc_name, obj_names, path, fmt),
            timeout=120,
            operation_name="export_objects",
        )
        if isinstance(res, dict) and res.get("success"):
            return res
        return _err(res)

    def export_validate(
        self, doc_name: str, objects: list[str] | None = None,
        formats: list[str] | None = None,
        cad_tolerance_percent: float = 0.5,
        mesh_tolerance_percent: float = 5.0,
    ) -> dict[str, Any]:
        """Round-trip objects through export/import and verify fidelity."""
        self._require_method("export_validate")
        res = self._dispatch_gui(
            lambda: self._export_validate_gui(
                doc_name, objects, formats, cad_tolerance_percent,
                mesh_tolerance_percent),
            timeout=120,
            operation_name="export_validate",
        )
        if isinstance(res, dict) and res.get("success"):
            return res
        return _err(res)

    def get_spreadsheet(self, doc_name: str, sheet_name: str) -> dict[str, Any]:
        """Read used cells, evaluated values, formulas and aliases."""
        self._require_method("get_spreadsheet")
        return _query_on_gui(
            lambda: self._get_spreadsheet_gui(doc_name, sheet_name),
            "get_spreadsheet", self._generation,
        )

    def set_spreadsheet(self, doc_name: str, sheet_name: str, cells: dict[str, Any]) -> dict[str, Any]:
        """Write spreadsheet cells (plain values or "=..." formulas)."""
        self._require_method("set_spreadsheet")
        res = self._dispatch_gui(
            lambda: self._set_spreadsheet_gui(doc_name, sheet_name, cells),
            operation_name="set_spreadsheet",
        )
        if isinstance(res, dict) and res.get("success"):
            return res
        return _err(res)

    def set_expression(
        self, doc_name: str, obj_name: str, property_path: str, expression: str,
    ) -> dict[str, Any]:
        """Bind a property to a FreeCAD expression; an empty expression clears it."""
        self._require_method("set_expression")
        res = self._dispatch_gui(
            lambda: self._set_expression_gui(doc_name, obj_name, property_path, expression),
            operation_name="set_expression",
        )
        if isinstance(res, dict) and res.get("success"):
            return res
        return _err(res)

    def find_objects(
        self, doc_name: str, type_id: str | None = None,
        name_contains: str | None = None, has_shape: bool | None = None,
        volume_min: float | None = None, volume_max: float | None = None,
        limit: int = 100,
    ) -> dict[str, Any]:
        """Search objects by type, name, shape presence, or volume."""
        return _query_on_gui(
            lambda: self._find_objects_gui(
                doc_name, type_id, name_contains, has_shape,
                volume_min, volume_max, limit,
            ),
            "find_objects", self._generation,
        )

    def create_array(
        self, doc_name: str, base_name: str, array_type: str = "linear",
        count_x: int = 2, count_y: int = 1, count_z: int = 1,
        spacing_x: Any = None, spacing_y: Any = None, spacing_z: Any = None,
        count: Any = None, angle: float = 360.0, center: Any = None,
        fuse: bool = False,
    ) -> dict[str, Any]:
        """Create a linear or polar Draft array of an existing object."""
        self._require_method("create_array")
        res = self._dispatch_gui(
            lambda: self._create_array_gui(
                doc_name, base_name, array_type, count_x, count_y, count_z,
                spacing_x, spacing_y, spacing_z, count, angle, center, fuse,
            ),
            operation_name="create_array",
        )
        if isinstance(res, dict) and res.get("success"):
            return res
        return _err(res)

    def set_appearance(
        self, doc_name: str, obj_name: str, color: Any = None,
        transparency: Any = None, line_color: Any = None, line_width: Any = None,
    ) -> dict[str, Any]:
        """Set an object's colour, transparency, line colour and line width."""
        self._require_method("set_appearance")
        res = self._dispatch_gui(
            lambda: self._set_appearance_gui(
                doc_name, obj_name, color, transparency, line_color, line_width,
            ),
            operation_name="set_appearance",
        )
        if isinstance(res, dict) and res.get("success"):
            return res
        return _err(res)

    def add_drawing_dimension(
        self, doc_name: str, page_name: str, view_name: str, dim_type: str,
        references: list[Any], format_spec: str | None = None,
        arbitrary: bool | None = None, x: float | None = None, y: float | None = None,
    ) -> dict[str, Any]:
        """Add a dimension to a TechDraw view."""
        self._require_method("add_drawing_dimension")
        res = self._dispatch_gui(
            lambda: self._add_drawing_dimension_gui(
                doc_name, page_name, view_name, dim_type, references,
                format_spec, arbitrary, x, y,
            ),
            operation_name="add_drawing_dimension",
        )
        if isinstance(res, dict) and res.get("success"):
            return res
        return _err(res)

    def add_drawing_annotation(
        self, doc_name: str, page_name: str, text: Any,
        x: float | None = None, y: float | None = None, text_size: float | None = None,
    ) -> dict[str, Any]:
        """Add note/label annotations to a TechDraw page."""
        self._require_method("add_drawing_annotation")
        res = self._dispatch_gui(
            lambda: self._add_drawing_annotation_gui(
                doc_name, page_name, text, x, y, text_size,
            ),
            operation_name="add_drawing_annotation",
        )
        if isinstance(res, dict) and res.get("success"):
            return res
        return _err(res)

    def auto_dimension(
        self, doc_name: str, page_name: str, view_name: str,
        overall: bool = True, diameters: bool = True, centers: bool = True,
    ) -> dict[str, Any]:
        """Dimension a TechDraw view automatically from its projected geometry."""
        self._require_method("auto_dimension")
        res = self._dispatch_gui(
            lambda: self._auto_dimension_gui(
                doc_name, page_name, view_name, overall, diameters, centers,
            ),
            operation_name="auto_dimension",
        )
        if isinstance(res, dict) and res.get("success"):
            return res
        return _err(res)

    def create_sketch(
        self, doc_name: str, name: str, geometry: list[Any],
        constraints: list[Any] | None = None, attachment: Any = None,
        body_name: str | None = None,
    ) -> dict[str, Any]:
        """Create a Sketcher sketch with geometry and constraints."""
        self._require_method("create_sketch")
        res = self._dispatch_gui(
            lambda: self._create_sketch_gui(
                doc_name, name, geometry, constraints, attachment, body_name,
            ),
            operation_name="create_sketch",
        )
        if isinstance(res, dict) and res.get("success"):
            return res
        return _err(res)

    def create_body(self, doc_name: str, name: str) -> dict[str, Any]:
        """Create a Part Design Body."""
        self._require_method("create_body")
        res = self._dispatch_gui(
            lambda: self._create_body_gui(doc_name, name),
            operation_name="create_body",
        )
        if isinstance(res, dict) and res.get("success"):
            return res
        return _err(res)

    def create_pad(
        self, doc_name: str, body_name: str, profile: str, length: float,
        reversed: bool = False, midplane: bool = False,
        name: str | None = None,
    ) -> dict[str, Any]:
        """Extrude a Body profile sketch into a solid Pad."""
        self._require_method("create_pad")
        res = self._dispatch_gui(
            lambda: self._create_pad_gui(
                doc_name, body_name, profile, length, reversed, midplane, name),
            operation_name="create_pad",
        )
        if isinstance(res, dict) and res.get("success"):
            return res
        return _err(res)

    def create_pocket(
        self, doc_name: str, body_name: str, profile: str, length: float,
        reversed: bool = False, midplane: bool = False,
        name: str | None = None,
    ) -> dict[str, Any]:
        """Cut a Body profile sketch out of the existing solid (Pocket)."""
        self._require_method("create_pocket")
        res = self._dispatch_gui(
            lambda: self._create_pocket_gui(
                doc_name, body_name, profile, length, reversed, midplane, name),
            operation_name="create_pocket",
        )
        if isinstance(res, dict) and res.get("success"):
            return res
        return _err(res)

    def create_revolution(
        self, doc_name: str, body_name: str, profile: str, axis_name: str = "V_Axis",
        angle: float = 360.0, reversed: bool = False,
        midplane: bool = False, name: str | None = None,
    ) -> dict[str, Any]:
        """Revolve a Body profile sketch around a sketch axis into a solid."""
        self._require_method("create_revolution")
        res = self._dispatch_gui(
            lambda: self._create_revolution_gui(
                doc_name, body_name, profile, axis_name, angle, reversed,
                midplane, name),
            operation_name="create_revolution",
        )
        if isinstance(res, dict) and res.get("success"):
            return res
        return _err(res)

    def create_pattern(
        self, doc_name: str, body_name: str, pattern_type: str, originals: list[Any],
        direction: Any = None, axis: Any = None, length: float | None = None,
        angle: float | None = None, occurrences: int = 2, reversed: bool = False,
        name: str | None = None,
    ) -> dict[str, Any]:
        """Repeat Body features as a linear or polar pattern."""
        self._require_method("create_pattern")
        res = self._dispatch_gui(
            lambda: self._create_pattern_gui(
                doc_name, body_name, pattern_type, originals, direction, axis,
                length, angle, occurrences, reversed, name),
            operation_name="create_pattern",
        )
        if isinstance(res, dict) and res.get("success"):
            return res
        return _err(res)

    def measure_distance(
        self, doc_name: str, object1: str, object2: str,
    ) -> dict[str, Any]:
        """Minimum distance between two object shapes."""
        return _query_on_gui(
            lambda: self._measure_distance_gui(doc_name, object1, object2),
            "measure_distance", self._generation,
        )

    def measure_angle(
        self, doc_name: str, object1: str, object2: str,
        sub1: Any = None, sub2: Any = None,
    ) -> dict[str, Any]:
        """Angle between two objects via face normals or edge tangents."""
        return _query_on_gui(
            lambda: self._measure_angle_gui(doc_name, object1, object2, sub1, sub2),
            "measure_angle", self._generation,
        )

    def create_assembly(
        self, doc_name: str, name: str, members: list[Any] | None = None,
    ) -> dict[str, Any]:
        """Create an App::Part assembly container."""
        self._require_method("create_assembly")
        res = self._dispatch_gui(
            lambda: self._create_assembly_gui(doc_name, name, members),
            operation_name="create_assembly",
        )
        if isinstance(res, dict) and res.get("success"):
            return res
        return _err(res)

    def create_link(
        self, doc_name: str, name: str, linked_object: str,
        position: Any = None, rotation: Any = None, scale: float | None = None,
    ) -> dict[str, Any]:
        """Create an App::Link placed copy of an object."""
        self._require_method("create_link")
        res = self._dispatch_gui(
            lambda: self._create_link_gui(
                doc_name, name, linked_object, position, rotation, scale,
            ),
            operation_name="create_link",
        )
        if isinstance(res, dict) and res.get("success"):
            return res
        return _err(res)

    def set_placement(
        self, doc_name: str, obj_name: str,
        position: Any = None, rotation: Any = None,
    ) -> dict[str, Any]:
        """Set an object's Placement (position and/or rotation)."""
        self._require_method("set_placement")
        res = self._dispatch_gui(
            lambda: self._set_placement_gui(doc_name, obj_name, position, rotation),
            operation_name="set_placement",
        )
        if isinstance(res, dict) and res.get("success"):
            return res
        return _err(res)

    def boolean_operation(
        self, doc_name: str, operation: str, objects: list[Any],
        name: str | None = None,
    ) -> dict[str, Any]:
        """Combine, subtract or intersect solids into a new Part object."""
        self._require_method("boolean_operation")
        res = self._dispatch_gui(
            lambda: self._boolean_operation_gui(doc_name, operation, objects, name),
            operation_name="boolean_operation",
        )
        if isinstance(res, dict) and res.get("success"):
            return res
        return _err(res)

    def fillet(
        self, doc_name: str, object_name: str, edges: list[Any], radius: float,
        radius2: float | None = None, name: str | None = None,
    ) -> dict[str, Any]:
        """Round the given edges of a solid."""
        self._require_method("fillet")
        res = self._dispatch_gui(
            lambda: self._fillet_gui(
                doc_name, object_name, edges, radius, radius2, name),
            operation_name="fillet",
        )
        if isinstance(res, dict) and res.get("success"):
            return res
        return _err(res)

    def chamfer(
        self, doc_name: str, object_name: str, edges: list[Any], distance: float,
        distance2: float | None = None, name: str | None = None,
    ) -> dict[str, Any]:
        """Bevel the given edges of a solid."""
        self._require_method("chamfer")
        res = self._dispatch_gui(
            lambda: self._chamfer_gui(
                doc_name, object_name, edges, distance, distance2, name),
            operation_name="chamfer",
        )
        if isinstance(res, dict) and res.get("success"):
            return res
        return _err(res)

    def add_drawing_section(
        self, doc_name: str, page_name: str, base_view_name: str,
        direction: Any, origin: Any, symbol: str | None = None,
        section_direction: str | None = None, x: float | None = None,
        y: float | None = None, scale: float | None = None,
    ) -> dict[str, Any]:
        """Add a TechDraw section view cut from an existing view."""
        self._require_method("add_drawing_section")
        res = self._dispatch_gui(
            lambda: self._add_drawing_section_gui(
                doc_name, page_name, base_view_name, direction, origin,
                symbol, section_direction, x, y, scale,
            ),
            operation_name="add_drawing_section",
        )
        if isinstance(res, dict) and res.get("success"):
            return res
        return _err(res)

    def add_drawing_bom(
        self, doc_name: str, page_name: str, items: list[Any] | None = None,
        x: float | None = None, y: float | None = None,
        sheet_name: str | None = None,
    ) -> dict[str, Any]:
        """Add a bill-of-materials table to a drawing page."""
        self._require_method("add_drawing_bom")
        res = self._dispatch_gui(
            lambda: self._add_drawing_bom_gui(doc_name, page_name, items, x, y, sheet_name),
            operation_name="add_drawing_bom",
        )
        if isinstance(res, dict) and res.get("success"):
            return res
        return _err(res)

    def _save_document_gui(self, doc_name: str) -> dict[str, Any]:
        try:
            doc = FreeCAD.getDocument(doc_name)
        except Exception as exc:
            raise ValueError(f"Document '{doc_name}' not found.") from exc
        self._policy.require_document(doc)
        if not doc.FileName:
            return {"success": False, "mutation_outcome": "not_started",
                    "error": (f"Document '{doc_name}' has no file yet; "
                              "use save_document_as to choose a path.")}
        doc.save()
        FreeCAD.Console.PrintMessage(f"Document '{doc.Name}' saved via RPC.\n")
        return {"success": True, "document_name": doc.Name, "file_name": doc.FileName,
                "mutation_outcome": "completed"}

    def _save_document_as_gui(self, doc_name: str, path: str) -> dict[str, Any]:
        try:
            doc = FreeCAD.getDocument(doc_name)
        except Exception as exc:
            raise ValueError(f"Document '{doc_name}' not found.") from exc
        if not isinstance(path, str) or not path:
            raise ValueError("path must be a non-empty file path")
        doc.saveAs(path)
        FreeCAD.Console.PrintMessage(f"Document '{doc.Name}' saved as '{path}' via RPC.\n")
        return {"success": True, "document_name": doc.Name, "file_name": doc.FileName,
                "mutation_outcome": "completed"}

    def _close_document_gui(self, doc_name: str) -> dict[str, Any]:
        try:
            doc = FreeCAD.getDocument(doc_name)
        except Exception as exc:
            raise ValueError(f"Document '{doc_name}' not found.") from exc
        self._policy.require_document(doc)
        FreeCAD.closeDocument(doc_name)
        FreeCAD.Console.PrintMessage(f"Document '{doc_name}' closed via RPC.\n")
        return {"success": True, "closed_document": doc_name, "mutation_outcome": "completed"}

    def _get_mass_properties_gui(
        self, doc_name: str, obj_names: list[str] | None, check_interference: bool,
    ) -> dict[str, Any]:
        try:
            doc = FreeCAD.getDocument(doc_name)
        except Exception as exc:
            raise ValueError(f"Document '{doc_name}' not found.") from exc
        self._policy.require_document(doc)
        entries: list[tuple[str, Any]] = []
        results: dict[str, Any] = {}
        if obj_names is None:
            candidates = list(doc.Objects)
        else:
            if not isinstance(obj_names, list):
                raise ValueError("obj_names must be a list of object names")
            candidates = []
            for name in obj_names:
                obj = doc.getObject(name)
                if obj is None:
                    raise ValueError(f"Object '{name}' not found in document '{doc_name}'.")
                candidates.append(obj)
        for obj in candidates:
            shape = getattr(obj, "Shape", None)
            if shape is None:
                continue
            results[obj.Name] = {"type_id": obj.TypeId, **_shape_report(shape)}
            entries.append((obj.Name, shape))
        reply: dict[str, Any] = {
            "success": True,
            "document": doc.Name,
            "measured": list(results),
            "objects": results,
        }
        if not entries:
            reply["message"] = "No objects with a Shape were found in the document."
        if check_interference:
            reply["interference"] = _interference_pairs(entries)
        return reply

    def _create_drawing_page_gui(
        self, doc_name: str, page_name: str, template: str | None, views: list[Any] | None,
    ) -> dict[str, Any]:
        try:
            doc = FreeCAD.getDocument(doc_name)
        except Exception as exc:
            raise ValueError(f"Document '{doc_name}' not found.") from exc
        return _create_drawing_page(doc, page_name, template, views)

    def _create_drawing_package_gui(
        self, doc_name: str, source_object: str, page_name: str,
        views: list[Any] | None, template: str | None,
        title_block: dict[str, Any] | None, bom: bool,
        export_formats: list[Any] | None, export_dir: str | None,
    ) -> dict[str, Any]:
        try:
            doc = FreeCAD.getDocument(doc_name)
        except Exception as exc:
            raise ValueError(f"Document '{doc_name}' not found.") from exc
        return _create_drawing_package(
            doc, source_object, page_name, views, template,
            title_block, bom, export_formats, export_dir,
        )

    def _export_drawing_gui(
        self, doc_name: str, page_name: str, fmt: str, path: str | None,
    ) -> dict[str, Any]:
        try:
            doc = FreeCAD.getDocument(doc_name)
        except Exception as exc:
            raise ValueError(f"Document '{doc_name}' not found.") from exc
        page = doc.getObject(page_name)
        if page is None:
            raise ValueError(f"Page '{page_name}' not found in document '{doc_name}'.")
        if getattr(page, "TypeId", "") != "TechDraw::DrawPage":
            raise ValueError(f"Object '{page_name}' is a {page.TypeId}, not a TechDraw::DrawPage")
        return _export_drawing_page(page, fmt, path, doc)

    def _import_file_gui(self, doc_name: str, path: str) -> dict[str, Any]:
        try:
            doc = FreeCAD.getDocument(doc_name)
        except Exception as exc:
            raise ValueError(f"Document '{doc_name}' not found.") from exc
        added = _import_file_into(doc, path)
        FreeCAD.Console.PrintMessage(
            f"Imported '{path}' into '{doc.Name}' via RPC "
            f"({len(added)} object(s)).\n"
        )
        return {"success": True, "document": doc.Name, "path": path,
                "objects": added, "object_count": len(added),
                "mutation_outcome": "completed"}

    def _export_objects_gui(
        self, doc_name: str, obj_names: list[str], path: str, fmt: str | None,
    ) -> dict[str, Any]:
        try:
            doc = FreeCAD.getDocument(doc_name)
        except Exception as exc:
            raise ValueError(f"Document '{doc_name}' not found.") from exc
        result = _export_objects_from(doc, obj_names, path, fmt)
        FreeCAD.Console.PrintMessage(
            f"Exported {len(obj_names)} object(s) of '{doc.Name}' to "
            f"'{result['path']}' via RPC.\n"
        )
        return result

    def _export_validate_gui(
        self, doc_name: str, objects, formats,
        cad_tolerance_percent: float, mesh_tolerance_percent: float,
    ) -> dict[str, Any]:
        try:
            doc = FreeCAD.getDocument(doc_name)
        except Exception as exc:
            raise ValueError(f"Document '{doc_name}' not found.") from exc
        # The round-trip writes temporary files on this machine, so
        # restricted mode keeps it out like export_objects and import_file
        # (the method is blocked before the helper runs); the original
        # document itself is only read.
        return _export_validate(doc, objects, formats, cad_tolerance_percent,
                                mesh_tolerance_percent)

    def _get_spreadsheet_gui(self, doc_name: str, sheet_name: str) -> dict[str, Any]:
        try:
            doc = FreeCAD.getDocument(doc_name)
        except Exception as exc:
            raise ValueError(f"Document '{doc_name}' not found.") from exc
        self._policy.require_document(doc)
        sheet = doc.getObject(sheet_name)
        if sheet is None:
            raise ValueError(f"Spreadsheet '{sheet_name}' not found in document '{doc_name}'.")
        if getattr(sheet, "TypeId", "") != "Spreadsheet::Sheet":
            raise ValueError(f"Object '{sheet_name}' is a {sheet.TypeId}, not a Spreadsheet::Sheet")
        return _read_sheet(sheet)

    def _set_spreadsheet_gui(
        self, doc_name: str, sheet_name: str, cells: dict[str, Any],
    ) -> dict[str, Any]:
        try:
            doc = FreeCAD.getDocument(doc_name)
        except Exception as exc:
            raise ValueError(f"Document '{doc_name}' not found.") from exc
        sheet = doc.getObject(sheet_name)
        if sheet is None:
            raise ValueError(f"Spreadsheet '{sheet_name}' not found in document '{doc_name}'.")
        if getattr(sheet, "TypeId", "") != "Spreadsheet::Sheet":
            raise ValueError(f"Object '{sheet_name}' is a {sheet.TypeId}, not a Spreadsheet::Sheet")
        return _write_cells(sheet, cells)

    def _set_expression_gui(
        self, doc_name: str, obj_name: str, property_path: str, expression: str,
    ) -> dict[str, Any]:
        try:
            doc = FreeCAD.getDocument(doc_name)
        except Exception as exc:
            raise ValueError(f"Document '{doc_name}' not found.") from exc
        obj = doc.getObject(obj_name)
        if obj is None:
            raise ValueError(f"Object '{obj_name}' not found in document '{doc_name}'.")
        if not isinstance(property_path, str) or not property_path:
            raise ValueError("property_path must be a non-empty property path")
        if not isinstance(expression, str):
            raise ValueError("expression must be a string; use an empty string to clear it")
        cleared = expression.strip() == ""
        if cleared:
            obj.clearExpression(property_path)
        else:
            obj.setExpression(property_path, expression)
        doc.recompute()
        reply: dict[str, Any] = {
            "success": True,
            "object": obj.Name,
            "property": property_path,
            "expression": "" if cleared else expression,
            "cleared": cleared,
            "mutation_outcome": "completed",
        }
        # Report the recomputed value when the path is readable, so callers
        # can confirm the binding took effect without a second get_object call.
        try:
            value = obj
            for part in property_path.split("."):
                value = getattr(value, part)
            reply["value"] = str(value)
        except Exception:
            pass
        FreeCAD.Console.PrintMessage(
            f"{'Cleared' if cleared else 'Set'} expression on '{obj.Name}.{property_path}' "
            f"via RPC.\n"
        )
        return reply

    def _find_objects_gui(
        self, doc_name: str, type_id: str | None, name_contains: str | None,
        has_shape: bool | None, volume_min: float | None, volume_max: float | None,
        limit: int,
    ) -> dict[str, Any]:
        try:
            doc = FreeCAD.getDocument(doc_name)
        except Exception as exc:
            raise ValueError(f"Document '{doc_name}' not found.") from exc
        self._policy.require_document(doc)
        return {"success": True, **_filter_objects(
            doc, type_id, name_contains, has_shape, volume_min, volume_max, limit,
        )}

    def _create_array_gui(
        self, doc_name: str, base_name: str, array_type: str,
        count_x: int, count_y: int, count_z: int,
        spacing_x: Any, spacing_y: Any, spacing_z: Any,
        count: Any, angle: float, center: Any, fuse: bool,
    ) -> dict[str, Any]:
        try:
            doc = FreeCAD.getDocument(doc_name)
        except Exception as exc:
            raise ValueError(f"Document '{doc_name}' not found.") from exc
        self._policy.require_document(doc)
        return _create_draft_array(
            doc, base_name, array_type, count_x, count_y, count_z,
            spacing_x, spacing_y, spacing_z, count, angle, center, fuse,
        )

    def _set_appearance_gui(
        self, doc_name: str, obj_name: str, color: Any,
        transparency: Any, line_color: Any, line_width: Any,
    ) -> dict[str, Any]:
        try:
            doc = FreeCAD.getDocument(doc_name)
        except Exception as exc:
            raise ValueError(f"Document '{doc_name}' not found.") from exc
        self._policy.require_document(doc)
        obj = doc.getObject(obj_name)
        if obj is None:
            raise ValueError(f"Object '{obj_name}' not found in document '{doc_name}'.")
        if color is None and transparency is None and line_color is None and line_width is None:
            raise ValueError(
                "At least one of color, transparency, line_color, line_width must be provided."
            )
        changed = _apply_appearance(
            getattr(obj, "ViewObject", None), color, transparency, line_color, line_width,
        )
        doc.recompute()
        FreeCAD.Console.PrintMessage(f"Updated appearance of '{obj.Name}' via RPC.\n")
        return {"success": True, "object": obj.Name, "changed": changed,
                "mutation_outcome": "completed"}

    def _add_drawing_dimension_gui(
        self, doc_name: str, page_name: str, view_name: str, dim_type: str,
        references: list[Any], format_spec: Any, arbitrary: Any, x: Any, y: Any,
    ) -> dict[str, Any]:
        try:
            doc = FreeCAD.getDocument(doc_name)
        except Exception as exc:
            raise ValueError(f"Document '{doc_name}' not found.") from exc
        self._policy.require_document(doc)
        return _add_drawing_dimension(
            doc, page_name, view_name, dim_type, references,
            format_spec, arbitrary, x, y,
        )

    def _add_drawing_annotation_gui(
        self, doc_name: str, page_name: str, text: Any,
        x: Any, y: Any, text_size: Any,
    ) -> dict[str, Any]:
        try:
            doc = FreeCAD.getDocument(doc_name)
        except Exception as exc:
            raise ValueError(f"Document '{doc_name}' not found.") from exc
        self._policy.require_document(doc)
        return _add_drawing_annotation(doc, page_name, text, x, y, text_size)

    def _auto_dimension_gui(
        self, doc_name: str, page_name: str, view_name: str,
        overall: Any, diameters: Any, centers: Any,
    ) -> dict[str, Any]:
        try:
            doc = FreeCAD.getDocument(doc_name)
        except Exception as exc:
            raise ValueError(f"Document '{doc_name}' not found.") from exc
        self._policy.require_document(doc)
        return _auto_dimension(doc, page_name, view_name, overall, diameters, centers)

    def _create_sketch_gui(
        self, doc_name: str, name: str, geometry: list[Any],
        constraints: Any, attachment: Any, body_name: str | None = None,
    ) -> dict[str, Any]:
        try:
            doc = FreeCAD.getDocument(doc_name)
        except Exception as exc:
            raise ValueError(f"Document '{doc_name}' not found.") from exc
        self._policy.require_document(doc)
        return _create_sketch(doc, name, geometry, constraints, attachment, body_name)

    def _create_body_gui(self, doc_name: str, name: str) -> dict[str, Any]:
        try:
            doc = FreeCAD.getDocument(doc_name)
        except Exception as exc:
            raise ValueError(f"Document '{doc_name}' not found.") from exc
        self._policy.require_document(doc)
        return _create_body(doc, name)

    def _create_pad_gui(
        self, doc_name: str, body_name: str, profile: str, length: float,
        reversed: bool, midplane: bool, name: str | None,
    ) -> dict[str, Any]:
        try:
            doc = FreeCAD.getDocument(doc_name)
        except Exception as exc:
            raise ValueError(f"Document '{doc_name}' not found.") from exc
        self._policy.require_document(doc)
        return _create_pad(doc, body_name, profile, length, reversed, midplane, name)

    def _create_pocket_gui(
        self, doc_name: str, body_name: str, profile: str, length: float,
        reversed: bool, midplane: bool, name: str | None,
    ) -> dict[str, Any]:
        try:
            doc = FreeCAD.getDocument(doc_name)
        except Exception as exc:
            raise ValueError(f"Document '{doc_name}' not found.") from exc
        self._policy.require_document(doc)
        return _create_pocket(doc, body_name, profile, length, reversed, midplane, name)

    def _create_revolution_gui(
        self, doc_name: str, body_name: str, profile: str, axis_name: str,
        angle: float, reversed: bool, midplane: bool, name: str | None,
    ) -> dict[str, Any]:
        try:
            doc = FreeCAD.getDocument(doc_name)
        except Exception as exc:
            raise ValueError(f"Document '{doc_name}' not found.") from exc
        self._policy.require_document(doc)
        return _create_revolution(
            doc, body_name, profile, axis_name, angle, reversed, midplane, name)

    def _create_pattern_gui(
        self, doc_name: str, body_name: str, pattern_type: str, originals: list[Any],
        direction: Any, axis: Any, length: float | None, angle: float | None,
        occurrences: int, reversed: bool, name: str | None,
    ) -> dict[str, Any]:
        try:
            doc = FreeCAD.getDocument(doc_name)
        except Exception as exc:
            raise ValueError(f"Document '{doc_name}' not found.") from exc
        self._policy.require_document(doc)
        return _create_pattern(
            doc, body_name, pattern_type, originals, direction, axis, length,
            angle, occurrences, reversed, name)

    def _measure_distance_gui(
        self, doc_name: str, object1: str, object2: str,
    ) -> dict[str, Any]:
        try:
            doc = FreeCAD.getDocument(doc_name)
        except Exception as exc:
            raise ValueError(f"Document '{doc_name}' not found.") from exc
        self._policy.require_document(doc)
        return _measure_distance(doc, object1, object2)

    def _measure_angle_gui(
        self, doc_name: str, object1: str, object2: str, sub1: Any, sub2: Any,
    ) -> dict[str, Any]:
        try:
            doc = FreeCAD.getDocument(doc_name)
        except Exception as exc:
            raise ValueError(f"Document '{doc_name}' not found.") from exc
        self._policy.require_document(doc)
        return _measure_angle(doc, object1, object2, sub1, sub2)

    def _create_assembly_gui(
        self, doc_name: str, name: str, members: Any,
    ) -> dict[str, Any]:
        try:
            doc = FreeCAD.getDocument(doc_name)
        except Exception as exc:
            raise ValueError(f"Document '{doc_name}' not found.") from exc
        self._policy.require_document(doc)
        return _create_assembly(doc, name, members)

    def _create_link_gui(
        self, doc_name: str, name: str, linked_object: str,
        position: Any, rotation: Any, scale: Any,
    ) -> dict[str, Any]:
        try:
            doc = FreeCAD.getDocument(doc_name)
        except Exception as exc:
            raise ValueError(f"Document '{doc_name}' not found.") from exc
        self._policy.require_document(doc)
        return _create_link(doc, name, linked_object, position, rotation, scale)

    def _set_placement_gui(
        self, doc_name: str, obj_name: str, position: Any, rotation: Any,
    ) -> dict[str, Any]:
        try:
            doc = FreeCAD.getDocument(doc_name)
        except Exception as exc:
            raise ValueError(f"Document '{doc_name}' not found.") from exc
        self._policy.require_document(doc)
        return _set_placement(doc, obj_name, position, rotation)

    def _boolean_operation_gui(
        self, doc_name: str, operation: str, objects: Any, name: str | None,
    ) -> dict[str, Any]:
        try:
            doc = FreeCAD.getDocument(doc_name)
        except Exception as exc:
            raise ValueError(f"Document '{doc_name}' not found.") from exc
        self._policy.require_mutable(doc)
        return _boolean_operation(doc, operation, objects, name)

    def _fillet_gui(
        self, doc_name: str, object_name: str, edges: Any, radius: float,
        radius2: float | None, name: str | None,
    ) -> dict[str, Any]:
        try:
            doc = FreeCAD.getDocument(doc_name)
        except Exception as exc:
            raise ValueError(f"Document '{doc_name}' not found.") from exc
        self._policy.require_mutable(doc)
        return _fillet(doc, object_name, edges, radius, radius2, name)

    def _chamfer_gui(
        self, doc_name: str, object_name: str, edges: Any, distance: float,
        distance2: float | None, name: str | None,
    ) -> dict[str, Any]:
        try:
            doc = FreeCAD.getDocument(doc_name)
        except Exception as exc:
            raise ValueError(f"Document '{doc_name}' not found.") from exc
        self._policy.require_mutable(doc)
        return _chamfer(doc, object_name, edges, distance, distance2, name)

    def _add_drawing_section_gui(
        self, doc_name: str, page_name: str, base_view_name: str,
        direction: Any, origin: Any, symbol: str | None,
        section_direction: str | None, x: float | None, y: float | None,
        scale: float | None,
    ) -> dict[str, Any]:
        try:
            doc = FreeCAD.getDocument(doc_name)
        except Exception as exc:
            raise ValueError(f"Document '{doc_name}' not found.") from exc
        self._policy.require_document(doc)
        return _add_drawing_section_view(
            doc, page_name, base_view_name, direction, origin,
            symbol, section_direction, x, y, scale,
        )

    def _add_drawing_bom_gui(
        self, doc_name: str, page_name: str, items: Any, x: float | None,
        y: float | None, sheet_name: str | None,
    ) -> dict[str, Any]:
        try:
            doc = FreeCAD.getDocument(doc_name)
        except Exception as exc:
            raise ValueError(f"Document '{doc_name}' not found.") from exc
        self._policy.require_document(doc)
        return _add_drawing_bom(doc, page_name, items, x, y, sheet_name)

    def _insert_part_from_library(self, relative_path):
        try:
            insert_part_from_library(relative_path)
            return True
        except Exception as e:
            return str(e)

    def _save_active_screenshot(
        self,
        save_path: str,
        view_name: str = "Isometric",
        width: int | None = None,
        height: int | None = None,
        focus_object: str | None = None,
    ):
        return save_active_screenshot(save_path, view_name, width, height, focus_object)


def start_rpc_server(port: int | None = None) -> str:
    global rpc_server_thread, rpc_server_instance, _listener_state, _server_id, _applied_settings

    # The port defaults to the FREECAD_MCP_RPC_PORT environment variable so that
    # several FreeCAD instances on one host can each bind a distinct RPC port
    # (the launcher forwards it per instance); without the variable it stays 9875.
    if port is None:
        try:
            port = int(os.environ.get("FREECAD_MCP_RPC_PORT", "9875"))
        except ValueError:
            port = 9875

    if rpc_server_instance:
        if _listener_state == "stop_failed":
            return "RPC Server stop failed; retry Stop before restarting."
        host, bound_port = rpc_server_instance.server_address
        return f"RPC Server already running at {host}:{bound_port} (PID {os.getpid()})."

    # A previous stop may still be draining an in-flight request off-thread;
    # binding before its server_close() would hit the old socket.
    if _stop_thread is not None and _stop_thread.is_alive():
        _stop_thread.join(timeout=5.0)
        if _stop_thread.is_alive():
            return ("RPC Server is still stopping (a request is draining); "
                    "try again in a few seconds.")

    if _scripts.snapshot()["state"] == "busy" or get_dispatch_status()["state"] in {"busy", "stuck"}:
        return "RPC Server cannot restart while an operation is still running; wait for completion."

    settings = load_settings()
    remote_enabled = settings.get("remote_enabled", False)
    allowed_ips = settings.get("allowed_ips", "127.0.0.1")
    auth_token = settings.get("auth_token", "")

    if remote_enabled:
        host = "0.0.0.0"
        if not auth_token:
            FreeCAD.Console.PrintWarning(
                "MCP RPC: remote connections are enabled WITHOUT an auth token. "
                "Anyone on an allowed IP can execute code in FreeCAD. "
                "Set a token via 'Set Auth Token' in the FreeCAD MCP menu.\n"
            )
    else:
        host = "127.0.0.1"

    _listener_state = "starting"
    try:
        server = FilteredXMLRPCServer(
            (host, port),
            allowed_ips_str=allowed_ips,
            auth_token=auth_token,
            allow_none=True,
            logRequests=False,
        )
    except Exception:
        _listener_state = "stopped"
        raise
    try:
        init_waker()
        start_heartbeat()
        server.register_instance(FreeCADRPC(settings=settings))
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
    except Exception:
        # A failed start must not retain a listening socket or appear running.
        # This allows the toolbar command to be retried without restarting FreeCAD.
        server.server_close()
        request_shutdown()
        cleanup_waker()
        _listener_state = "stopped"
        raise

    _server_id = uuid.uuid4().hex
    _applied_settings = dict(settings)
    _listener_state = "running"
    rpc_server_instance = server
    rpc_server_thread = thread
    bound_host, bound_port = server.server_address
    msg = f"RPC Server started at {bound_host}:{bound_port} (PID {os.getpid()})."
    if remote_enabled:
        msg += f" Allowed IPs: {allowed_ips}"
    if auth_token:
        msg += " Auth token required."
    return msg


def stop_rpc_server() -> str:
    global rpc_server_instance, rpc_server_thread, _stop_thread, _listener_state, _job_status_message

    if not rpc_server_instance:
        return "RPC Server was not running."

    server = rpc_server_instance
    thread = rpc_server_thread

    _listener_state = "stopping"
    request_shutdown()
    cleanup_waker()
    try:
        bar = FreeCADGui.getMainWindow().statusBar()
        if _job_status_message and bar.currentMessage() == _job_status_message:
            bar.clearMessage()
    except Exception:
        pass
    _job_status_message = ""

    def _shutdown_and_close() -> None:
        global _listener_state
        # shutdown() only stops the accept loop; in-flight requests run in
        # their own daemon threads and are not waited for. Kept off the GUI
        # thread so a menu command cannot block the UI. server_close() must
        # always follow, or the listening socket stays bound and Stop -> Start
        # fails with EADDRINUSE.
        try:
            server.shutdown()
            if thread is not None:
                thread.join(timeout=10.0)
                if thread.is_alive():
                    FreeCAD.Console.PrintWarning(
                        "MCP RPC: server thread still draining a request; "
                        "socket closes when it finishes.\n"
                    )
        finally:
            server.server_close()
            _listener_state = "stopped"
        FreeCAD.Console.PrintMessage("RPC Server stopped.\n")

    try:
        stopper = threading.Thread(target=_shutdown_and_close, daemon=True)
        stopper.start()
    except Exception as exc:
        # Keep the live listener reachable so Stop can be retried. Dispatch
        # stays closed to new work after the failed stop attempt.
        _stop_thread = None
        _listener_state = "stop_failed"
        return f"RPC Server stop failed: {exc}. Retry Stop; the listener is still open."
    _stop_thread = stopper
    rpc_server_instance = None
    rpc_server_thread = None
    return "RPC Server stopping… Queued work cancelled; running work may finish. Shared script variables are retained."


register_commands()
schedule_toggle_sync()
