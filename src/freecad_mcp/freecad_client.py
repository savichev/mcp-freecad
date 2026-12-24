import http.client
import logging
import base64
import math
import threading
import xmlrpc.client
from typing import Any

from .version import addon_version_warning, is_missing_method_fault


logger = logging.getLogger("FreeCADMCPserver")


class _TimeoutTransport(xmlrpc.client.Transport):
    """XML-RPC transport with a configurable socket timeout.

    The default Transport has no timeout, so a frozen FreeCAD GUI thread
    causes the MCP client to hang indefinitely (observed: 4+ minute waits).
    """
    def __init__(self, timeout: float = 30, **kwargs):
        super().__init__(**kwargs)
        self._timeout = timeout

    def request(self, host: Any, handler: str, request_body: bytes, verbose: bool = False) -> Any:
        # Transport.request retries disconnected requests. A modifying RPC can
        # already have committed before its response is lost, so never replay it.
        try:
            return self.single_request(host, handler, request_body, verbose)
        except (
            http.client.RemoteDisconnected, ConnectionResetError,
            ConnectionAbortedError, BrokenPipeError,
        ) as exc:
            raise ConnectionError(
                "RPC connection lost before a response; the operation may already have executed. "
                "Inspect document state before retrying a modifying call."
            ) from exc

    def make_connection(self, host):
        conn = super().make_connection(host)
        conn.timeout = self._timeout
        return conn


def _is_budget(value: Any, ceiling: float) -> bool:
    """True for a number of seconds in (0, ceiling]; NaN and infinities fail."""
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and 0 < value <= ceiling
    )


class FreeCADConnection:
    # Fallback run budgets for addons that do not report their own through
    # get_rpc_status; check_addon_version replaces them when they do.
    EXECUTE_CODE_TIMEOUT = 90
    MAX_EXECUTE_CODE_TIMEOUT = 1800
    RPC_TIMEOUT_MARGIN = 30
    # get_rpc_status never waits for the GUI thread, so a healthy addon answers
    # at once. The check runs while the MCP server starts, so a hung addon must
    # not hold up the session for the full connection timeout.
    VERSION_CHECK_TIMEOUT = 5

    def __init__(
        self,
        host: str = "localhost",
        port: int = 9875,
        timeout: float = 150,
        token: str | None = None,
        restricted_mode: bool = False,
    ):
        self.restricted_mode = restricted_mode
        self.server_id: str | None = None
        self.compatibility: dict[str, Any] = {"state": "unchecked"}
        self._budget_lock = threading.Lock()
        self._uri = f"http://{host}:{port}"
        # A header, not URL userinfo: xmlrpc.client repeats the URL's host part,
        # userinfo included, in its repr and error messages, and tools return
        # those messages to the model.
        self._headers = [("Authorization", f"Bearer {token}")] if token else []
        if token and not token.isascii():
            encoded = base64.b64encode(f":{token}".encode("utf-8")).decode("ascii")
            self._headers = [("Authorization", f"Basic {encoded}")]
        self._timeout = timeout

    def _make_proxy(self, timeout: float) -> xmlrpc.client.ServerProxy:
        return xmlrpc.client.ServerProxy(
            self._uri,
            allow_none=True,
            transport=_TimeoutTransport(timeout=timeout, headers=self._headers),
        )

    def disconnect(self) -> None:
        """No idle connection is retained; each call closes its own transport."""

    def _call(self, method: str, *args: Any) -> Any:
        # ServerProxy caches an HTTPConnection and is not thread-safe. MCP 2.x
        # runs sync tools in worker threads, so even ordinary reads and writes
        # need a separate transport per call. Do not lock around a GUI request:
        # status/ping must remain usable while that request waits on FreeCAD.
        with self._make_proxy(self._timeout) as proxy:
            if self.restricted_mode:
                return proxy.restricted_call(method, list(args))
            return getattr(proxy, method)(*args)

    def ping(self) -> bool:
        return self._call("ping")

    def get_rpc_status(self) -> dict[str, Any]:
        with self._make_proxy(self._timeout) as proxy:
            return proxy.get_rpc_status()

    def check_addon_version(self) -> str | None:
        """Compare the addon's version with this server and adopt its budgets.

        Returns a warning for an old, mismatched or unverified addon; None means compatible.
        """
        # Refresh for every tool admission. A cached client is configuration,
        # not proof that the listener is still the same process/generation.
        try:
            with self._make_proxy(self.VERSION_CHECK_TIMEOUT) as proxy:
                status = proxy.get_rpc_status()
        except Exception as e:
            self._adopt_budgets({})
            self.server_id = None
            if is_missing_method_fault(e):
                # Addons older than get_rpc_status reject the method outright.
                self.compatibility = {"state": "legacy"}
                self.server_id = None
                return addon_version_warning(None)
            logger.warning(f"Could not check the FreeCAD addon version: {e}")
            self.compatibility = {"state": "unknown", "error": str(e)}
            return f"FreeCAD addon compatibility is unknown: version check failed: {e}"
        if not isinstance(status, dict):
            self._adopt_budgets({})
            self.server_id = None
            self.compatibility = {"state": "unknown", "error": "Malformed status response"}
            return addon_version_warning({})
        self.server_id = status.get("server_id")
        self._adopt_budgets(status)
        notice = addon_version_warning(status)
        self.compatibility = {"state": "mismatch" if notice else "compatible",
                              "server_id": self.server_id,
                              "protocol_version": status.get("protocol_version")}
        return notice

    def _adopt_budgets(self, status: dict[str, Any]) -> None:
        budgets = {}
        for key, attr in (
            ("execute_code_timeout", "EXECUTE_CODE_TIMEOUT"),
            ("max_execute_code_timeout", "MAX_EXECUTE_CODE_TIMEOUT"),
        ):
            value = status.get(key)
            # Socket timeouts are derived from these budgets, so this client's
            # own ceiling bounds how long an addon's report can make it wait.
            if _is_budget(value, FreeCADConnection.MAX_EXECUTE_CODE_TIMEOUT):
                budgets[attr] = value
            else:
                budgets[attr] = getattr(type(self), attr)
        with self._budget_lock:
            for attr, value in budgets.items():
                setattr(self, attr, value)

    def create_document(self, name: str) -> dict[str, Any]:
        return self._call("create_document", name)

    def create_object(self, doc_name: str, obj_data: dict[str, Any]) -> dict[str, Any]:
        return self._call("create_object", doc_name, obj_data)

    def edit_object(self, doc_name: str, obj_name: str, obj_data: dict[str, Any]) -> dict[str, Any]:
        return self._call("edit_object", doc_name, obj_name, obj_data)

    def delete_object(self, doc_name: str, obj_name: str) -> dict[str, Any]:
        return self._call("delete_object", doc_name, obj_name)

    def reload_document(self, doc_name: str) -> dict[str, Any]:
        return self._call("reload_document", doc_name)

    def save_document(self, doc_name: str) -> dict[str, Any]:
        return self._call("save_document", doc_name)

    def save_document_as(self, doc_name: str, path: str) -> dict[str, Any]:
        return self._call("save_document_as", doc_name, path)

    def close_document(self, doc_name: str) -> dict[str, Any]:
        return self._call("close_document", doc_name)

    def get_mass_properties(
        self, doc_name: str, obj_names: list[str] | None = None,
        check_interference: bool = False,
    ) -> dict[str, Any]:
        return self._call("get_mass_properties", doc_name, obj_names, check_interference)

    def create_drawing_page(
        self, doc_name: str, page_name: str, template: str | None = None,
        views: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        return self._call("create_drawing_page", doc_name, page_name, template, views)

    def create_drawing_package(
        self, doc_name: str, source_object: str, page_name: str = "Package",
        views: list[str] | None = None, template: str | None = None,
        title_block: dict[str, str] | None = None, bom: bool = True,
        export_formats: list[str] | None = None, export_dir: str | None = None,
    ) -> dict[str, Any]:
        return self._call(
            "create_drawing_package", doc_name, source_object, page_name,
            views, template, title_block, bom, export_formats, export_dir,
        )

    def export_drawing(
        self, doc_name: str, page_name: str, fmt: str, path: str | None = None,
    ) -> dict[str, Any]:
        return self._call("export_drawing", doc_name, page_name, fmt, path)

    def import_file(self, doc_name: str, path: str) -> dict[str, Any]:
        return self._call("import_file", doc_name, path)

    def export_objects(
        self, doc_name: str, obj_names: list[str], path: str, fmt: str | None = None,
    ) -> dict[str, Any]:
        return self._call("export_objects", doc_name, obj_names, path, fmt)

    def export_validate(
        self, doc_name: str, objects: list[str] | None = None,
        formats: list[str] | None = None,
        cad_tolerance_percent: float = 0.5,
        mesh_tolerance_percent: float = 5.0,
    ) -> dict[str, Any]:
        return self._call("export_validate", doc_name, objects, formats,
                          cad_tolerance_percent, mesh_tolerance_percent)

    def create_standard_part(
        self, doc_name: str, kind: str, name: str = "StdPart",
        size: str | None = None, params: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        return self._call("create_standard_part", doc_name, kind, name,
                          size, params)

    def get_spreadsheet(self, doc_name: str, sheet_name: str) -> dict[str, Any]:
        return self._call("get_spreadsheet", doc_name, sheet_name)

    def set_spreadsheet(
        self, doc_name: str, sheet_name: str, cells: dict[str, Any],
    ) -> dict[str, Any]:
        return self._call("set_spreadsheet", doc_name, sheet_name, cells)

    def set_expression(
        self, doc_name: str, obj_name: str, property_path: str, expression: str,
    ) -> dict[str, Any]:
        return self._call("set_expression", doc_name, obj_name, property_path, expression)

    def find_objects(
        self, doc_name: str, type_id: str | None = None,
        name_contains: str | None = None, has_shape: bool | None = None,
        volume_min: float | None = None, volume_max: float | None = None,
        limit: int = 100,
    ) -> dict[str, Any]:
        return self._call("find_objects", doc_name, type_id, name_contains, has_shape,
                          volume_min, volume_max, limit)

    def create_array(
        self, doc_name: str, base_name: str, array_type: str = "linear",
        count_x: int = 2, count_y: int = 1, count_z: int = 1,
        spacing_x: list[float] | None = None, spacing_y: list[float] | None = None,
        spacing_z: list[float] | None = None, count: int | None = None,
        angle: float = 360.0, center: list[float] | None = None, fuse: bool = False,
    ) -> dict[str, Any]:
        return self._call("create_array", doc_name, base_name, array_type, count_x, count_y,
                          count_z, spacing_x, spacing_y, spacing_z, count, angle, center, fuse)

    def set_appearance(
        self, doc_name: str, obj_name: str, color: list[float] | None = None,
        transparency: float | None = None, line_color: list[float] | None = None,
        line_width: float | None = None,
    ) -> dict[str, Any]:
        return self._call("set_appearance", doc_name, obj_name, color, transparency,
                          line_color, line_width)

    def add_drawing_dimension(
        self, doc_name: str, page_name: str, view_name: str, dim_type: str,
        references: list[str], format_spec: str | None = None,
        arbitrary: bool | None = None, x: float | None = None, y: float | None = None,
    ) -> dict[str, Any]:
        return self._call("add_drawing_dimension", doc_name, page_name, view_name,
                          dim_type, references, format_spec, arbitrary, x, y)

    def add_drawing_annotation(
        self, doc_name: str, page_name: str, text: Any,
        x: float | None = None, y: float | None = None, text_size: float | None = None,
    ) -> dict[str, Any]:
        return self._call("add_drawing_annotation", doc_name, page_name, text,
                          x, y, text_size)

    def auto_dimension(self, doc_name: str, page_name: str, view_name: str,
                       overall: bool = True, diameters: bool = True,
                       centers: bool = True) -> dict[str, Any]:
        return self._call("auto_dimension", doc_name, page_name, view_name,
                          overall, diameters, centers)

    def create_sketch(
        self, doc_name: str, name: str, geometry: list[Any],
        constraints: list[Any] | None = None, attachment: Any = None,
        body_name: str | None = None,
    ) -> dict[str, Any]:
        return self._call("create_sketch", doc_name, name, geometry, constraints,
                          attachment, body_name)

    def create_assembly(
        self, doc_name: str, name: str, members: list[Any] | None = None,
    ) -> dict[str, Any]:
        return self._call("create_assembly", doc_name, name, members)

    def create_link(
        self, doc_name: str, name: str, linked_object: str,
        position: Any = None, rotation: Any = None, scale: float | None = None,
    ) -> dict[str, Any]:
        return self._call("create_link", doc_name, name, linked_object,
                          position, rotation, scale)

    def set_placement(
        self, doc_name: str, obj_name: str,
        position: Any = None, rotation: Any = None,
    ) -> dict[str, Any]:
        return self._call("set_placement", doc_name, obj_name, position, rotation)

    def boolean_operation(
        self, doc_name: str, operation: str, objects: list[str],
        name: str | None = None,
    ) -> dict[str, Any]:
        return self._call("boolean_operation", doc_name, operation, objects, name)

    def fillet(
        self, doc_name: str, object_name: str, edges: list[int], radius: float,
        radius2: float | None = None, name: str | None = None,
    ) -> dict[str, Any]:
        return self._call("fillet", doc_name, object_name, edges, radius, radius2, name)

    def chamfer(
        self, doc_name: str, object_name: str, edges: list[int], distance: float,
        distance2: float | None = None, name: str | None = None,
    ) -> dict[str, Any]:
        return self._call("chamfer", doc_name, object_name, edges, distance, distance2, name)

    def add_drawing_section(
        self, doc_name: str, page_name: str, base_view_name: str,
        direction: Any, origin: Any, symbol: str | None = None,
        section_direction: str | None = None, x: float | None = None,
        y: float | None = None, scale: float | None = None,
    ) -> dict[str, Any]:
        return self._call("add_drawing_section", doc_name, page_name, base_view_name,
                          direction, origin, symbol, section_direction, x, y, scale)

    def add_drawing_bom(
        self, doc_name: str, page_name: str, items: list[Any] | None = None,
        x: float | None = None, y: float | None = None, sheet_name: str | None = None,
    ) -> dict[str, Any]:
        return self._call("add_drawing_bom", doc_name, page_name, items, x, y, sheet_name)

    def create_body(self, doc_name: str, name: str) -> dict[str, Any]:
        return self._call("create_body", doc_name, name)

    def create_pad(
        self, doc_name: str, body_name: str, profile: str, length: float,
        reversed: bool = False, midplane: bool = False, name: str | None = None,
    ) -> dict[str, Any]:
        return self._call("create_pad", doc_name, body_name, profile, length,
                          reversed, midplane, name)

    def create_pocket(
        self, doc_name: str, body_name: str, profile: str, length: float,
        reversed: bool = False, midplane: bool = False, name: str | None = None,
    ) -> dict[str, Any]:
        return self._call("create_pocket", doc_name, body_name, profile, length,
                          reversed, midplane, name)

    def create_revolution(
        self, doc_name: str, body_name: str, profile: str, axis_name: str = "V_Axis",
        angle: float = 360.0, reversed: bool = False,
        midplane: bool = False, name: str | None = None,
    ) -> dict[str, Any]:
        return self._call("create_revolution", doc_name, body_name, profile,
                          axis_name, angle, reversed, midplane, name)

    def create_pattern(
        self, doc_name: str, body_name: str, pattern_type: str, originals: list[Any],
        direction: Any = None, axis: Any = None, length: float | None = None,
        angle: float | None = None, occurrences: int = 2, reversed: bool = False,
        name: str | None = None,
    ) -> dict[str, Any]:
        return self._call("create_pattern", doc_name, body_name, pattern_type,
                          originals, direction, axis, length, angle, occurrences,
                          reversed, name)

    def measure_distance(
        self, doc_name: str, object1: str, object2: str,
    ) -> dict[str, Any]:
        return self._call("measure_distance", doc_name, object1, object2)

    def measure_angle(
        self, doc_name: str, object1: str, object2: str,
        sub1: Any = None, sub2: Any = None,
    ) -> dict[str, Any]:
        return self._call("measure_angle", doc_name, object1, object2, sub1, sub2)

    def insert_part_from_library(self, relative_path: str) -> dict[str, Any]:
        return self._call("insert_part_from_library", relative_path)

    def execute_code(
        self, code: str, timeout: float | None = None, rollback: bool = False,
    ) -> dict[str, Any]:
        if self.restricted_mode:
            raise PermissionError("RESTRICTED_MODE: Python execution is disabled")
        # The addon permits a full queue budget followed by a full run budget.
        # Both default to EXECUTE_CODE_TIMEOUT, or to the caller's per-call
        # timeout, so the socket must outlast either budget.
        with self._budget_lock:
            run_budget = self.EXECUTE_CODE_TIMEOUT
            max_budget = self.MAX_EXECUTE_CODE_TIMEOUT
        if timeout is not None:
            try:
                run_budget = float(timeout)
            except (TypeError, ValueError, OverflowError) as exc:
                raise ValueError("timeout must be a positive finite number") from exc
            if isinstance(timeout, bool) or not math.isfinite(run_budget) or run_budget <= 0:
                raise ValueError("timeout must be a positive finite number")
            run_budget = min(run_budget, max_budget)
        socket_timeout = max(self._timeout, 2 * run_budget + self.RPC_TIMEOUT_MARGIN)
        with self._make_proxy(socket_timeout) as proxy:
            # Without an explicit timeout, call with a single argument so a
            # newer client keeps working against an addon that predates the
            # timeout parameter; rollback is sent only when requested, for
            # the same reason.
            if rollback:
                return proxy.execute_code(code, run_budget, True)
            if timeout is None:
                return proxy.execute_code(code)
            return proxy.execute_code(code, run_budget)

    def execute_code_async(self, code: str) -> dict[str, Any]:
        return self._call("execute_code_async", code)

    def get_async_status(self, job_id: str = "") -> dict[str, Any]:
        return self._call("get_async_status", job_id)

    def get_task_status(self, task_id: str | None = None) -> dict[str, Any]:
        return self._call("get_task_status", task_id)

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
        args: list[Any] = [view_name, width, height, focus_object]
        # Keep explicit active-view capture compatible with older addons:
        # the positional tail extends only as far as the last parameter
        # that is set, with None placeholders for the gaps.
        if doc_name is not None:
            args.append(doc_name)
        if background is not None:
            while len(args) < 5:
                args.append(None)
            args.append(background)
        if display_mode is not None:
            while len(args) < 6:
                args.append(None)
            args.append(display_mode)
        return self._call("get_active_screenshot", *args)

    def get_objects(self, doc_name: str) -> list[dict[str, Any]]:
        return self._call("get_objects", doc_name)

    def get_object(self, doc_name: str, obj_name: str) -> dict[str, Any]:
        return self._call("get_object", doc_name, obj_name)

    def get_parts_list(self) -> list[str]:
        return self._call("get_parts_list")

    def list_documents(self) -> list[str]:
        return self._call("list_documents")

    def run_fem_analysis(self, doc_name: str, analysis_name: str, timeout: int = 600) -> dict[str, Any]:
        if self.restricted_mode:
            raise PermissionError("RESTRICTED_MODE: FEM execution is disabled")
        if isinstance(timeout, bool) or not isinstance(timeout, int) or not 0 < timeout <= 2**31 - 1:
            raise ValueError("timeout must be an integer between 1 and 2147483647 seconds")
        # Both queueing and solving can consume `timeout` seconds each.
        socket_timeout = max(self._timeout, 2 * timeout + self.RPC_TIMEOUT_MARGIN)
        with self._make_proxy(socket_timeout) as proxy:
            return proxy.run_fem_analysis(doc_name, analysis_name, timeout)

    def fem_mesh(self, doc_name: str, mesh_name: str, target_name: str,
                 element_size: float | None = None, order: str = "1st",
                 analysis_name: str | None = None) -> dict[str, Any]:
        if self.restricted_mode:
            raise PermissionError("RESTRICTED_MODE: FEM meshing is disabled")
        with self._make_proxy(self._timeout) as proxy:
            return proxy.fem_mesh(
                doc_name, mesh_name, target_name, element_size, order, analysis_name,
            )

    def create_joint(self, doc_name: str, name: str, joint_type: str,
                     reference1: dict[str, Any], reference2: dict[str, Any],
                     assembly_name: str | None = None) -> dict[str, Any]:
        if self.restricted_mode:
            raise PermissionError("RESTRICTED_MODE: assembly joints are disabled")
        with self._make_proxy(self._timeout) as proxy:
            return proxy.create_joint(
                doc_name, name, joint_type, reference1, reference2, assembly_name,
            )

    def auto_mate(self, doc_name: str, reference1: dict[str, Any],
                  reference2: dict[str, Any], joint_type: str | None = None,
                  name: str | None = None,
                  assembly_name: str | None = None) -> dict[str, Any]:
        if self.restricted_mode:
            raise PermissionError("RESTRICTED_MODE: assembly joints are disabled")
        with self._make_proxy(self._timeout) as proxy:
            return proxy.auto_mate(
                doc_name, reference1, reference2, joint_type, name, assembly_name,
            )

    def ground_component(self, doc_name: str, object_name: str,
                         assembly_name: str | None = None) -> dict[str, Any]:
        if self.restricted_mode:
            raise PermissionError("RESTRICTED_MODE: assembly joints are disabled")
        with self._make_proxy(self._timeout) as proxy:
            return proxy.ground_component(doc_name, object_name, assembly_name)

    def solve_assembly(self, doc_name: str, assembly_name: str | None = None) -> dict[str, Any]:
        if self.restricted_mode:
            raise PermissionError("RESTRICTED_MODE: assembly joints are disabled")
        with self._make_proxy(self._timeout) as proxy:
            return proxy.solve_assembly(doc_name, assembly_name)

    def list_joints(self, doc_name: str, assembly_name: str | None = None) -> dict[str, Any]:
        with self._make_proxy(self._timeout) as proxy:
            return proxy.list_joints(doc_name, assembly_name)

    def dxf_to_solid(self, doc_name: str, path: str, name: str = "DxfSolid",
                     height: float = 10.0) -> dict[str, Any]:
        if self.restricted_mode:
            raise PermissionError("RESTRICTED_MODE: DXF solid creation is disabled")
        with self._make_proxy(self._timeout) as proxy:
            return proxy.dxf_to_solid(doc_name, path, name, height)

    def cam_profile(self, doc_name: str, target_name: str, name: str = "CamProfile",
                    tool_diameter: float = 6.0, final_depth: float | None = None,
                    stepover: float | None = None, stepdown: float | None = None,
                    postprocessor: str = "fanuc", path: str | None = None) -> dict[str, Any]:
        if self.restricted_mode:
            raise PermissionError("RESTRICTED_MODE: CAM operations are disabled")
        with self._make_proxy(self._timeout) as proxy:
            return proxy.cam_profile(
                doc_name, target_name, name, tool_diameter, final_depth,
                stepover, stepdown, postprocessor, path,
            )

    def fem_results(self, doc_name: str, analysis_name: str,
                    yield_strength: float | None = None,
                    csv_path: str | None = None) -> dict[str, Any]:
        with self._make_proxy(self._timeout) as proxy:
            return proxy.fem_results(doc_name, analysis_name, yield_strength, csv_path)

    def export_dxf(self, doc_name: str, obj_names: list[str],
                   path: str | None = None) -> dict[str, Any]:
        with self._make_proxy(self._timeout) as proxy:
            return proxy.export_dxf(doc_name, obj_names, path)

    def check_interference(self, doc_name: str,
                           obj_names: list[str]) -> dict[str, Any]:
        with self._make_proxy(self._timeout) as proxy:
            return proxy.check_interference(doc_name, obj_names)

    def export_bom(self, doc_name: str, path: str | None = None) -> dict[str, Any]:
        with self._make_proxy(self._timeout) as proxy:
            return proxy.export_bom(doc_name, path)

    def inspect_model(self, doc_name: str) -> dict[str, Any]:
        with self._make_proxy(self._timeout) as proxy:
            return proxy.inspect_model(doc_name)

    def get_undo_state(self, doc_name: str) -> dict[str, Any]:
        with self._make_proxy(self._timeout) as proxy:
            return proxy.get_undo_state(doc_name)

    def undo(self, doc_name: str, steps: int = 1) -> dict[str, Any]:
        with self._make_proxy(self._timeout) as proxy:
            return proxy.undo(doc_name, steps)

    def redo(self, doc_name: str, steps: int = 1) -> dict[str, Any]:
        with self._make_proxy(self._timeout) as proxy:
            return proxy.redo(doc_name, steps)

    def create_design_table(
        self, doc_name: str, name: str, parameters: dict[str, Any],
    ) -> dict[str, Any]:
        with self._make_proxy(self._timeout) as proxy:
            return proxy.create_design_table(doc_name, name, parameters)

    def bind_expressions(self, doc_name: str, bindings: list[Any]) -> dict[str, Any]:
        with self._make_proxy(self._timeout) as proxy:
            return proxy.bind_expressions(doc_name, bindings)

    def regenerate(self, doc_name: str) -> dict[str, Any]:
        with self._make_proxy(self._timeout) as proxy:
            return proxy.regenerate(doc_name)

    def diff_design(
        self, doc_name: str, changes: dict[str, Any],
        table: str | None = None, objects: list[str] | None = None,
    ) -> dict[str, Any]:
        with self._make_proxy(self._timeout) as proxy:
            return proxy.diff_design(doc_name, changes, table, objects)

    def parameter_study(
        self, doc_name: str, mode: str, table: str | None = None,
        variants: list[Any] | None = None, parameter: str | None = None,
        values: list[Any] | None = None, objects: list[str] | None = None,
    ) -> dict[str, Any]:
        with self._make_proxy(self._timeout) as proxy:
            return proxy.parameter_study(doc_name, mode, table, variants,
                                         parameter, values, objects)

    def diff_models(
        self, doc_name: str, other_doc: str | None = None,
        file_path: str | None = None, objects: list[str] | None = None,
    ) -> dict[str, Any]:
        with self._make_proxy(self._timeout) as proxy:
            return proxy.diff_models(doc_name, other_doc, file_path, objects)

    def validate_drawing(
        self, doc_name: str, page: str | None = None,
    ) -> dict[str, Any]:
        with self._make_proxy(self._timeout) as proxy:
            return proxy.validate_drawing(doc_name, page)

    def check_mesh(self, doc_name: str, mesh: str | None = None) -> dict[str, Any]:
        with self._make_proxy(self._timeout) as proxy:
            return proxy.check_mesh(doc_name, mesh)

    def repair_mesh(self, doc_name: str, mesh: str | None = None,
                    max_hole_edges: int = 1000) -> dict[str, Any]:
        with self._make_proxy(self._timeout) as proxy:
            return proxy.repair_mesh(doc_name, mesh, max_hole_edges)

    def heal_shape(self, doc_name: str, shape: str | None = None) -> dict[str, Any]:
        with self._make_proxy(self._timeout) as proxy:
            return proxy.heal_shape(doc_name, shape)

    def audit_model(self, doc_name: str) -> dict[str, Any]:
        with self._make_proxy(self._timeout) as proxy:
            return proxy.audit_model(doc_name)

    def check_printability(
        self, doc_name: str,
        object_names: list[str] | None = None,
        overhang_angle: float = 45.0,
        min_wall_thickness: float = 0.0,
        max_thickness_samples: int = 120,
    ) -> dict[str, Any]:
        with self._make_proxy(self._timeout) as proxy:
            return proxy.check_printability(
                doc_name, object_names, overhang_angle, min_wall_thickness,
                max_thickness_samples,
            )

    def slice_model(
        self, doc_name: str, object_name: str, height: float,
        fmt: str = "dxf", path: str | None = None,
    ) -> dict[str, Any]:
        with self._make_proxy(self._timeout) as proxy:
            return proxy.slice_model(doc_name, object_name, height, fmt, path)
