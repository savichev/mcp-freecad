import functools
import logging
import xmlrpc.client
from contextlib import asynccontextmanager
from contextvars import ContextVar
from typing import Annotated, Any, AsyncIterator, Callable, Dict, Literal

import anyio
from pydantic import Field

try:
    # mcp 1.x
    from mcp.server.fastmcp import Context, FastMCP
except ImportError:
    # mcp 2.x moved mcp.server.fastmcp to mcp.server.mcpserver and renamed
    # FastMCP to MCPServer; the API surface used here is unchanged.
    from mcp.server.mcpserver import Context
    from mcp.server.mcpserver import MCPServer as FastMCP
from mcp.types import CallToolResult, ImageContent, TextContent

from .freecad_client import FreeCADConnection
from .http_transport import (
    DEFAULT_LISTEN_HOST,
    DEFAULT_LISTEN_PORT,
    UnsafeListenConfigError,
    parse_listen_host,
    parse_listen_port,
    run_http,
    validate_listen_config,
)
from .operations import (
    add_drawing_annotation_operation,
    add_drawing_bom_operation,
    add_drawing_dimension_operation,
    add_drawing_section_operation,
    audit_model_operation,
    auto_mate_operation,
    boolean_operation_operation,
    cam_profile_operation,
    chamfer_operation,
    check_interference_operation,
    check_mesh_operation,
    check_printability_operation,
    close_document_operation,
    create_array_operation,
    create_assembly_operation,
    create_body_operation,
    create_drawing_package_operation,
    create_drawing_page_operation,
    create_document_operation,
    create_joint_operation,
    create_link_operation,
    create_object_operation,
    create_pad_operation,
    create_pattern_operation,
    create_pocket_operation,
    create_revolution_operation,
    create_sketch_operation,
    create_standard_part_operation,
    delete_object_operation,
    dxf_to_solid_operation,
    edit_object_operation,
    execute_code_async_operation,
    execute_code_headless_operation,
    execute_code_operation,
    export_bom_operation,
    export_drawing_operation,
    export_dxf_operation,
    export_objects_operation,
    export_validate_operation,
    fem_mesh_operation,
    fem_results_operation,
    fillet_operation,
    find_objects_operation,
    get_object_operation,
    get_objects_operation,
    get_parts_list_operation,
    get_async_status_operation,
    get_mass_properties_operation,
    get_spreadsheet_operation,
    get_task_status_operation,
    get_rpc_status_operation,
    get_undo_state_operation,
    get_view_operation,
    ground_component_operation,
    heal_shape_operation,
    import_file_operation,
    insert_part_from_library_operation,
    inspect_model_operation,
    list_documents_operation,
    list_joints_operation,
    measure_angle_operation,
    measure_distance_operation,
    reload_document_operation,
    redo_operation,
    run_fem_analysis_operation,
    undo_operation,
    bind_expressions_operation,
    create_design_table_operation,
    diff_design_operation,
    diff_models_operation,
    parameter_study_operation,
    regenerate_operation,
    repair_mesh_operation,
    save_document_as_operation,
    save_document_operation,
    set_appearance_operation,
    set_expression_operation,
    set_placement_operation,
    set_spreadsheet_operation,
    slice_model_operation,
    solve_assembly_operation,
    validate_drawing_operation,
)
from .prompt_text import ASSET_CREATION_STRATEGY
from .responses import (
    ErrorResponse,
    ToolResponse,
    error_response,
    json_response,
    text_response,
)
from .server_state import ServerState
from .pool import (
    DEFAULT_NODES_PATH,
    BenchmarkError,
    NodePool,
    NodeRecord,
    RegistryError,
    RoutingError,
    TaskQueueError,
    load_benchmark_profile,
)

# Per-call routing hints set by the @tool wrapper from the incoming kwargs, so
# get_freecad_connection() can route by document affinity / task class without
# every tool threading them through by hand (the MCP SDK passes all tool
# arguments as kwargs). None means "no hint" -> policy routing.
_routing_doc_name: ContextVar[str | None] = ContextVar("routing_doc_name", default=None)
_routing_task_class: ContextVar[str | None] = ContextVar("routing_task_class", default=None)

# Maps heavy tools onto benchmark task classes so capability routing can prefer
# a node that benchmarks fastest for that family of work. Tools absent here
# route by weight/load with a neutral cost.
_TOOL_TASK_CLASS = {
    "boolean_operation": "booleans",
    "fillet": "booleans",
    "chamfer": "booleans",
    "create_body": "part_design",
    "create_pad": "part_design",
    "create_pocket": "part_design",
    "create_revolution": "part_design",
    "get_mass_properties": "measurements",
    "measure_distance": "measurements",
    "measure_angle": "measurements",
    "create_drawing_page": "techdraw",
    "create_drawing_package": "techdraw",
    "export_drawing": "techdraw",
    "add_drawing_dimension": "techdraw",
    "add_drawing_annotation": "techdraw",
    "add_drawing_section": "techdraw",
    "add_drawing_bom": "techdraw",
}


logging.basicConfig(
    level=logging.WARNING, format="%(asctime)s - %(name)s - %(levelname)s - %(message)s"
)
logger = logging.getLogger("FreeCADMCPserver")
logger.setLevel(logging.INFO)

ViewName = Literal[
    "Isometric", "Front", "Top", "Right", "Back", "Left", "Bottom", "Dimetric", "Trimetric"
]
PositiveTimeout = Annotated[float, Field(strict=True, gt=0, allow_inf_nan=False)]
FemTimeout = Annotated[int, Field(strict=True, gt=0, le=2**31 - 1)]

state = ServerState()

RESTRICTED_TOOLS = frozenset({
    "execute_code", "execute_code_async", "execute_code_headless",
    "run_fem_analysis", "reload_document", "insert_part_from_library",
    "get_parts_list", "get_async_status",
    # Filesystem access, drawings and parametric tooling (protocol 7).
    "import_file", "export_objects", "save_document_as",
    "create_drawing_page", "export_drawing",
    "get_spreadsheet", "set_spreadsheet", "set_expression",
    # Draft arrays (protocol 8) create Part::FeaturePython objects, mirroring
    # the addon-side BLOCKED_METHODS entry so discovery hides them too.
    "create_array",
    # Protocol 9: drawing dimensions/annotations, Sketcher sketches and assembly
    # containers/links introduce non-primitive or advanced parametric objects.
    "add_drawing_dimension", "add_drawing_annotation",
    "create_sketch", "create_assembly", "create_link",
    # Protocol 10: section views and BOM spreadsheets are advanced TechDraw
    # tooling; boolean/fillet/chamfer stay scoped (native Part composites).
    "add_drawing_section", "add_drawing_bom",
    # Protocol 11: Part Design bodies and features are complex parametric
    # modelling; distance/angle measurement stays scoped (read-only).
    "create_body", "create_pad", "create_pocket", "create_revolution",
    "create_pattern",
    # Protocol 13: FEM mesh generation shells out to the external Gmsh
    # binary, blocked like the rest of the FEM family.
    "fem_mesh",
    # Protocol 13: assembly joints are solver-driven modelling; the joint
    # inventory (list_joints) stays visible as read-only diagnostics.
    "create_joint", "ground_component", "solve_assembly",
    # Protocol 29: auto_mate infers a joint type and then creates and solves,
    # blocked like the rest of the joint family.
    "auto_mate",
    # Protocol 14: DXF-to-solid extrusion creates geometry, blocked like
    # import_file.
    "dxf_to_solid",
    # Protocol 15: the drawing package composes the drawing family.
    "create_drawing_package",
    # Protocol 16: CAM operations run the Path kernel and create documents
    # objects, blocked like the rest of the modelling family.
    "cam_profile",
    # Protocol 12 (node pool): node management and task submission are
    # owner-level operations (submit runs arbitrary code), hidden in restricted
    # mode like Python execution; list_nodes/pool_status/get_pool_task_status
    # stay visible as read-only diagnostics and routing is transparent.
    "add_node", "remove_node", "benchmark_node", "submit_pool_task",
    # Protocol 20: the design table family creates spreadsheets and binds
    # expressions (advanced parametric tooling); regenerate stays visible as a
    # read-only document settle, mirroring the addon-side policy.
    "create_design_table", "bind_expressions", "diff_design",
    # Protocol 30: auto_dimension places dimensions on a TechDraw view,
    # hidden like the rest of the drawing family (add_drawing_dimension).
    "auto_dimension",
})
_registered_tool_functions: dict[str, Callable[..., Any]] = {}
_tools_restricted = False


def configure_restricted_mode(enabled: bool) -> None:
    """Configure discovery before serving; tool wrappers also enforce admission."""
    global _tools_restricted
    state.restricted_mode = enabled
    if enabled == _tools_restricted:
        return
    for name in RESTRICTED_TOOLS:
        if enabled:
            mcp.remove_tool(name)
        else:
            mcp.tool(structured_output=False)(_registered_tool_functions[name])
    _tools_restricted = enabled


@asynccontextmanager
async def server_lifespan(server: FastMCP) -> AsyncIterator[Dict[str, Any]]:
    try:
        logger.info("FreeCADMCP server starting up")
        if state.pool is not None:
            state.pool.start()
            logger.info(
                "Node pool started with %d node(s) from %s",
                len(state.pool.registry), state.pool.registry.path)
        # GUI RPC is optional for headless tools and tool discovery. Connect on
        # the first RPC-backed call instead of blocking MCP initialization.
        yield {}
    finally:
        if state.pool is not None:
            logger.info("Stopping node pool task queue")
            state.pool.stop()
        if state.freecad_connection:
            logger.info("Disconnecting from FreeCAD on shutdown")
            state.freecad_connection.disconnect()
            state.freecad_connection = None
        logger.info("FreeCADMCP server shut down")


mcp = FastMCP(
    "FreeCADMCP",
    instructions="FreeCAD integration through the Model Context Protocol",
    lifespan=server_lifespan,
)


# RunVar gives each event loop its own limiters (including repeated SDK sessions).
_control_limiter: anyio.lowlevel.RunVar[anyio.CapacityLimiter] = anyio.lowlevel.RunVar(
    "freecad_control_limiter"
)
_heavy_limiter: anyio.lowlevel.RunVar[anyio.CapacityLimiter] = anyio.lowlevel.RunVar(
    "freecad_heavy_limiter"
)
_CONTROL_TOOLS = {"get_rpc_status", "get_task_status", "get_async_status"}
_HEAVY_TOOLS = {"execute_code", "execute_code_headless", "run_fem_analysis", "fem_mesh"}


def _tool_limiter(name: str) -> anyio.CapacityLimiter | None:
    """Reserve status capacity independently of long-running work."""
    if name in _CONTROL_TOOLS:
        slot = _control_limiter
    elif name in _HEAVY_TOOLS:
        slot = _heavy_limiter
    else:
        return None
    try:
        return slot.get()
    except LookupError:
        limiter = anyio.CapacityLimiter(4)
        slot.set(limiter)
        return limiter


async def _run_headless_tool(
    call: Callable[[], ToolResponse | CallToolResult], limiter: anyio.CapacityLimiter | None,
) -> ToolResponse | CallToolResult:
    """Signal subprocess cancellation, then join the worker before returning."""
    from threading import Event
    from .headless import cancellation_event

    cancel = Event()
    done = anyio.Event()
    result: ToolResponse | CallToolResult = []

    async def worker() -> None:
        nonlocal result
        try:
            result = await anyio.to_thread.run_sync(call, limiter=limiter)
        finally:
            done.set()

    token = cancellation_event.set(cancel)
    try:
        async with anyio.create_task_group() as tasks:
            tasks.start_soon(worker)
            try:
                await done.wait()
            finally:
                cancel.set()
    finally:
        cancellation_event.reset(token)
    return result


def tool(fn: Callable[..., ToolResponse]) -> Callable[..., ToolResponse | CallToolResult]:
    """Register ``fn`` as a tool whose next reply carries a pending version warning.

    A failure returned as an ``ErrorResponse`` is sent with ``isError`` set.
    """

    @functools.wraps(fn)
    def wrapper(*args: Any, **kwargs: Any) -> ToolResponse | CallToolResult:
        if state.restricted_mode and fn.__name__ in RESTRICTED_TOOLS:
            return CallToolResult(content=[TextContent(type="text", text=
                f"RESTRICTED_MODE: {fn.__name__} is disabled; no operation started.")], isError=True)
        # The SDK passes every tool argument as a kwarg; surface the document
        # and task class so pool routing can use affinity/capability hints.
        doc_token = _routing_doc_name.set(kwargs.get("doc_name"))
        task_token = _routing_task_class.set(_TOOL_TASK_CLASS.get(fn.__name__))
        try:
            response = fn(*args, **kwargs)
        finally:
            _routing_doc_name.reset(doc_token)
            _routing_task_class.reset(task_token)
        is_error = isinstance(response, ErrorResponse)
        with state.lock:
            notice, state.version_notice = state.version_notice, None
        if notice:
            response = [TextContent(type="text", text=f"Warning: {notice}"), *response]
        if is_error:
            return CallToolResult(content=list(response), isError=True)
        return response

    @functools.wraps(fn)
    async def async_wrapper(*args: Any, **kwargs: Any) -> ToolResponse | CallToolResult:
        # SDK 1.x invokes synchronous tools on its event loop. Explicitly
        # offload on both SDK versions so status and cancellation stay usable.
        call = functools.partial(wrapper, *args, **kwargs)
        limiter = _tool_limiter(fn.__name__)
        if fn.__name__ == "execute_code_headless":
            return await _run_headless_tool(call, limiter)
        return await anyio.to_thread.run_sync(call, limiter=limiter)

    _registered_tool_functions[fn.__name__] = async_wrapper
    mcp.tool(structured_output=False)(async_wrapper)
    return wrapper


def get_freecad_connection(doc_name: str | None = None,
                           task_class: str | None = None,
                           node: str | None = None) -> FreeCADConnection:
    pool = state.pool
    if pool is not None:
        return _get_pool_connection(pool, doc_name, task_class, node)
    current = state
    with current.lock:
        cached = current.freecad_connection
        if cached is not None:
            cached.restricted_mode = current.restricted_mode
    # Only initial callers wait for admission. A cached client remains usable
    # while another caller refreshes its compatibility information.
    if not current.connection_lock.acquire(blocking=cached is None):
        assert cached is not None
        return cached
    try:
        return _check_freecad_connection(current)
    finally:
        current.connection_lock.release()


def _get_pool_connection(pool: NodePool, doc_name: str | None = None,
                         task_class: str | None = None,
                         node: str | None = None) -> FreeCADConnection:
    """Resolve a node connection in pool mode (affinity, then capability/load)."""
    router = pool.router
    if doc_name is None:
        doc_name = _routing_doc_name.get()
    if task_class is None:
        task_class = _routing_task_class.get()
    if node is None:
        if doc_name is not None:
            node = router.resolve_document(doc_name)
            if node is None:
                raise Exception(
                    f"Document '{doc_name}' is not available on any healthy pool node. "
                    "Its owner may be down: restore the node, or reopen the document "
                    "from its saved file (pool routing keeps a document on its owner)."
                )
        else:
            try:
                node = router.select(task_class=task_class)
            except RoutingError as exc:
                raise Exception(str(exc)) from exc
    connection = pool.connection_for(node)
    _verify_pool_node(pool, node, connection)
    return connection


def _verify_pool_node(pool: NodePool, node: str,
                      connection: FreeCADConnection) -> None:
    """Ping + version-check a node once; mark it down if it does not answer."""
    if pool.is_verified(node):
        return
    router = pool.router
    try:
        if not connection.ping():
            raise Exception("ping returned False")
        notice = connection.check_addon_version()
    except Exception as exc:
        router.mark_down(node)
        pool.invalidate(node)
        raise Exception(f"Pool node '{node}' is unreachable: {exc}") from exc
    router.mark_up(node)
    pool.mark_verified(node)
    if notice:
        with state.lock:
            state.version_notice = notice
        logger.warning(f"Node '{node}': {notice}")


def _check_freecad_connection(current: ServerState) -> FreeCADConnection:
    """Check the connection without holding the reply/state lock during I/O."""
    with current.lock:
        connection = current.freecad_connection
        host, token, port = current.rpc_host, current.auth_token, current.rpc_port
    if connection is None:
        connection = FreeCADConnection(host=host, port=port, token=token)
        connection.restricted_mode = current.restricted_mode
        try:
            # ping() raises, rather than returning False, when nothing listens.
            reachable = connection.ping()
        except Exception as e:
            connection.disconnect()
            if isinstance(e, xmlrpc.client.ProtocolError) and e.errcode == 401:
                raise Exception(
                    "FreeCAD rejected the connection: the addon requires an auth "
                    "token, and none or a different one was given. Pass the token "
                    "set with 'Set Auth Token' in FreeCAD through the "
                    "FREECAD_MCP_TOKEN environment variable or --auth-token."
                ) from e
            raise Exception(
                f"Failed to connect to FreeCAD ({e}). Make sure the FreeCAD addon is running."
            ) from e
        if not reachable:
            logger.error("Failed to ping FreeCAD")
            connection.disconnect()
            raise Exception(
                "Failed to connect to FreeCAD. Make sure the FreeCAD addon is running."
            )
    notice = connection.check_addon_version()
    with current.lock:
        current.freecad_connection = connection
        if notice != current.last_version_notice:
            current.version_notice = notice
            current.last_version_notice = notice
            if notice:
                logger.warning(notice)
    return connection


@tool
def create_document(ctx: Context, name: str) -> list[TextContent]:
    """Create a new document in FreeCAD.

    Args:
        name: The name of the document to create.

    Returns:
        A message indicating the success or failure of the document creation.

    Examples:
        If you want to create a document named "MyDocument", you can use the following data.
        ```json
        {
            "name": "MyDocument"
        }
        ```
    """
    pool = state.pool
    if pool is None:
        return create_document_operation(get_freecad_connection(), name)
    # Pool mode: pick a node for the fresh document and bind the affinity to
    # its actual (sanitised) name so later calls reach the same node.
    node = pool.router.select()
    connection = _get_pool_connection(pool, node=node)
    return create_document_operation(
        connection, name,
        on_created=lambda actual: pool.router.assign_document(actual, node=node),
    )


@tool
def create_object(
    ctx: Context,
    doc_name: str,
    obj_type: str,
    obj_name: str,
    analysis_name: str | None = None,
    obj_properties: dict[str, Any] | None = None,
    include_screenshot: bool = True,
    view_name: ViewName = "Isometric",
) -> list[TextContent | ImageContent]:
    """Create a new object in FreeCAD.

    ``obj_type`` must name a type registered in FreeCAD's C++ type system, such
    as "Part::", "PartDesign::" or "Fem::" types. A number of FreeCAD features
    are implemented in Python rather than C++ and so are not registered types;
    of those, these are supported here through dedicated factories. They accept
    the properties listed beside them (required for Draft factories):

        Part::Tube        InnerRadius, OuterRadius, Height (optional; defaults 2, 5, 10 mm)
        Draft::Circle     Radius
        Draft::Rectangle  Length, Height
        Draft::Polygon    FacesNumber, Radius
        Draft::Wire       Points (list of {x, y, z}), optional Closed

    Any other Python-implemented type (Draft::Point, Draft::Ellipse, ...) must
    be built with ``execute_code`` instead.

    Note that the Draft factories name objects themselves, so for those the
    returned object_name will differ from the requested obj_name, which is
    applied to the object's Label instead. Always use the returned name in
    later get_object/edit_object calls.

    Args:
        doc_name: The name of the document to create the object in.
        obj_type: The type of the object to create (e.g. 'Part::Box', 'Part::Cylinder', 'Part::Cut', 'PartDesign::Body', etc.).
        obj_name: The name of the object to create.
        obj_properties: The properties of the object to create.
        include_screenshot: Whether to return a screenshot of the model (default True).
            Set to False to save tokens when visual feedback is not needed,
            e.g. for intermediate steps in a longer sequence of changes.
        view_name: The view orientation of the returned screenshot (default "Isometric").
            Pick the view that best shows the change being made.

    Returns:
        A message indicating the success or failure of the object creation and a screenshot of the object.

    Examples:
        If you want to create a cylinder with a height of 30 and a radius of 10, you can use the following data.
        ```json
        {
            "doc_name": "MyCylinder",
            "obj_name": "Cylinder",
            "obj_type": "Part::Cylinder",
            "obj_properties": {
                "Height": 30,
                "Radius": 10,
                "Placement": {
                    "Base": {
                        "x": 10,
                        "y": 10,
                        "z": 0
                    },
                    "Rotation": {
                        "Axis": {
                            "x": 0,
                            "y": 0,
                            "z": 1
                        },
                        "Angle": 45
                    }
                },
                "ViewObject": {
                    "ShapeColor": [0.5, 0.5, 0.5, 1.0]
                }
            }
        }
        ```

        If you want to cut one solid out of another, create both solids first,
        then reference them by name as 'Base' and 'Tool'.
        ```json
        {
            "doc_name": "MyPart",
            "obj_name": "Cut",
            "obj_type": "Part::Cut",
            "obj_properties": {
                "Base": "Box",
                "Tool": "Cylinder"
            }
        }
        ```

        If you want to create a pipe with an outer diameter of 250, a 10 wall
        and a length of 500, you can use the following data.
        ```json
        {
            "doc_name": "MyPipe",
            "obj_name": "Pipe",
            "obj_type": "Part::Tube",
            "obj_properties": {
                "OuterRadius": 125,
                "InnerRadius": 115,
                "Height": 500
            }
        }
        ```

        If you want to create a FEM analysis, you can use the following data.
        ```json
        {
            "doc_name": "MyFEMAnalysis",
            "obj_name": "FemAnalysis",
            "obj_type": "Fem::AnalysisPython"
        }
        ```

        If you want to create a FEM constraint, you can use the following data.
        ```json
        {
            "doc_name": "MyFEMAnalysis",
            "obj_name": "FemConstraint",
            "obj_type": "Fem::ConstraintFixed",
            "analysis_name": "FemAnalysis",
            "obj_properties": {
                "References": [
                    {
                        "object_name": "MyObject",
                        "face": "Face1"
                    }
                ]
            }
        }
        ```

        If you want to create a FEM mechanical material, you can use the following data.
        ```json
        {
            "doc_name": "MyFEMAnalysis",
            "obj_name": "FemMechanicalMaterial",
            "obj_type": "Fem::MaterialCommon",
            "analysis_name": "FemAnalysis",
            "obj_properties": {
                "Material": {
                    "Name": "MyMaterial",
                    "Density": "7900 kg/m^3",
                    "YoungsModulus": "210 GPa",
                    "PoissonRatio": "0.3"
                }
            }
        }
        ```

        If you want to create a FEM mesh, you can use the following data.
        The `Shape` property is required (legacy `Part` is also accepted).
        On FreeCAD 1.x the size limits are `CharacteristicLengthMax/Min`;
        the legacy `ElementSizeMax/Min` keys are also accepted.
        ```json
        {
            "doc_name": "MyFEMAnalysis",
            "obj_name": "FemMesh",
            "obj_type": "Fem::FemMeshGmsh",
            "analysis_name": "FemAnalysis",
            "obj_properties": {
                "Shape": "MyObject",
                "CharacteristicLengthMax": 10,
                "CharacteristicLengthMin": 0.1
            }
        }
        ```
    """
    return create_object_operation(
        get_freecad_connection(),
        state.only_text_feedback,
        doc_name,
        obj_type,
        obj_name,
        analysis_name,
        obj_properties,
        include_screenshot,
        view_name,
    )


@tool
def edit_object(
    ctx: Context,
    doc_name: str,
    obj_name: str,
    obj_properties: dict[str, Any],
    include_screenshot: bool = True,
    view_name: ViewName = "Isometric",
) -> list[TextContent | ImageContent]:
    """Edit an object in FreeCAD.
    This tool is used when the `create_object` tool cannot handle the object creation.

    Args:
        doc_name: The name of the document to edit the object in.
        obj_name: The name of the object to edit.
        obj_properties: The properties of the object to edit.
        include_screenshot: Whether to return a screenshot of the model (default True).
            Set to False to save tokens when visual feedback is not needed,
            e.g. for intermediate steps in a longer sequence of changes.
        view_name: The view orientation of the returned screenshot (default "Isometric").
            Pick the view that best shows the change being made.

    Returns:
        A message indicating the success or failure of the object editing and a screenshot of the object.
    """
    return edit_object_operation(
        get_freecad_connection(),
        state.only_text_feedback,
        doc_name,
        obj_name,
        obj_properties,
        include_screenshot,
        view_name,
    )


@tool
def delete_object(
    ctx: Context,
    doc_name: str,
    obj_name: str,
    include_screenshot: bool = True,
    view_name: ViewName = "Isometric",
) -> list[TextContent | ImageContent]:
    """Delete an object in FreeCAD.

    Args:
        doc_name: The name of the document to delete the object from.
        obj_name: The name of the object to delete.
        include_screenshot: Whether to return a screenshot of the model (default True).
            Set to False to save tokens when visual feedback is not needed,
            e.g. for intermediate steps in a longer sequence of changes.
        view_name: The view orientation of the returned screenshot (default "Isometric").
            Pick the view that best shows the change being made.

    Returns:
        A message indicating the success or failure of the object deletion and a screenshot of the object.
    """
    return delete_object_operation(
        get_freecad_connection(),
        state.only_text_feedback,
        doc_name,
        obj_name,
        include_screenshot,
        view_name,
    )


@tool
def execute_code_async(ctx: Context, code: str) -> list[TextContent]:
    """Execute Python code in FreeCAD without waiting for completion.

    Use this ONLY for long-running background computations that do NOT touch the
    FreeCAD GUI or mutate the FreeCAD document tree directly.

    This tool runs the submitted code in a background thread and returns
    immediately. Because it does not run on FreeCAD's main GUI thread, the code
    must NOT directly call FreeCADGui APIs, manipulate the active view or
    selection, create or edit document objects, change object properties, call
    doc.recompute(), or save documents. FreeCAD documents and the Coin3D
    scenegraph are not thread-safe: writing to them from this thread races the
    GUI thread and can wedge FreeCAD's event loop, after which the RPC server
    stops responding entirely and FreeCAD must be restarted.

    Every document or view write must instead be handed to the GUI thread through
    the injected commit() helper:

        commit(fn, timeout=120) -> fn's return value

    Scripts share a live namespace. Saved functions can use commit() in later
    async calls; calling it from execute_code or a GUI callback raises immediately.
    Only one shared-namespace script is admitted at a time. Overlapping scripts
    return SCRIPT_BUSY without starting; status and document tools remain usable.

    commit() queues fn on the GUI thread, waits for it, and raises RuntimeError if
    dispatch fails or times out. Example:

        fused = base.fuse(addition).removeSplitter()   # slow, safe in background

        def apply():                                   # runs on the GUI thread
            obj.Shape = fused
            doc.recompute()

        commit(apply)

    For code that is not dominated by heavy geometry computation, use execute_code
    instead. execute_code runs entirely on the FreeCAD GUI thread and is the safe
    default for normal FreeCAD automation.

    Use execute_code_async only when the heavy part is long-running OCCT geometry
    (e.g. fuse/cut/loft on already-fetched shapes) or other CPU-bound computation
    that would exceed execute_code's 90 s GUI-thread budget.

    Typical usage pattern:
    1. Fetch shapes into module-level variables first (via execute_code).
    2. Run the heavy computation via execute_code_async.
    3. Apply the result inside commit(), or store it in a module-level Python
       variable (not in the FreeCAD document) for a later execute_code call.

    Performance note: boolean operations against shapes with many faces (e.g. a
    ribbed lid) are expensive. Fuse the additions together first, then apply a
    single boolean against the heavy shape, and avoid doc.recompute() unless the
    dependency graph really needs it.

    Args:
        code: Background-safe Python code to execute. Use commit(fn) for all
            document and view writes.

    Returns:
        A message with the job_id of the started background execution.
    """
    return execute_code_async_operation(get_freecad_connection(), code)


@tool
def execute_code_headless(ctx: Context, code: str, timeout: PositiveTimeout = 600) -> list[TextContent]:
    """Run a FreeCAD Python script in a separate headless `freecadcmd` process.

    Use this for OCCT work that can crash or block FreeCAD: helical threads
    (makeHelix + makePipeShell), lofts and sweeps, booleans with many or
    B-spline tools, long parametric rebuilds. A native OpenCascade crash
    here only kills the helper process; the GUI and its open documents
    survive, and the tool reports the crash signal and the script's output.

    The script runs on the MCP server machine, independently of --host, in a
    fresh process without GUI: import FreeCAD/Part
    yourself, open documents from disk (FreeCAD.openDocument(path)), save
    results with doc.save()/saveAs() or Shape.exportBrep(). Nothing from the
    execute_code namespace is available. Print progress to stdout; it is
    returned when the process ends. After the script saved a .FCStd that is
    open in the GUI, call reload_document(doc_name) to show the result.

    Args:
        code: Complete Python script for freecadcmd.
        timeout: Positive finite seconds to wait before killing the process
            (default 600). Partial output is preserved on timeout.

    Returns:
        Exit status, crash/timeout diagnosis and the script's printed output.
    """
    return execute_code_headless_operation(state.freecadcmd, code, timeout)


@tool
def get_task_status(ctx: Context, task_id: str | None = None) -> list[TextContent]:
    """Poll a timed-out GUI operation without waiting for the GUI thread.

    Omit task_id to list pending work and the last 20 completed operations.
    A timed_out_running task can still mutate the document. Wait for its final
    result before retrying. History is in-memory and resets when FreeCAD exits;
    large result previews are capped at 65,536 serialized characters and marked
    result_truncated.
    """
    return get_task_status_operation(get_freecad_connection(), task_id)


@tool
def get_async_status(ctx: Context, job_id: str = "") -> list[TextContent]:
    """Report the state of background jobs started by execute_code_async.

    Does not use the FreeCAD GUI thread, so it answers even while a job runs.

    Args:
        job_id: The id returned by execute_code_async. Empty lists all running
            jobs and up to 20 recently completed jobs.

    Returns:
        For one job: its state (running/done/failed), the error and traceback
        when it failed. History is held in memory until FreeCAD exits.
    """
    return get_async_status_operation(get_freecad_connection(), job_id)


@tool
def execute_code(
    ctx: Context,
    code: str,
    include_screenshot: bool = True,
    view_name: ViewName = "Isometric",
    timeout: PositiveTimeout | None = None,
    rollback: bool = False,
) -> list[TextContent | ImageContent]:
    """Execute arbitrary Python code in FreeCAD.

    Args:
        code: The Python code to execute.
        include_screenshot: Whether to return a screenshot of the model (default True).
            Set to False to save tokens when the code does not change the model's
            appearance, e.g. analytical or computational scripts whose result is
            printed output, or intermediate steps in a longer sequence of changes.
        view_name: The view orientation of the returned screenshot (default "Isometric").
            Pick the view that best shows the change being made.
        timeout: Positive finite seconds for each of the queue and GUI execution
            budgets, overriding the 90 s default for this call (capped at 1800).
            Raise it for slow work that must
            run on the GUI thread, such as importing or exporting a large STEP
            assembly. Without it the call reports a timeout while the task keeps
            running; poll get_task_status using the returned task_id for the late result. Prefer
            execute_code_async for heavy pure-geometry work that touches neither
            the document nor the GUI.
        rollback: Run the code as one transaction in every open document
            (default False). On failure, attempt to restore undo-recorded
            changes. Manipulating transactions or undo history returns
            cleanup_incomplete; inspect before retrying. Variables, files,
            view settings and closed documents are not restored. Existing
            pending document transactions must be finished first.

    Returns:
        A message indicating the success or failure of the code execution, the output of the code execution, and a screenshot of the object.
    """
    return execute_code_operation(
        get_freecad_connection(),
        state.only_text_feedback,
        code,
        include_screenshot,
        view_name,
        timeout,
        rollback,
    )


@tool
def get_view(
    ctx: Context,
    view_name: ViewName,
    width: int | None = None,
    height: int | None = None,
    focus_object: str | None = None,
    background: Literal["current", "white", "black", "transparent"] | None = None,
    display_mode: Literal["shaded", "wireframe", "flat_lines", "points"] | None = None,
) -> list[ImageContent | TextContent]:
    """Get a screenshot of the active view.

    Args:
        view_name: The name of the view to get the screenshot of.
        The following views are available:
        - "Isometric"
        - "Front"
        - "Top"
        - "Right"
        - "Back"
        - "Left"
        - "Bottom"
        - "Dimetric"
        - "Trimetric"
        width: Requested width in pixels. With both dimensions omitted, the
            viewport is scaled to a maximum edge of 1024 pixels. If only one
            dimension is omitted, that dimension uses the viewport size.
        height: Requested height in pixels, following the same sizing rules.
        focus_object: The name of the object to focus on. If not specified, fits all objects in the view.
        background: The image background: "current" (default, the viewport
            as displayed), "white", "black" or "transparent". Transparent is
            useful for embedding the render in documentation.
        display_mode: Temporarily switch every viewable object to this display
            mode for the capture, then restore the originals: "shaded",
            "wireframe", "flat_lines" or "points". The document state is left
            untouched, so repeated calls give the same result.

    Returns:
        A screenshot of the active view.
    """
    return get_view_operation(
        get_freecad_connection(), view_name, width, height, focus_object,
        background=background, display_mode=display_mode,
    )


@tool
def insert_part_from_library(
    ctx: Context,
    relative_path: str,
    include_screenshot: bool = True,
    view_name: ViewName = "Isometric",
) -> list[TextContent | ImageContent]:
    """Insert a part from the parts library addon.

    Args:
        relative_path: The relative path of the part to insert.
        include_screenshot: Whether to return a screenshot of the model (default True).
            Set to False to save tokens when visual feedback is not needed,
            e.g. for intermediate steps in a longer sequence of changes.
        view_name: The view orientation of the returned screenshot (default "Isometric").
            Pick the view that best shows the change being made.

    Returns:
        A message indicating the success or failure of the part insertion and a screenshot of the object.
    """
    return insert_part_from_library_operation(
        get_freecad_connection(),
        state.only_text_feedback,
        relative_path,
        include_screenshot,
        view_name,
    )


@tool
def get_objects(
    ctx: Context,
    doc_name: str,
    include_screenshot: bool = True,
    view_name: ViewName = "Isometric",
) -> list[TextContent | ImageContent]:
    """Get all objects in a document.
    You can use this tool to get the objects in a document to see what you can check or edit.

    Args:
        doc_name: The name of the document to get the objects from.
        include_screenshot: Whether to return a screenshot of the document (default True).
            Set to False to save tokens when only the object data is needed.
        view_name: The view orientation of the returned screenshot (default "Isometric").

    Returns:
        A list of objects in the document and a screenshot of the document.
    """
    return get_objects_operation(
        get_freecad_connection(),
        state.only_text_feedback,
        doc_name,
        include_screenshot,
        view_name,
    )


@tool
def get_object(
    ctx: Context,
    doc_name: str,
    obj_name: str,
    include_screenshot: bool = True,
    view_name: ViewName = "Isometric",
) -> list[TextContent | ImageContent]:
    """Get an object from a document.
    You can use this tool to get the properties of an object to see what you can check or edit.

    Args:
        doc_name: The name of the document to get the object from.
        obj_name: The name of the object to get.
        include_screenshot: Whether to return a screenshot of the document (default True).
            Set to False to save tokens when only the object data is needed.
        view_name: The view orientation of the returned screenshot (default "Isometric").

    Returns:
        The object and a screenshot of the object.
    """
    return get_object_operation(
        get_freecad_connection(),
        state.only_text_feedback,
        doc_name,
        obj_name,
        include_screenshot,
        view_name,
    )


@tool
def get_parts_list(ctx: Context) -> list[TextContent]:
    """Get the list of parts in the parts library addon.
    """
    return get_parts_list_operation(get_freecad_connection())


@tool
def reload_document(ctx: Context, doc_name: str) -> list[TextContent]:
    """Close and re-open a document to pick up external file changes.

    Use this AFTER the document's .FCStd file has been modified by
    something outside of FreeCAD's GUI process — for example, a
    headless `freecadcmd` script that edited and saved the file. The
    open GUI document is otherwise unaware of on-disk changes; this
    tool closes the stale in-memory copy and reopens the file from
    disk so the GUI shows current geometry.

    Args:
        doc_name: The name of the open document to reload. Must match
            the name shown by ``list_documents``.

    Returns:
        A message confirming the document was reloaded, or describing
        the failure (document not loaded, no associated file, etc).
        FreeCAD names the reopened document after the file stem, which
        can differ from ``doc_name`` ("HandleConcept3D" saved as
        handle-concept-3d.FCStd reopens as handle_concept_3d); the reply
        names the document you should use from then on.

    Examples:
        ```json
        {
            "doc_name": "chassis"
        }
        ```
    """
    return reload_document_operation(get_freecad_connection(), doc_name)


@tool
def save_document(ctx: Context, doc_name: str) -> list[TextContent]:
    """Save an open document back to its file on disk.

    The document must already have a file (created with save_document_as or
    opened from disk). Unsaved scratch documents have no target; this tool
    reports that instead of guessing a path. Files are written on the
    FreeCAD machine, not on the MCP client.

    Args:
        doc_name: The name of the open document to save.

    Returns:
        A message confirming the saved file path, or the error.
    """
    return save_document_operation(get_freecad_connection(), doc_name)


@tool
def save_document_as(ctx: Context, doc_name: str, path: str) -> list[TextContent]:
    """Save an open document under a new file name.

    The document keeps its in-memory name; from this call on it is associated
    with the new file (save_document and reload_document follow it there).
    Existing files are overwritten without asking. The path is on the FreeCAD
    machine; use an absolute path or a name relative to an already saved
    document's directory.

    Args:
        doc_name: The name of the open document to save.
        path: Destination file path, normally ending in .FCStd.

    Returns:
        A message confirming the saved file path, or the error.
    """
    return save_document_as_operation(get_freecad_connection(), doc_name, path)


@tool
def close_document(ctx: Context, doc_name: str) -> list[TextContent]:
    """Close an open document.

    Unsaved changes are lost — there is no confirmation dialog over RPC, so
    call save_document first when the work must be kept. This is the RPC
    counterpart of closing the document's tab in the GUI.

    Args:
        doc_name: The name of the open document to close.

    Returns:
        A message confirming the document was closed, or the error.
    """
    return close_document_operation(get_freecad_connection(), doc_name)


@tool
def get_mass_properties(
    ctx: Context,
    doc_name: str,
    obj_names: list[str] | None = None,
    check_interference: bool = False,
) -> list[TextContent]:
    """Measure the shapes of objects in a document.

    For every object with a Shape (or every object when obj_names is omitted)
    returns volume and area in FreeCAD's internal units (mm, mm^2), centre of
    mass, bounding box, validity/closure flags, solid/face/edge/vertex counts
    and the 3x3 matrix of inertia. Mass itself needs a material density,
    which documents do not carry by default; derive it as volume x density.

    With check_interference=true every pair of measured shapes is checked for
    overlap; interfering pairs are reported with their shared volume and
    minimum distance. The check is O(n^2) — keep obj_names small for large
    documents.

    Args:
        doc_name: The name of the document to measure.
        obj_names: Object names to measure. Omit to measure every object that
            has a Shape.
        check_interference: Also report pairwise overlaps (default False).

    Returns:
        JSON with per-object measurements and, when requested, an
        interference list. Objects without a Shape are skipped.
    """
    return get_mass_properties_operation(get_freecad_connection(), doc_name, obj_names, check_interference)


@tool
def create_drawing_page(
    ctx: Context,
    doc_name: str,
    page_name: str = "Page",
    template: str | None = None,
    views: list[dict[str, Any]] | None = None,
) -> list[TextContent]:
    """Create a TechDraw drawing page with projected views of existing objects.

    Builds a TechDraw::DrawPage with a drawing template and one
    TechDraw::DrawViewPart per requested view, projected from the shapes of
    existing document objects. The page appears as a new tab in the FreeCAD
    GUI; use export_drawing to write it to a file.

    Each entry of views is an object with:
        object_name (required): name of an existing object with a Shape.
        direction: projection direction as {"x", "y", "z"} or [x, y, z].
            Common choices: top (0, 0, 1), front (0, -1, 0), right (1, 0, 0).
        x_direction: optional horizontal direction of the projection.
        x, y: optional position on the page in mm.
        scale: optional positive scale factor (default: page scale).
        rotation: optional rotation in degrees.
        caption: optional view caption text.

    template names a TechDraw template file (see the Templates directory of
    your FreeCAD installation, e.g. "A3_Landscape_blank.svg"). When omitted,
    the first installed template in alphabetical order is used and its name
    is reported in the reply.

    Args:
        doc_name: The name of the document to create the page in.
        page_name: Requested name of the page (FreeCAD may sanitise it).
        template: Template file name or absolute path; None for the default.
        views: List of view specifications (at least one required).

    Returns:
        A message with the actual page name, the template used and the
        created view names.

    Examples:
        Create a page with a top view of a box:
        ```json
        {
            "doc_name": "MyDocument",
            "page_name": "Outline",
            "template": "A3_Landscape_blank.svg",
            "views": [
                {"object_name": "Box", "direction": {"x": 0, "y": 0, "z": 1}}
            ]
        }
        ```
    """
    return create_drawing_page_operation(get_freecad_connection(), doc_name, page_name, template, views)


@tool
def create_drawing_package(
    ctx: Context,
    doc_name: str,
    source_object: str,
    page_name: str = "Package",
    views: list[str] | None = None,
    template: str | None = None,
    title_block: dict[str, str] | None = None,
    bom: bool = True,
    export_formats: list[str] | None = None,
    export_dir: str | None = None,
) -> list[TextContent]:
    """Create a documented drawing package for one part in a single call.

    Builds a TechDraw page with the standard projected views of
    ``source_object`` (front/top/right/isometric by default), places them
    proportionally to the template size, fills the template's editable title
    block, adds a bill of materials collected from the document's solids and
    exports the page to the requested formats (PDF by default).

    ``views`` is a list of preset names: front, back, top, bottom, right,
    left, isometric. ``title_block`` overrides template fields (e.g.
    {"title": "Bracket", "part_material": "Al 6061"}); the editable keys
    depend on the template and vary between FreeCAD versions, so keys the
    template does not have are ignored and reported in the reply instead of
    failing the package. The BOM is collected from the document's solid
    objects (position/name/quantity/volume); pass ``bom=False`` to skip it.
    ``export_formats`` accepts dxf/svg/pdf — PDF and SVG need the FreeCAD
    GUI, DXF works headless. ``export_dir`` (optional) writes the exports as
    ``<page>.<ext>`` into that directory; without it the exports go to
    temporary files whose paths are reported.

    Args:
        doc_name: The name of the document with the part.
        source_object: Name of the object to document (must have a Shape).
        page_name: Requested name of the drawing page.
        views: View presets to include (default front/top/right/isometric).
        template: TechDraw template file name or absolute path; None for the default.
        title_block: Template editable-text overrides (e.g. title, part_material).
        bom: Whether to add a bill of materials (default True).
        export_formats: Export formats, e.g. ["pdf"] or ["dxf", "svg"] (default ["pdf"]).
        export_dir: Optional directory for the exported files.

    Returns:
        A message with the page name, template, view names, BOM row count and
        the exported file paths.
    """
    return create_drawing_package_operation(
        get_freecad_connection(),
        doc_name,
        source_object,
        page_name,
        views,
        template,
        title_block,
        bom,
        export_formats,
        export_dir,
    )


@tool
def export_drawing(
    ctx: Context,
    doc_name: str,
    page_name: str,
    fmt: Literal["dxf", "svg", "pdf"] = "dxf",
    path: str | None = None,
) -> list[TextContent]:
    """Export a TechDraw drawing page to a file on the FreeCAD machine.

    Formats: dxf (works everywhere, including headless freecadcmd), svg and
    pdf (need the FreeCAD GUI process, which the addon runs in). The written
    file lives on the machine running FreeCAD, not on the MCP client; the
    reply reports the absolute path and the file size.

    Args:
        doc_name: The name of the document containing the page.
        page_name: The name of the drawing page (see create_drawing_page).
        fmt: Export format: "dxf", "svg" or "pdf" (default "dxf").
        path: Destination path. Relative paths anchor at the directory of the
            document's saved file; an unsaved document needs an absolute
            path. Omit to write into a temporary file and get its path back.

    Returns:
        A message with the exported file path, format and size, or the error.
    """
    return export_drawing_operation(get_freecad_connection(), doc_name, page_name, fmt, path)


@tool
def import_file(ctx: Context, doc_name: str, path: str) -> list[TextContent]:
    """Import a CAD, DXF or mesh file into an open document.

    Supported formats by extension: STEP (.step/.stp), IGES (.iges/.igs),
    BREP (.brep) — imported as Part objects; DXF (.dxf) — imported as 2D Draft
    geometry (lines, circles, arcs) plus its layers; STL (.stl), OBJ (.obj),
    3MF (.3mf), PLY (.ply) — imported as Mesh objects. The file is read from
    the FreeCAD machine, so pass a path that exists there. Objects created by
    the import are listed in the reply; use them like any other document
    object.

    For .FCStd documents use reload_document (or openDocument via
    execute_code); for formats not listed here, use execute_code.

    Args:
        doc_name: The name of the document to import into.
        path: Absolute path of the file on the FreeCAD machine.

    Returns:
        A message listing the imported objects, or the error.
    """
    return import_file_operation(get_freecad_connection(), doc_name, path)


@tool
def export_objects(
    ctx: Context,
    doc_name: str,
    obj_names: list[str],
    path: str,
    fmt: Literal["step", "stp", "iges", "igs", "brep", "stl", "obj", "3mf"] | None = None,
) -> list[TextContent]:
    """Export document objects to a CAD or mesh file on the FreeCAD machine.

    The format comes from the path extension: STEP (.step/.stp), IGES
    (.iges/.igs) and BREP (.brep) exports require Part shapes; STL (.stl),
    OBJ (.obj) and 3MF (.3mf) accept Mesh objects and also mesh Part shapes
    automatically (linear deflection 0.1 mm). fmt overrides the extension
    when the two disagree. The written file lives on the machine running
    FreeCAD; the reply reports the absolute path and the file size.

    Args:
        doc_name: The name of the document containing the objects.
        obj_names: Names of the objects to export.
        path: Destination path (absolute, or relative to an unsaved-unknown
            directory — prefer absolute).
        fmt: Optional format override ("step", "iges", "brep", "stl", "obj",
            "3mf", ...).

    Returns:
        A message with the exported file path, format and size, or the error.
    """
    return export_objects_operation(get_freecad_connection(), doc_name, obj_names, path, fmt)


@tool
def export_validate(
    ctx: Context,
    doc_name: str,
    objects: list[str] | None = None,
    formats: list[str] | None = None,
    cad_tolerance_percent: float = 0.5,
    mesh_tolerance_percent: float = 5.0,
) -> list[TextContent]:
    """Round-trip objects through export and import to verify fidelity.

    Every selected object is exported to a temporary file and imported back
    into a scratch document, then compared against the original: volume,
    solid count, bounding box and validity for CAD formats (``step``,
    ``stp``, ``brep``), volume for mesh formats (``stl``, ``obj``, ``3mf``).
    A check passes when the volume stays within its tolerance
    (``cad_tolerance_percent`` defaults to 0.5 -- CAD round-trips are exact
    to machine precision; ``mesh_tolerance_percent`` defaults to 5.0 because
    tessellation error grows for small curved parts) and the CAD structure
    survives. ``objects`` defaults to every object with a shape or mesh (at
    most 20); ``formats`` defaults to ``["step", "stl"]`` and a format that
    does not apply to an object is skipped. IGES is rejected: the format does
    not reliably preserve solids. The scratch document and the temporary
    files are cleaned up; the original document is not modified.

    Args:
        doc_name: Name of the FreeCAD document.
        objects: Object names to check (default: every shape or mesh object).
        formats: Export formats to round-trip (default: step and stl).
        cad_tolerance_percent: Allowed volume deviation for CAD formats.
        mesh_tolerance_percent: Allowed volume deviation for mesh formats.
    """
    return export_validate_operation(get_freecad_connection(), doc_name,
                                     objects, formats, cad_tolerance_percent,
                                     mesh_tolerance_percent)


@tool
def create_standard_part(
    ctx: Context,
    doc_name: str,
    kind: Literal["hex_bolt", "hex_nut", "washer", "spur_gear",
                  "coil_spring", "ball_bearing", "i_beam"],
    name: str = "StdPart",
    size: str | None = None,
    params: dict[str, Any] | None = None,
) -> list[TextContent]:
    """Generate a standard part (fastener, gear, spring, bearing, beam).

    Parts are static ``Part::Feature`` geometry built along +Z from
    reference dimension tables (ISO 4014/4017 heads, ISO 4032-style nut
    heights, DIN 125A washers) -- nominal values, not a substitute for
    the current standard revision; explicit ``params`` override any
    tabulated value. Kinds and their ``params`` (all mm):

    - ``hex_bolt``: ``length`` (shank, required); ``diameter`` unless a
      ``size`` is given; ``head_width``/``head_height`` default from the
      size table (or 1.6/0.65 x diameter).
    - ``hex_nut``: ``diameter`` unless ``size`` given; ``width``
      (across flats) and ``height`` default from the size table.
    - ``washer``: with ``size`` the DIN 125A table fills
      ``inner_diameter``/``outer_diameter``/``thickness``; without a size
      all three are required.
    - ``spur_gear``: ``module``, ``teeth`` (6..300), ``width`` required;
      ``pressure_angle`` defaults to 20 (10..45); ``bore`` defaults to 0
      and must stay inside the root circle. True involute flanks,
      ha*=1, hf*=1.25, no profile shift.
    - ``coil_spring``: ``wire_diameter``, ``coil_diameter`` (mean, must
      exceed the wire), ``free_length`` (must exceed the wire),
      ``active_coils`` (> 0) all required; plain-ended helicoid sweep.
    - ``ball_bearing``: ``bore``, ``outer_diameter`` (> 1.2 x bore),
      ``width`` required; ``ball_count`` defaults to 8. An envelope
      (two rings plus ball spheres), not raceway-accurate geometry.
    - ``i_beam``: ``height``, ``flange_width``, ``web_thickness``
      (< flange width), ``flange_thickness`` (< height/2), ``length``
      (extrusion) all required.

    The response carries the created object's name, the resolved
    parameters, volume, solid count and bounding box. Parameter errors
    are reported before any geometry work; a failing generation leaves
    the document untouched.

    Args:
        doc_name: Name of the FreeCAD document.
        kind: Which standard part to generate.
        name: Name for the created object (default "StdPart").
        size: Fastener size designation "M5".."M24" (hex_bolt, hex_nut,
            washer); its table values act as parameter defaults.
        params: Kind-specific dimensions as documented above.
    """
    return create_standard_part_operation(get_freecad_connection(), doc_name,
                                          kind, name, size, params)


@tool
def get_spreadsheet(ctx: Context, doc_name: str, sheet_name: str) -> list[TextContent]:
    """Read a FreeCAD spreadsheet: used cells, values, formulas and aliases.

    Returns every cell that has content, with its evaluated value (formula
    cells report their result), the stored formula text when the cell holds
    one, and the cell's alias when it has one. Use set_spreadsheet to write.

    Args:
        doc_name: The name of the document containing the spreadsheet.
        sheet_name: The name of the Spreadsheet::Sheet object.

    Returns:
        JSON with the used range and a per-cell map, or the error.
    """
    return get_spreadsheet_operation(get_freecad_connection(), doc_name, sheet_name)


@tool
def set_spreadsheet(
    ctx: Context,
    doc_name: str,
    sheet_name: str,
    cells: dict[str, Any],
) -> list[TextContent]:
    """Write cells of a FreeCAD spreadsheet.

    cells maps cell addresses ("B3") or existing cell aliases to values.
    Numbers and strings are stored as cell content; a string starting with
    "=" is stored as a formula. The sheet recomputes after writing, and the
    reply reports the evaluated value of every updated cell — formulas that
    fail to evaluate show as an error string there.

    Args:
        doc_name: The name of the document containing the spreadsheet.
        sheet_name: The name of the Spreadsheet::Sheet object.
        cells: {address_or_alias: value} mapping to write.

    Returns:
        A message with the updated cells and their new values, or the error.

    Examples:
        ```json
        {
            "doc_name": "MyDocument",
            "sheet_name": "Parameters",
            "cells": {"width": 40, "area": "=width * 10", "note": "mm"}
        }
        ```
    """
    return set_spreadsheet_operation(get_freecad_connection(), doc_name, sheet_name, cells)


@tool
def set_expression(
    ctx: Context,
    doc_name: str,
    obj_name: str,
    property_path: str,
    expression: str,
) -> list[TextContent]:
    """Bind an object property to a FreeCAD expression (parametric design).

    Sets the property through FreeCAD's expression engine, so it recomputes
    automatically when its references change. A spreadsheet cell alias
    referenced from the sheet's own document can be used as a plain name:
    "width / 2" resolves an alias "width" set on a cell of a sheet named
    Sheet; qualify with the object name when in doubt ("Sheet.width / 2").
    Properties of other objects are referenced by name too ("Box.Length").
    An empty expression clears the binding and restores manual control of
    the property.

    Args:
        doc_name: The name of the document containing the object.
        obj_name: The object whose property to bind.
        property_path: Property path, e.g. "Radius", "Length" or
            "Placement.Base.x".
        expression: The FreeCAD expression; empty string to clear the binding.

    Returns:
        A message confirming the binding and the recomputed property value,
        or the error.
    """
    return set_expression_operation(get_freecad_connection(), doc_name, obj_name, property_path, expression)


@tool
def find_objects(
    ctx: Context,
    doc_name: str,
    type_id: str | None = None,
    name_contains: str | None = None,
    has_shape: bool | None = None,
    volume_min: float | None = None,
    volume_max: float | None = None,
    limit: int = 100,
    include_screenshot: bool = True,
    view_name: ViewName = "Isometric",
) -> list[TextContent | ImageContent]:
    """Search for objects in a document by type, name, shape, or volume.

    Filters combine with AND; omitting one leaves that criterion unconstrained.
    This is a read-only query — use get_object for a single object's full
    serialized properties.

    Args:
        doc_name: The name of the document to search.
        type_id: Exact FreeCAD type id to match, e.g. "Part::Box" or
            "Part::Feature". Omit to match any type.
        name_contains: Substring that an object's internal Name must contain.
        has_shape: True keeps only objects with a Shape, False keeps only
            objects without one. Omit to ignore shape.
        volume_min: Minimum Shape volume (FreeCAD internal units, mm^3).
            Objects without a computable volume are excluded when set.
        volume_max: Maximum Shape volume (mm^3).
        limit: Maximum number of matches to return (default 100). The reply
            reports whether more matches exist beyond the limit.
        include_screenshot: Whether to return a screenshot of the model (default True).
            Set to False to save tokens when visual feedback is not needed.
        view_name: The view orientation of the returned screenshot (default "Isometric").

    Returns:
        JSON with the matched objects (name, type_id, label, and volume when
        available), the total match count, a truncation flag, and a screenshot.
    """
    return find_objects_operation(
        get_freecad_connection(),
        state.only_text_feedback,
        doc_name,
        type_id,
        name_contains,
        has_shape,
        volume_min,
        volume_max,
        limit,
        include_screenshot,
        view_name,
    )


@tool
def create_array(
    ctx: Context,
    doc_name: str,
    base_name: str,
    array_type: Literal["linear", "polar"] = "linear",
    count_x: int = 2,
    count_y: int = 1,
    count_z: int = 1,
    spacing_x: list[float] | None = None,
    spacing_y: list[float] | None = None,
    spacing_z: list[float] | None = None,
    count: int | None = None,
    angle: float = 360.0,
    center: list[float] | None = None,
    fuse: bool = False,
    include_screenshot: bool = True,
    view_name: ViewName = "Isometric",
) -> list[TextContent | ImageContent]:
    """Create a linear or polar Draft array from an existing object.

    Builds a ``use_link=False`` Draft array (a plain Part::FeaturePython
    object) so the result can feed boolean operations directly. The base
    object is left untouched; the array is added as a new object.

    For ``array_type="linear"`` copies are laid out on a grid:
    ``count_x``/``count_y``/``count_z`` set the number of copies per axis and
    ``spacing_x``/``spacing_y``/``spacing_z`` are 3-number spacing vectors
    defaulting to (10,0,0), (0,10,0), (0,0,10).

    For ``array_type="polar"`` copies are placed around ``center`` (default
    the origin): ``count`` is the number of copies and ``angle`` the total
    angle in degrees (default 360 for a full ring).

    ``fuse`` merges the copies into a single solid where supported.

    Args:
        doc_name: The name of the document containing the base object.
        base_name: Name of the existing object to array.
        array_type: "linear" (grid) or "polar" (ring).
        count_x, count_y, count_z: Linear copy counts per axis.
        spacing_x, spacing_y, spacing_z: Linear spacing vectors (3 numbers).
        count: Polar copy count.
        angle: Polar total angle in degrees.
        center: Polar centre as 3 numbers; defaults to the origin.
        fuse: Merge copies into one solid (default False).
        include_screenshot: Whether to return a screenshot of the model (default True).
            Set to False to save tokens when visual feedback is not needed.
        view_name: The view orientation of the returned screenshot (default "Isometric").

    Returns:
        A message with the new array's name, type and element count, and a screenshot.
    """
    return create_array_operation(
        get_freecad_connection(),
        state.only_text_feedback,
        doc_name,
        base_name,
        array_type,
        count_x,
        count_y,
        count_z,
        spacing_x,
        spacing_y,
        spacing_z,
        count,
        angle,
        center,
        fuse,
        include_screenshot,
        view_name,
    )


@tool
def set_appearance(
    ctx: Context,
    doc_name: str,
    obj_name: str,
    color: list[float] | None = None,
    transparency: float | None = None,
    line_color: list[float] | None = None,
    line_width: float | None = None,
    include_screenshot: bool = True,
    view_name: ViewName = "Isometric",
) -> list[TextContent | ImageContent]:
    """Change an object's on-screen appearance (colour, transparency, lines).

    Appearance lives on the object's ViewObject, so this needs the FreeCAD GUI
    process; headless documents have no ViewObject. At least one field must be
    provided. Geometry is not touched.

    Args:
        doc_name: The name of the document containing the object.
        obj_name: The object to restyle.
        color: Fill colour as an RGB or RGBA list of numbers (each 0-1),
            e.g. [0.8, 0.2, 0.2] or [0.8, 0.2, 0.2, 0.5].
        transparency: 0 (opaque) to 100 (fully transparent).
        line_color: Edge colour as an RGB or RGBA list.
        line_width: Positive edge width.
        include_screenshot: Whether to return a screenshot of the model (default True).
            Set to False to save tokens when visual feedback is not needed.
        view_name: The view orientation of the returned screenshot (default "Isometric").

    Returns:
        A message listing the appearance properties that were changed, and a screenshot.
    """
    return set_appearance_operation(
        get_freecad_connection(),
        state.only_text_feedback,
        doc_name,
        obj_name,
        color,
        transparency,
        line_color,
        line_width,
        include_screenshot,
        view_name,
    )


@tool
def add_drawing_dimension(
    ctx: Context,
    doc_name: str,
    page_name: str,
    view_name: str,
    dim_type: Literal["Distance", "DistanceX", "DistanceY", "DistanceZ",
                      "Radius", "Diameter", "Angle"],
    references: list[str],
    format_spec: str | None = None,
    arbitrary: bool | None = None,
    x: float | None = None,
    y: float | None = None,
) -> list[TextContent]:
    """Add a dimension to a TechDraw drawing view.

    The dimension measures view sub-elements you name in ``references`` (for
    example ``["Vertex0", "Vertex2"]`` for a distance, or ``["Edge0"]`` for a
    radius). The number of references must match what ``dim_type`` measures:
    Distance/DistanceX/DistanceY/DistanceZ and Angle take two, Radius and
    Diameter take one. The measured value is rendered on the page and in
    DXF/SVG/PDF export; it is not returned here.

    Args:
        doc_name: The document containing the page.
        page_name: The TechDraw::DrawPage to annotate.
        view_name: The TechDraw::DrawViewPart the dimension measures.
        dim_type: One of Distance, DistanceX, DistanceY, DistanceZ, Radius,
            Diameter, Angle.
        references: View sub-element names, e.g. ["Vertex0", "Vertex2"].
        format_spec: Optional dimension text format, e.g. "%.1f mm".
        arbitrary: When True, display ``format_spec`` literally instead of the
            measured value.
        x, y: Optional position of the dimension text on the page (mm).

    Returns:
        A message naming the created dimension, or the error.
    """
    return add_drawing_dimension_operation(
        get_freecad_connection(),
        doc_name, page_name, view_name, dim_type, references,
        format_spec, arbitrary, x, y,
    )


@tool
def add_drawing_annotation(
    ctx: Context,
    doc_name: str,
    page_name: str,
    text: str | list[str],
    x: float | None = None,
    y: float | None = None,
    text_size: float | None = None,
) -> list[TextContent]:
    """Add note/label annotations to a TechDraw drawing page.

    ``text`` may be a single string or a list of lines. Multi-line text becomes
    one annotation per line, because DXF export keeps only the first line of a
    multi-line annotation. When ``y`` is given for multiple lines they stack
    downwards.

    Args:
        doc_name: The document containing the page.
        page_name: The TechDraw::DrawPage to annotate.
        text: Annotation text — a string or a list of lines.
        x, y: Optional position of the annotation on the page (mm).
        text_size: Optional text height in mm (default 5).

    Returns:
        A message naming the created annotations, or the error.
    """
    return add_drawing_annotation_operation(
        get_freecad_connection(),
        doc_name, page_name, text, x, y, text_size,
    )


@tool
def auto_dimension(
    ctx: Context,
    doc_name: str,
    page_name: str,
    view_name: str,
    overall: bool = True,
    diameters: bool = True,
    centers: bool = True,
) -> list[TextContent]:
    """Dimension a TechDraw view automatically from its projected geometry.

    Plans the dimensions a draughtsman would place by hand and creates them
    on the view: ``diameters`` on every full circle, ``overall`` width and
    height (DistanceX/DistanceY) between the silhouette-extreme vertices and
    ``centers`` centre-to-centre distances between consecutive circles
    (sorted by centre). Each flag disables its group; at least one group is
    usually kept on.

    Every created dimension is verified against the value planned from the
    view geometry (``getRawValue`` vs the projected measurement, scale-aware);
    a dimension whose measured value disagrees is removed instead of being
    published, and appears under ``skipped`` with the reason. Dimensions that
    already exist on the view are skipped too, so repeating the call is
    idempotent. Views whose silhouette extremes are not vertices (curved or
    rounded outlines) skip the overall group rather than under-measure.

    Args:
        doc_name: The document containing the page.
        page_name: The TechDraw::DrawPage holding the view.
        view_name: The TechDraw::DrawViewPart to dimension.
        overall: Dimension the overall width/height (default True).
        diameters: Dimension every full circle (default True).
        centers: Dimension centre-to-centre distances (default True).

    Returns:
        A message listing the created dimensions with their measured values
        and every skipped group with its reason, or the error.
    """
    return auto_dimension_operation(
        get_freecad_connection(),
        doc_name, page_name, view_name, overall, diameters, centers,
    )


@tool
def create_sketch(
    ctx: Context,
    doc_name: str,
    name: str,
    geometry: list[dict[str, Any]],
    constraints: list[dict[str, Any]] | None = None,
    attachment: dict[str, Any] | None = None,
    body_name: str | None = None,
    include_screenshot: bool = True,
    view_name: ViewName = "Isometric",
) -> list[TextContent | ImageContent]:
    """Create a 2D Sketcher sketch from a declarative geometry/constraint spec.

    Each ``geometry`` entry is an object with a ``type``:
    - ``{"type": "line", "start": [x, y], "end": [x, y]}``
    - ``{"type": "circle", "center": [x, y], "radius": r}``
    - ``{"type": "arc", "center": [x, y], "radius": r, "start_angle": a0,
      "end_angle": a1}`` (angles in degrees, counter-clockwise).

    Each ``constraints`` entry binds geometries by index (``geo``/``geo1``/
    ``geo2``, where -1 is the sketch origin) and point position
    (``pos``/``pos1``/``pos2``: 1 start, 2 end, 3 centre):
    - ``coincident`` {geo1, pos1, geo2, pos2}
    - ``horizontal`` / ``vertical`` {geo}
    - ``parallel`` / ``perpendicular`` / ``equal`` {geo1, geo2}
    - ``tangent`` {geo1, geo2} or with {pos1, pos2}
    - ``distance`` / ``distanceX`` / ``distanceY``: {geo, pos1, pos2, value}
      for two points on one geometry, or {geo1, pos1, geo2, pos2, value} for
      points on two geometries
    - ``radius`` / ``diameter`` {geo, value}

    The reply reports the solver status, degrees of freedom and whether the
    sketch is fully constrained. ``attachment`` (optional) maps the sketch onto
    a plane or face: {"object": name, "subelement": "Face1" or "", "map_mode":
    "FlatFace"}. ``body_name`` (optional) places the sketch inside a
    ``PartDesign::Body`` so it can serve as a profile for Pad/Pocket/Revolution.

    Args:
        doc_name: The document to create the sketch in.
        name: Requested sketch name (FreeCAD may sanitise it).
        geometry: Non-empty list of geometry entries (see above).
        constraints: Optional list of constraint entries.
        attachment: Optional attachment spec.
        body_name: Optional PartDesign::Body to place the sketch in.
        include_screenshot: Whether to return a screenshot (default True).
        view_name: Screenshot orientation (default "Isometric").

    Returns:
        A message with the sketch name, counts, DoF and constrained state,
        plus a screenshot.
    """
    return create_sketch_operation(
        get_freecad_connection(),
        state.only_text_feedback,
        doc_name,
        name,
        geometry,
        constraints,
        attachment,
        body_name,
        include_screenshot,
        view_name,
    )


@tool
def create_assembly(
    ctx: Context,
    doc_name: str,
    name: str,
    members: list[str] | None = None,
    include_screenshot: bool = True,
    view_name: ViewName = "Isometric",
) -> list[TextContent | ImageContent]:
    """Create an App::Part assembly container, optionally grouping objects.

    ``members`` names existing objects in the document to move into the
    assembly. Members are resolved before anything is created, so a bad name
    fails without leaving an empty assembly.

    Args:
        doc_name: The document to create the assembly in.
        name: Requested assembly name.
        members: Optional list of existing object names to group.
        include_screenshot: Whether to return a screenshot (default True).
        view_name: Screenshot orientation (default "Isometric").

    Returns:
        A message with the assembly name and member count, plus a screenshot.
    """
    return create_assembly_operation(
        get_freecad_connection(),
        state.only_text_feedback,
        doc_name,
        name,
        members,
        include_screenshot,
        view_name,
    )


@tool
def create_link(
    ctx: Context,
    doc_name: str,
    name: str,
    linked_object: str,
    position: list[float] | None = None,
    rotation: dict[str, Any] | None = None,
    scale: float | None = None,
    include_screenshot: bool = True,
    view_name: ViewName = "Isometric",
) -> list[TextContent | ImageContent]:
    """Create an App::Link placed copy of an existing object.

    The link tracks its source, so editing the source updates the link.
    ``position`` is [x, y, z]; ``rotation`` is {"axis": [x, y, z], "angle":
    <degrees>}; ``scale`` is a uniform positive factor.

    Args:
        doc_name: The document to create the link in.
        name: Requested link name.
        linked_object: Name of the existing object to link.
        position: Optional [x, y, z] placement.
        rotation: Optional {"axis": [x, y, z], "angle": degrees}.
        scale: Optional uniform positive scale factor.
        include_screenshot: Whether to return a screenshot (default True).
        view_name: Screenshot orientation (default "Isometric").

    Returns:
        A message naming the link and its source, plus a screenshot.
    """
    return create_link_operation(
        get_freecad_connection(),
        state.only_text_feedback,
        doc_name,
        name,
        linked_object,
        position,
        rotation,
        scale,
        include_screenshot,
        view_name,
    )


@tool
def set_placement(
    ctx: Context,
    doc_name: str,
    obj_name: str,
    position: list[float] | None = None,
    rotation: dict[str, Any] | None = None,
    include_screenshot: bool = True,
    view_name: ViewName = "Isometric",
) -> list[TextContent | ImageContent]:
    """Set an object's Placement (position and/or rotation).

    At least one of ``position`` ([x, y, z]) or ``rotation`` ({"axis": [x, y,
    z], "angle": <degrees>}) must be given; unspecified parts keep their
    current value, so this can move or turn an object without resetting the
    other. The reply reports the resulting placement.

    Args:
        doc_name: The document containing the object.
        obj_name: The object to reposition.
        position: Optional [x, y, z] target position.
        rotation: Optional {"axis": [x, y, z], "angle": degrees} rotation.
        include_screenshot: Whether to return a screenshot (default True).
        view_name: Screenshot orientation (default "Isometric").

    Returns:
        A message with the new placement, plus a screenshot.
    """
    return set_placement_operation(
        get_freecad_connection(),
        state.only_text_feedback,
        doc_name,
        obj_name,
        position,
        rotation,
        include_screenshot,
        view_name,
    )


@tool
def boolean_operation(
    ctx: Context,
    doc_name: str,
    operation: str,
    objects: list[str],
    name: str | None = None,
    include_screenshot: bool = True,
    view_name: ViewName = "Isometric",
) -> list[TextContent | ImageContent]:
    """Combine, subtract or intersect solids into a new Part object.

    ``operation`` is ``fuse`` (union), ``cut`` (base minus tools) or ``common``
    (intersection). ``objects`` names the inputs: ``fuse``/``common`` combine
    all of them; ``cut`` takes the first as the base and the rest as tools
    (extra tools are fused first, since ``Part::Cut`` is binary). The result is
    a new object; the inputs stay in the document.

    Args:
        doc_name: The document containing the input objects.
        operation: One of "fuse", "cut", "common".
        objects: Object names to combine (at least two).
        name: Optional name for the result object.
        include_screenshot: Whether to return a screenshot (default True).
        view_name: Screenshot orientation (default "Isometric").

    Returns:
        A message with the result object name, plus a screenshot.
    """
    return boolean_operation_operation(
        get_freecad_connection(),
        state.only_text_feedback,
        doc_name,
        operation,
        objects,
        name,
        include_screenshot,
        view_name,
    )


@tool
def fillet(
    ctx: Context,
    doc_name: str,
    object_name: str,
    edges: list[int],
    radius: float,
    radius2: float | None = None,
    name: str | None = None,
    include_screenshot: bool = True,
    view_name: ViewName = "Isometric",
) -> list[TextContent | ImageContent]:
    """Round the given edges of a solid (Part::Fillet).

    ``edges`` are 0-based edge indices of ``object_name`` (positions in its
    ``Shape.Edges``); each must be within range. ``radius`` is the fillet radius
    in model units, ``radius2`` optionally a second radius for a variable
    fillet. Edge references are topological: if the base shape changes later,
    the treated edges may move.

    Args:
        doc_name: The document containing the object.
        object_name: The solid to round.
        edges: 0-based edge indices to round.
        radius: Fillet radius (positive).
        radius2: Optional second radius for a variable fillet.
        name: Optional name for the fillet object.
        include_screenshot: Whether to return a screenshot (default True).
        view_name: Screenshot orientation (default "Isometric").

    Returns:
        A message with the fillet name and edges, plus a screenshot.
    """
    return fillet_operation(
        get_freecad_connection(),
        state.only_text_feedback,
        doc_name,
        object_name,
        edges,
        radius,
        radius2,
        name,
        include_screenshot,
        view_name,
    )


@tool
def chamfer(
    ctx: Context,
    doc_name: str,
    object_name: str,
    edges: list[int],
    distance: float,
    distance2: float | None = None,
    name: str | None = None,
    include_screenshot: bool = True,
    view_name: ViewName = "Isometric",
) -> list[TextContent | ImageContent]:
    """Bevel the given edges of a solid (Part::Chamfer).

    ``edges`` are 0-based edge indices of ``object_name`` (positions in its
    ``Shape.Edges``); each must be within range. ``distance`` is the chamfer
    distance in model units, ``distance2`` optionally a second distance for a
    variable chamfer. Edge references are topological: if the base shape
    changes later, the treated edges may move.

    Args:
        doc_name: The document containing the object.
        object_name: The solid to bevel.
        edges: 0-based edge indices to bevel.
        distance: Chamfer distance (positive).
        distance2: Optional second distance for a variable chamfer.
        name: Optional name for the chamfer object.
        include_screenshot: Whether to return a screenshot (default True).
        view_name: Screenshot orientation (default "Isometric").

    Returns:
        A message with the chamfer name and edges, plus a screenshot.
    """
    return chamfer_operation(
        get_freecad_connection(),
        state.only_text_feedback,
        doc_name,
        object_name,
        edges,
        distance,
        distance2,
        name,
        include_screenshot,
        view_name,
    )


@tool
def add_drawing_section(
    ctx: Context,
    doc_name: str,
    page_name: str,
    base_view_name: str,
    direction: dict[str, Any] | list[float],
    origin: dict[str, Any] | list[float],
    symbol: str | None = None,
    section_direction: str | None = None,
    x: float | None = None,
    y: float | None = None,
    scale: float | None = None,
) -> list[TextContent]:
    """Add a TechDraw section view cut from an existing DrawViewPart.

    ``direction`` is the cutting-plane normal and ``origin`` a point on the
    plane; both are 3D vectors as {"x","y","z"} or [x, y, z]. For a clean
    section the normal must not be parallel to the base view's XDirection.
    ``section_direction`` optionally picks the section-arrow enum
    (Right/Left/Up/Down/Aligned). The section renders on the page and in
    DXF/SVG/PDF export.

    Args:
        doc_name: The document containing the page and view.
        page_name: The TechDraw page to add the section to.
        base_view_name: The DrawViewPart to section.
        direction: Cutting-plane normal (3D vector).
        origin: Point on the cutting plane (3D vector).
        symbol: Optional section symbol/label (e.g. "A").
        section_direction: Optional enum: Right, Left, Up, Down, Aligned.
        x: Optional X position on the page.
        y: Optional Y position on the page.
        scale: Optional positive scale (custom).

    Returns:
        A message with the section view name.
    """
    return add_drawing_section_operation(
        get_freecad_connection(),
        doc_name,
        page_name,
        base_view_name,
        direction,
        origin,
        symbol,
        section_direction,
        x,
        y,
        scale,
    )


@tool
def add_drawing_bom(
    ctx: Context,
    doc_name: str,
    page_name: str,
    items: list[dict[str, Any]] | None = None,
    x: float | None = None,
    y: float | None = None,
    sheet_name: str | None = None,
) -> list[TextContent]:
    """Add a bill-of-materials table to a drawing page.

    A spreadsheet is filled with the rows and shown through a
    DrawViewSpreadsheet on the page. ``items`` is a list of row objects with
    optional ``position``/``name``/``quantity``/``volume`` keys; when omitted,
    rows are collected from the document's solid objects (grouped by label,
    with quantities and summed volumes). The spreadsheet lives on the FreeCAD
    host, like every other drawing object.

    Args:
        doc_name: The document containing the page.
        page_name: The TechDraw page to add the BOM to.
        items: Optional explicit rows; omit to auto-collect from the document.
        x: Optional X position on the page.
        y: Optional Y position on the page.
        sheet_name: Optional name for the backing spreadsheet.

    Returns:
        A message with the BOM view name, row count and sheet name.
    """
    return add_drawing_bom_operation(
        get_freecad_connection(),
        doc_name,
        page_name,
        items,
        x,
        y,
        sheet_name,
    )


@tool
def create_body(
    ctx: Context,
    doc_name: str,
    name: str,
    include_screenshot: bool = True,
    view_name: ViewName = "Isometric",
) -> list[TextContent | ImageContent]:
    """Create an empty Part Design body in the document.

    A PartDesign::Body is the container for sketch-based solid features
    (pads, pockets, revolutions). Profiles for those features are sketches
    created with create_sketch(..., body_name=...).

    Args:
        doc_name: The document to create the body in.
        name: Requested body name (FreeCAD may sanitise it).
        include_screenshot: Whether to return a screenshot (default True).
        view_name: Screenshot orientation (default "Isometric").

    Returns:
        A message with the body name, plus a screenshot.
    """
    return create_body_operation(
        get_freecad_connection(),
        state.only_text_feedback,
        doc_name,
        name,
        include_screenshot,
        view_name,
    )


@tool
def create_pad(
    ctx: Context,
    doc_name: str,
    body_name: str,
    profile: str,
    length: float,
    reversed: bool = False,
    midplane: bool = False,
    name: str | None = None,
    include_screenshot: bool = True,
    view_name: ViewName = "Isometric",
) -> list[TextContent | ImageContent]:
    """Extrude a body profile sketch into a solid pad.

    ``profile`` is a Sketcher sketch inside ``body_name`` (created with
    create_sketch(..., body_name=...)); ``length`` is the extrusion height.
    ``reversed`` flips the direction, ``midplane`` extrudes symmetrically
    around the profile plane. The pad chains onto the body automatically.

    Args:
        doc_name: The document containing the body and sketch.
        body_name: The PartDesign::Body receiving the pad.
        profile: Name of the profile sketch inside the body.
        length: Extrusion height (positive).
        reversed: Extrude in the opposite direction (default False).
        midplane: Extrude symmetrically around the sketch plane (default False).
        name: Optional name for the pad feature.
        include_screenshot: Whether to return a screenshot (default True).
        view_name: Screenshot orientation (default "Isometric").

    Returns:
        A message with the pad name, plus a screenshot.
    """
    return create_pad_operation(
        get_freecad_connection(),
        state.only_text_feedback,
        doc_name,
        body_name,
        profile,
        length,
        reversed,
        midplane,
        name,
        include_screenshot,
        view_name,
    )


@tool
def create_pocket(
    ctx: Context,
    doc_name: str,
    body_name: str,
    profile: str,
    length: float,
    reversed: bool = False,
    midplane: bool = False,
    name: str | None = None,
    include_screenshot: bool = True,
    view_name: ViewName = "Isometric",
) -> list[TextContent | ImageContent]:
    """Cut a body profile sketch out of the existing solid.

    ``profile`` is a Sketcher sketch inside ``body_name``; ``length`` is the
    cut depth. ``reversed``/``midplane`` choose the cutting direction: with the
    sketch on the profile plane, ``reversed=True`` cuts into the material
    (``reversed=False`` may cut into empty space and change nothing).

    Args:
        doc_name: The document containing the body and sketch.
        body_name: The PartDesign::Body receiving the pocket.
        profile: Name of the profile sketch inside the body.
        length: Cut depth (positive).
        reversed: Cut in the opposite direction (default False).
        midplane: Cut symmetrically around the sketch plane (default False).
        name: Optional name for the pocket feature.
        include_screenshot: Whether to return a screenshot (default True).
        view_name: Screenshot orientation (default "Isometric").

    Returns:
        A message with the pocket name, plus a screenshot.
    """
    return create_pocket_operation(
        get_freecad_connection(),
        state.only_text_feedback,
        doc_name,
        body_name,
        profile,
        length,
        reversed,
        midplane,
        name,
        include_screenshot,
        view_name,
    )


@tool
def create_revolution(
    ctx: Context,
    doc_name: str,
    body_name: str,
    profile: str,
    axis_name: str = "V_Axis",
    angle: float = 360.0,
    reversed: bool = False,
    midplane: bool = False,
    name: str | None = None,
    include_screenshot: bool = True,
    view_name: ViewName = "Isometric",
) -> list[TextContent | ImageContent]:
    """Revolve a body profile sketch around a sketch axis into a solid.

    ``axis_name`` picks the revolution axis -- one of "V_Axis" (vertical),
    "H_Axis" (horizontal) or "N_Axis" (normal), defaulting to "V_Axis";
    ``angle`` is the sweep in degrees, in (0, 360]. The profile sketch must
    sit off the axis and in a plane that contains it (for a torus, rotate the
    sketch so its plane holds the axis).

    Args:
        doc_name: The document containing the body and sketch.
        body_name: The PartDesign::Body receiving the revolution.
        profile: Name of the profile sketch inside the body.
        axis_name: Revolution axis: "V_Axis", "H_Axis" or "N_Axis".
        angle: Sweep angle in degrees (default 360).
        reversed: Revolve in the opposite direction (default False).
        midplane: Revolve symmetrically around the sketch plane (default False).
        name: Optional name for the revolution feature.
        include_screenshot: Whether to return a screenshot (default True).
        view_name: Screenshot orientation (default "Isometric").

    Returns:
        A message with the revolution name, plus a screenshot.
    """
    return create_revolution_operation(
        get_freecad_connection(),
        state.only_text_feedback,
        doc_name,
        body_name,
        profile,
        axis_name,
        angle,
        reversed,
        midplane,
        name,
        include_screenshot,
        view_name,
    )


@tool
def create_pattern(
    ctx: Context,
    doc_name: str,
    body_name: str,
    pattern_type: Literal["linear", "polar"],
    originals: list[str],
    direction: dict[str, Any] | None = None,
    axis: dict[str, Any] | None = None,
    length: float | None = None,
    angle: float | None = None,
    occurrences: int = 2,
    reversed: bool = False,
    name: str | None = None,
    include_screenshot: bool = True,
    view_name: ViewName = "Isometric",
) -> list[TextContent | ImageContent]:
    """Repeat body features as a linear or polar pattern.

    ``originals`` names the existing features inside ``body_name`` to repeat
    (e.g. a boss or a hole). A linear pattern needs ``direction`` -- a
    ``{"object": sketch, "subelement": "H_Axis"/"V_Axis"/"EdgeN"}`` reference --
    and a positive ``length`` (total span; spacing is ``length /
    (occurrences - 1)``). A polar pattern needs ``axis`` -- a
    ``{"object": ..., "subelement": ...}`` reference, e.g. a sketch ``N_Axis`` --
    and an ``angle`` in (0, 360]. ``occurrences`` is the total count (>= 2,
    including the original). The pattern is chained into the body from its
    current Tip; features that sit on the base solid keep it a single solid.

    Args:
        doc_name: The document containing the body.
        body_name: The PartDesign::Body that owns the pattern.
        pattern_type: "linear" or "polar".
        originals: Feature names inside the body to repeat.
        direction: Linear only -- {"object", "subelement"} direction reference.
        axis: Polar only -- {"object", "subelement"} rotation axis reference.
        length: Linear only -- total span (positive).
        angle: Polar only -- sweep angle in degrees, in (0, 360].
        occurrences: Total count, including the original (>= 2).
        reversed: Reverse the pattern direction (default False).
        name: Optional name for the pattern feature.
        include_screenshot: Whether to return a screenshot (default True).
        view_name: Screenshot orientation (default "Isometric").

    Returns:
        A message with the pattern name, plus a screenshot.
    """
    return create_pattern_operation(
        get_freecad_connection(),
        state.only_text_feedback,
        doc_name,
        body_name,
        pattern_type,
        originals,
        direction,
        axis,
        length,
        angle,
        occurrences,
        reversed,
        name,
        include_screenshot,
        view_name,
    )


@tool
def measure_distance(
    ctx: Context,
    doc_name: str,
    object1: str,
    object2: str,
) -> list[TextContent]:
    """Minimum distance between two object shapes.

    Read-only; reports the distance plus the closest point pairs (a planar
    gap can yield several pairs).

    Args:
        doc_name: The document containing both objects.
        object1: First object name.
        object2: Second object name.

    Returns:
        A message with the distance and closest points.
    """
    return measure_distance_operation(
        get_freecad_connection(),
        doc_name,
        object1,
        object2,
    )


@tool
def measure_angle(
    ctx: Context,
    doc_name: str,
    object1: str,
    object2: str,
    sub1: str | None = None,
    sub2: str | None = None,
) -> list[TextContent]:
    """Angle in degrees between two objects via face normals or edge tangents.

    By default the angle is between the normals of each object's first face.
    Pass ``sub1``/``sub2`` (e.g. "Face2" or "Edge3", 0-based) to measure a
    specific sub-element instead: faces contribute their normal, edges their
    tangent. Read-only.

    Args:
        doc_name: The document containing both objects.
        object1: First object name.
        object2: Second object name.
        sub1: Optional sub-element of the first object (0-based "FaceN"/"EdgeN").
        sub2: Optional sub-element of the second object.

    Returns:
        A message with the angle in degrees and the references used.
    """
    return measure_angle_operation(
        get_freecad_connection(),
        doc_name,
        object1,
        object2,
        sub1,
        sub2,
    )


@tool
def list_documents(ctx: Context) -> list[TextContent]:
    """Get the list of open documents in FreeCAD.

    Returns:
        A list of document names.
    """
    return list_documents_operation(get_freecad_connection())


@tool
def get_rpc_status(ctx: Context) -> list[TextContent]:
    """Get RPC and FreeCAD GUI-dispatch health.

    This tool does not use FreeCAD's GUI thread, so it remains available after
    a GUI operation times out. A ``stuck`` state identifies the operation that
    is still running and indicates that FreeCAD may need to be restarted.
    ``version_check`` is "ok" or says whether the addon or the server needs
    updating.
    """
    return get_rpc_status_operation(get_freecad_connection())


@tool
def run_fem_analysis(
    ctx: Context,
    doc_name: str,
    analysis_name: str,
    timeout: FemTimeout = 600,
    include_screenshot: bool = True,
    view_name: ViewName = "Isometric",
) -> list[TextContent | ImageContent]:
    """Run the CalculiX solver on an existing Fem::FemAnalysis container and return summary results.

    Prerequisites in the document, all created with `create_object`:
    - A Part-derived solid (e.g. Part::Box, PartDesign::Body) acting as the geometry.
    - A Fem::AnalysisPython container.
    - A material: type "Fem::MaterialCommon" with analysis_name set (built with
      ObjectsFem.makeMaterialSolid) and its Material given as a dict with units,
      e.g. {"Name": "Steel", "YoungsModulus": "210 GPa", "PoissonRatio": "0.3",
      "Density": "7900 kg/m^3"}. A dict read from the material library can
      come back empty; give the values.
    - A mesh: type "Fem::FemMeshGmsh" with analysis_name, Shape (the geometry)
      and CharacteristicLengthMax / CharacteristicLengthMin; it is generated
      when created. A section needs several elements across its thickness,
      or bending stress comes out far too low.
    - At least one Fem::ConstraintFixed and one Fem::ConstraintForce (or
      ConstraintPressure) whose References are faces of the geometry.
    - Set Force with its unit, e.g. "1000 N": create_object/edit_object reject
      unitless values. In existing documents and execute_code, a plain number
      uses millinewtons, so Force = 1000 applies 1 N. The force acts along the
      normal of the loaded face unless Direction links an edge or face;
      Reversed flips it.

    A SolverCcxTools is auto-created if the analysis has none. The reply
    lists mechanical loads captured in the same GUI operation as the solve
    (in N and MPa, with faces and direction). A failed load read stops the solve.
    Direction can be set to {"object_name": "Beam", "edge": "Edge1"}.

    The solver runs synchronously on the FreeCAD GUI thread. Other document
    operations queue behind it; get_rpc_status and get_async_status remain available.

    Returns max von Mises stress (MPa), max/min displacement (mm), node count,
    and the working directory CalculiX wrote to. On failure, returns the
    prerequisite-check or solver error along with the working directory for
    triage.

    Args:
        doc_name: Name of the FreeCAD document.
        analysis_name: Name of the Fem::AnalysisPython object.
        timeout: Seconds to wait for the solver (default 600).
        include_screenshot: Whether to return a screenshot of the model (default True).
            Set to False to save tokens when only the numeric results are needed.
        view_name: The view orientation of the returned screenshot (default "Isometric").
    """
    return run_fem_analysis_operation(
        get_freecad_connection(),
        state.only_text_feedback,
        doc_name,
        analysis_name,
        timeout,
        include_screenshot,
        view_name,
    )


@tool
def fem_mesh(
    ctx: Context,
    doc_name: str,
    target_object: str,
    mesh_name: str = "FemMeshGmsh",
    element_size: float | None = None,
    order: Literal["1st", "2nd"] = "1st",
    analysis_name: str | None = None,
    include_screenshot: bool = True,
    view_name: ViewName = "Isometric",
) -> list[TextContent | ImageContent]:
    """Generate a Gmsh FEM mesh of a solid and store it as Fem::FemMeshGmsh.

    The target object provides the geometry (its Shape is meshed as-is); a
    PartDesign Body, a Part solid or a boolean result all work. ``element_size``
    sets the maximum characteristic element length in millimetres; leaving it
    null keeps Gmsh's automatic sizing. ``order`` selects first- or second-order
    elements. When ``analysis_name`` names a Fem::FemAnalysis container, the
    finished mesh joins that analysis, ready for ``run_fem_analysis``; the
    solver additionally needs a material and at least one constraint in the
    analysis.

    The FreeCAD machine must have the Gmsh binary installed (FEM preferences or
    PATH); a missing binary fails with Gmsh's own diagnostics. Meshing runs
    synchronously on the FreeCAD GUI thread.

    Args:
        doc_name: Name of the FreeCAD document.
        target_object: Object whose shape is meshed.
        mesh_name: Name for the Fem::FemMeshGmsh object.
        element_size: Maximum characteristic element length in mm; null keeps automatic sizing.
        order: Element order, "1st" or "2nd".
        analysis_name: Optional Fem::FemAnalysis container to join the mesh to.
        include_screenshot: Whether to return a screenshot of the model (default True).
            Set to False to save tokens when only the numeric results are needed.
        view_name: The view orientation of the returned screenshot (default "Isometric").
    """
    return fem_mesh_operation(
        get_freecad_connection(),
        state.only_text_feedback,
        doc_name,
        target_object,
        mesh_name,
        element_size,
        order,
        analysis_name,
        include_screenshot,
        view_name,
    )


@tool
def fem_results(
    ctx: Context,
    doc_name: str,
    analysis_name: str,
    yield_strength: float | None = None,
    csv_path: str | None = None,
) -> list[TextContent]:
    """Analyse the results of a solved FEM analysis (read-only).

    Reads the mechanical result object of ``analysis_name`` (von Mises stress,
    displacement lengths, principal stresses) and reports statistics: max/min/
    mean and the p50/p90/p99 percentiles of the von Mises stress, the node and
    its position at the maximum stress, displacement statistics and the safety
    factor against ``yield_strength`` (MPa) when given. ``csv_path`` optionally
    exports the per-node table (node id, von Mises MPa, displacement mm) on
    the FreeCAD machine. Run ``run_fem_analysis`` first; the analysis itself
    is not modified.

    Args:
        doc_name: Name of the FreeCAD document with the analysis.
        analysis_name: Name of the solved Fem::FemAnalysis container.
        yield_strength: Material yield strength in MPa; when given, the safety factor is reported.
        csv_path: Optional path for the per-node CSV export.
    """
    return fem_results_operation(
        get_freecad_connection(),
        doc_name,
        analysis_name,
        yield_strength,
        csv_path,
    )


@tool
def export_dxf(
    ctx: Context,
    doc_name: str,
    object_names: list[str],
    path: str | None = None,
) -> list[TextContent]:
    """Export document objects to a DXF file on the FreeCAD machine.

    Accepts Draft geometry and Part shapes (wires and edges become DXF
    entities); groups contribute their contents. ``path`` follows the usual
    rules: absolute, document-relative, or omitted for a temporary file whose
    path is reported back. Read-only for the document.

    Args:
        doc_name: Name of the FreeCAD document.
        object_names: Objects to export (at least one).
        path: Output DXF file path; None writes a temporary file.
    """
    return export_dxf_operation(get_freecad_connection(), doc_name, object_names, path)


@tool
def check_interference(
    ctx: Context,
    doc_name: str,
    object_names: list[str],
) -> list[TextContent]:
    """Report overlapping object pairs with shared volume and minimum distance.

    Compares every pair of the named objects (at least two) and returns only
    the pairs whose shapes actually overlap, each with its common volume and
    the closest distance between them. Read-only.

    Args:
        doc_name: Name of the FreeCAD document.
        object_names: Objects to compare (at least two).
    """
    return check_interference_operation(get_freecad_connection(), doc_name, object_names)


@tool
def export_bom(
    ctx: Context,
    doc_name: str,
    path: str | None = None,
) -> list[TextContent]:
    """Collect the document's solids into a bill of materials and write a CSV.

    Solid-bearing objects are grouped by label with their volumes summed (the
    same automatic collection as the drawing BOM). ``path`` follows the usual
    rules: absolute, document-relative, or omitted for a temporary file whose
    path is reported back. Read-only for the document.

    Args:
        doc_name: Name of the FreeCAD document.
        path: Output CSV file path; None writes a temporary file.
    """
    return export_bom_operation(get_freecad_connection(), doc_name, path)


@tool
def inspect_model(
    ctx: Context,
    doc_name: str,
) -> list[TextContent]:
    """Read-only model report: objects, volumes, bounding boxes, interference.

    Lists every object with its type and, for shapes, the volume, bounding box
    and validity flag; runs the pairwise interference check over the document's
    solids; and reports the drawing pages and FEM analyses the document
    contains. The document is not modified.

    Args:
        doc_name: Name of the FreeCAD document.
    """
    return inspect_model_operation(get_freecad_connection(), doc_name)


@tool
def get_undo_state(
    ctx: Context,
    doc_name: str,
) -> list[TextContent]:
    """Report a document's undo/redo capacity and its most recent entries.

    FreeCAD records undo history per transaction, so one entry can cover
    several objects. Returns how many steps are available in each direction,
    the newest labels (most recent first), whether the document records undo
    at all (``UndoMode``), and whether a transaction is still open.

    Args:
        doc_name: Name of the FreeCAD document.
    """
    return get_undo_state_operation(get_freecad_connection(), doc_name)


@tool
def undo(
    ctx: Context,
    doc_name: str,
    steps: int = 1,
) -> list[TextContent]:
    """Undo committed changes in a document, back towards an earlier state.

    Walks FreeCAD's undo history, one recorded transaction per step, and
    recomputes afterwards. Use ``get_undo_state`` first to see what is
    available. Changes still inside an open transaction are not touched -- that
    is ``execute_code``'s ``rollback`` territory -- and a document with
    ``UndoMode`` off records nothing to revert.

    This is a mutation: it moves the document, and FreeCAD's undo does not
    cover every operation (object type changes and some document-level
    settings are not recorded), so verify the result rather than assuming it.

    Args:
        doc_name: Name of the FreeCAD document.
        steps: How many recorded steps to undo (1-50, default 1).
    """
    return undo_operation(get_freecad_connection(), doc_name, steps)


@tool
def redo(
    ctx: Context,
    doc_name: str,
    steps: int = 1,
) -> list[TextContent]:
    """Redo changes that were undone, forward again.

    The inverse of ``undo``: re-applies steps from the redo history and
    recomputes afterwards.

    Args:
        doc_name: Name of the FreeCAD document.
        steps: How many recorded steps to redo (1-50, default 1).
    """
    return redo_operation(get_freecad_connection(), doc_name, steps)


@tool
def create_design_table(
    ctx: Context,
    doc_name: str,
    name: str,
    parameters: dict[str, Any],
) -> list[TextContent]:
    """Create a parametric design table: named parameters driving geometry.

    Lays out ``parameters`` as a Spreadsheet::Sheet -- each name in column A,
    its value in column B with that name as a spreadsheet alias -- so a bound
    expression references it as ``<name>.<alias>`` (e.g. ``DesignTable.length``).
    Names and aliases must be plain identifiers. The sheet is built in one
    transaction; a failure leaves no partial sheet. Pair it with
    ``bind_expressions`` to drive object properties, ``set_spreadsheet`` to
    change values and ``regenerate`` to refresh the model.

    Args:
        doc_name: Name of the FreeCAD document.
        name: Spreadsheet name (a plain identifier, e.g. "DesignTable").
        parameters: {alias: value} pairs; values are numbers or strings.
    """
    return create_design_table_operation(get_freecad_connection(), doc_name, name, parameters)


@tool
def bind_expressions(
    ctx: Context,
    doc_name: str,
    bindings: list[dict[str, Any]],
) -> list[TextContent]:
    """Bind object properties to FreeCAD expressions, atomically.

    Each binding is ``{"object": name, "property": path, "expression": expr}``;
    an empty expression clears the binding. This is the transactional batch
    form of ``set_expression``: every object is resolved before anything is
    applied, and any failure aborts the whole batch, so the document is never
    left half-bound. Typical use points properties at design-table parameters
    (``DesignTable.length``).

    Args:
        doc_name: Name of the FreeCAD document.
        bindings: List of {"object", "property", "expression"} objects.
    """
    return bind_expressions_operation(get_freecad_connection(), doc_name, bindings)


@tool
def regenerate(
    ctx: Context,
    doc_name: str,
) -> list[TextContent]:
    """Recompute the document so spreadsheet-driven geometry refreshes.

    FreeCAD only refreshes expression-bound geometry on a *document* recompute;
    recomputing the spreadsheet alone leaves dependent objects stale. Call this
    after changing design-table values (or after an external edit) to settle the
    model. A result of 0 means the document was already up to date.

    Args:
        doc_name: Name of the FreeCAD document.
    """
    return regenerate_operation(get_freecad_connection(), doc_name)


@tool
def diff_design(
    ctx: Context,
    doc_name: str,
    changes: dict[str, Any],
    table: str | None = None,
    objects: list[str] | None = None,
) -> list[TextContent]:
    """Preview a design-table change and report the geometric deltas.

    Applies ``changes`` (parameter alias -> new value) to the design table,
    recomputes, measures the named objects, then restores the original values
    and recomputes again -- the document is left exactly as it was. Reports per
    object the volume before/after/delta, bounding box, whether the placement
    moved, and validity. ``table`` defaults to the document's only spreadsheet;
    ``objects`` defaults to every object with a shape.

    FreeCAD clamps some values (a negative length will not shrink a box below
    zero), so the report describes the geometry that actually resulted.

    Args:
        doc_name: Name of the FreeCAD document.
        changes: {alias: value} parameter changes to preview.
        table: Spreadsheet name (default: the document's only spreadsheet).
        objects: Object names to measure (default: every object with a shape).
    """
    return diff_design_operation(get_freecad_connection(), doc_name, changes, table, objects)


@tool
def parameter_study(
    ctx: Context,
    doc_name: str,
    mode: Literal["variants", "sweep"],
    table: str | None = None,
    variants: list[dict[str, Any]] | None = None,
    parameter: str | None = None,
    values: list[Any] | None = None,
    objects: list[str] | None = None,
) -> list[TextContent]:
    """Run design-table experiments and report the geometric sensitivity.

    ``variants`` mode studies a list of named parameter changes -- each
    ``{"name": ..., "changes": {alias: value}}`` -- and ``sweep`` mode
    varies a single ``parameter`` over ``values``. Every experiment is
    independent: all cells the study touches are reset to their baseline
    before an experiment applies its own changes, so values never leak
    between experiments. The table is restored exactly once at the end, so
    a long sweep pays one restore instead of one per experiment. Per object
    each experiment reports the volume before/after/delta, whether anything
    changed and the validity of the resulting geometry; a failing experiment
    is recorded in its entry and does not abort the study. ``table``
    defaults to the document's only spreadsheet; ``objects`` defaults to
    every object with a shape.

    Args:
        doc_name: Name of the FreeCAD document.
        mode: "variants" for named parameter changes, "sweep" to vary one
            parameter over a list of values.
        table: Spreadsheet name (default: the document's only spreadsheet).
        variants: mode="variants": list of {name?, changes} objects.
        parameter: mode="sweep": parameter alias to vary.
        values: mode="sweep": values to vary the parameter over.
        objects: Object names to measure (default: every object with a shape).
    """
    return parameter_study_operation(get_freecad_connection(), doc_name, mode,
                                     table, variants, parameter, values, objects)


@tool
def diff_models(
    ctx: Context,
    doc_name: str,
    other_doc: str | None = None,
    file_path: str | None = None,
    objects: list[str] | None = None,
) -> list[TextContent]:
    """Compare the document against another state and report what changed.

    Compares ``doc_name`` against a second open document (``other_doc``) or
    an FCStd file on the FreeCAD machine (``file_path``) -- exactly one of
    the two. The reference side is the "before" state: every common object is
    reported with volume/bounding-box/placement deltas and validity, plus
    added/removed objects; an added object whose geometry and type exactly
    match a removed one is reported as a rename instead. Both documents are
    recomputed first so measurements reflect current parameters; neither is
    otherwise modified. ``objects`` optionally limits the comparison to named
    objects. Loading a file is refused in restricted mode.

    Args:
        doc_name: Name of the current (after) FreeCAD document.
        other_doc: Name of the reference (before) open document.
        file_path: Path to an FCStd file to load as the reference.
        objects: Object names to compare (default: every object).
    """
    return diff_models_operation(get_freecad_connection(), doc_name, other_doc, file_path, objects)


@tool
def validate_drawing(
    ctx: Context,
    doc_name: str,
    page: str | None = None,
) -> list[TextContent]:
    """Run read-only design-rule checks over a drawing page or every page.

    Reports the issues a draughtsman would catch by eye: views falling
    outside the page, overlapping view footprints, views whose source object
    was deleted, dimensions that no longer resolve or measure, title-block
    fields left empty, and BOM tables that no longer match the document's
    solids. ``page`` optionally names one drawing page; every page is checked
    when omitted. The document is recomputed first so pending changes settle;
    nothing is modified.

    Args:
        doc_name: Name of the FreeCAD document.
        page: Drawing page name (default: every page).
    """
    return validate_drawing_operation(get_freecad_connection(), doc_name, page)


@tool
def check_mesh(
    ctx: Context,
    doc_name: str,
    mesh: str | None = None,
) -> list[TextContent]:
    """Report the health of the document's meshes (read-only).

    For every Mesh::Feature object (or the one named by ``mesh``) the report
    covers solidity, non-manifold facets, self-intersections, connected
    components, volume and bounding box. A mesh is healthy when it is solid
    (no holes), has no non-manifold facets and no self-intersections; several
    connected components are reported but are not a defect. The document is
    recomputed first so pending changes settle; nothing is modified.

    Args:
        doc_name: Name of the FreeCAD document.
        mesh: Mesh object name (default: every mesh in the document).
    """
    return check_mesh_operation(get_freecad_connection(), doc_name, mesh)


@tool
def repair_mesh(
    ctx: Context,
    doc_name: str,
    mesh: str | None = None,
    max_hole_edges: int = 1000,
) -> list[TextContent]:
    """Conservatively repair the document's meshes in one transaction.

    Structural cleanup (duplicate points/facets, invalid indices,
    degenerations) always runs and is a no-op on healthy meshes;
    non-manifold facets are removed when present, and holes with at most
    ``max_hole_edges`` boundary edges are filled when the mesh is open.
    Self-intersections are reported, not repaired -- FreeCAD's fix
    deletes every facet involved, which destroys overlapping bodies. The
    report carries before/after statistics per object, and the whole repair
    is one undoable transaction.

    Args:
        doc_name: Name of the FreeCAD document.
        mesh: Mesh object name (default: every mesh in the document).
        max_hole_edges: Maximum boundary edges a hole may have to be filled.
    """
    return repair_mesh_operation(get_freecad_connection(), doc_name, mesh,
                                 max_hole_edges)


@tool
def heal_shape(
    ctx: Context,
    doc_name: str,
    shape: str | None = None,
) -> list[TextContent]:
    """Diagnose and guarded-repair the document's static shapes.

    Every ``Part::Feature`` shape (or the one named by ``shape``) is
    diagnosed: validity, closedness, topology counts, volume and area. An
    invalid shape is offered OCCT's ``fix`` on a copy, and the repair is
    accepted only when it keeps the geometry -- faces, area and volume --
    and rejected otherwise, in which case the original shape is kept and
    the report says so. Parametric features (``Part::Box``, booleans, ...)
    are not healed because their shapes regenerate from parameters on
    recompute. Each object's entry carries before/after statistics and the
    applied and rejected steps; the whole pass is one transaction.

    Args:
        doc_name: Name of the FreeCAD document.
        shape: Shape object name (default: every static shape).
    """
    return heal_shape_operation(get_freecad_connection(), doc_name, shape)


@tool
def audit_model(
    ctx: Context,
    doc_name: str,
) -> list[TextContent]:
    """Run every read-only validator over the document in one pass.

    Aggregates shape diagnosis (validity, closedness, topology -- no
    repair), mesh health (solidity, non-manifold facets,
    self-intersections), drawing design rules, pairwise body interference
    and a model overview into a single severity report. Findings are
    ``error`` (the model is untrustworthy: invalid shapes,
    self-intersecting meshes, interfering bodies), ``warning``
    (suspicious but legitimate: open meshes and shells, drawing layout
    problems) or ``info`` (empty title-block fields). The verdict is
    ``pass``, ``warn`` or ``fail``; a failing sub-check is reported
    instead of aborting the audit. Nothing is modified.

    Args:
        doc_name: Name of the FreeCAD document.
    """
    return audit_model_operation(get_freecad_connection(), doc_name)


@tool
def check_printability(
    ctx: Context,
    doc_name: str,
    object_names: list[str] | None = None,
    overhang_angle: float = 45.0,
    min_wall_thickness: float = 0.0,
    max_thickness_samples: int = 120,
) -> list[TextContent]:
    """Assess whether the document's solids are ready for 3D printing.

    Every selected object (at most 20; default: every object with a shape or
    mesh) is tessellated -- or its existing mesh is used -- and reported on:
    mesh health (solidity, non-manifold facets, self-intersections), the bed
    contact area, the downward overhang area beyond ``overhang_angle``
    degrees from vertical (facets resting on the plate are excluded), and
    the sampled wall thickness (min/median/max) by inward ray marching from
    facet centroids. The verdict is ``fail`` for broken meshes or walls
    under ``min_wall_thickness``, ``warn`` for overhangs, parts with no bed
    contact or multiple components, and ``pass`` otherwise. The document is
    only recomputed, never modified.

    Args:
        doc_name: Name of the FreeCAD document.
        object_names: Objects to check (default: every geometry object).
        overhang_angle: Overhang threshold in degrees from vertical (0-90).
        min_wall_thickness: Minimum wall thickness in mm; 0 disables the check.
        max_thickness_samples: Ray-cast samples per object (costs ~9 ms each).
    """
    return check_printability_operation(
        get_freecad_connection(), doc_name, object_names, overhang_angle,
        min_wall_thickness, max_thickness_samples,
    )


@tool
def slice_model(
    ctx: Context,
    doc_name: str,
    object_name: str,
    height: float,
    fmt: str = "dxf",
    path: str | None = None,
) -> list[TextContent]:
    """Cut one solid with a horizontal plane and export the cross-section.

    ``Part.Shape.slice`` returns the exact section wires at ``height`` (not
    a tessellation); they are written as DXF (R12 LINE entities on a SLICE
    layer) or SVG (polylines, y-axis flipped for screen coordinates). Nested
    wires are resolved with even-odd containment, so the reported area
    subtracts holes from the outline. ``path`` follows the usual rules:
    absolute, document-relative, or omitted for a temporary file whose path
    is reported back. The document is not modified; the file is written on
    the machine running FreeCAD.

    Args:
        doc_name: Name of the FreeCAD document.
        object_name: Object with a Shape to cut.
        height: Z height of the cutting plane in mm.
        fmt: Output format, "dxf" or "svg".
        path: Output file path; None writes a temporary file.
    """
    return slice_model_operation(
        get_freecad_connection(), doc_name, object_name, height, fmt, path,
    )


@tool
def create_joint(
    ctx: Context,
    doc_name: str,
    name: str,
    joint_type: Literal["Fixed", "Revolute", "Cylindrical", "Slider", "Ball", "Distance",
                        "Parallel", "Perpendicular", "Angle", "RackPinion", "Screw", "Gears", "Belt"],
    reference1: dict[str, Any],
    reference2: dict[str, Any],
    assembly_name: str | None = None,
    include_screenshot: bool = True,
    view_name: ViewName = "Isometric",
) -> list[TextContent | ImageContent]:
    """Create an assembly joint between two object references.

    Works with FreeCAD 1.1's Assembly workbench (Assembly::AssemblyObject,
    create one first with create_object). ``assembly_name`` defaults to the
    document's only assembly. Each reference locates the joint coordinate
    system on an object: ``{"object": "Box1", "element": "Face1",
    "vertex": "Vertex1"}`` -- the element is a face or edge and the vertex
    picks the attachment point on it; both names must resolve inside the
    assembly. Creating the joint pre-solves the two parts so the coordinate
    systems meet; call solve_assembly for the full constraint solve (ground
    a component first with ground_component for predictable movement).

    The tool needs the FreeCAD GUI (RPC running inside FreeCAD).

    Args:
        doc_name: Name of the FreeCAD document.
        name: Name for the joint object.
        joint_type: The joint type (Fixed, Revolute, Cylindrical, Slider, Ball, Distance, Parallel, Perpendicular, Angle, RackPinion, Screw, Gears, Belt).
        reference1: First joint connector: {"object", "element", "vertex"}.
        reference2: Second joint connector: {"object", "element", "vertex"}.
        assembly_name: Assembly to join; defaults to the document's only assembly.
        include_screenshot: Whether to return a screenshot of the model (default True).
            Set to False to save tokens when visual feedback is not needed.
        view_name: The view orientation of the returned screenshot (default "Isometric").
    """
    return create_joint_operation(
        get_freecad_connection(),
        state.only_text_feedback,
        doc_name,
        name,
        joint_type,
        reference1,
        reference2,
        assembly_name,
        include_screenshot,
        view_name,
    )


@tool
def auto_mate(
    ctx: Context,
    doc_name: str,
    reference1: dict[str, Any],
    reference2: dict[str, Any],
    joint_type: str | None = None,
    name: str | None = None,
    assembly_name: str | None = None,
    include_screenshot: bool = True,
    view_name: ViewName = "Isometric",
) -> list[TextContent | ImageContent]:
    """Auto-assemble two parts: infer the joint type from element geometry, create it and solve.

    Works with FreeCAD 1.1's Assembly workbench (Assembly::AssemblyObject,
    create one first with create_object). Each reference names one element
    to mate: ``{"object": "Shaft", "element": "Face1"}`` -- the element is a
    Face, Edge or Vertex name on the object; an optional ``vertex`` key
    overrides the auto-derived attachment point (by default the element's
    canonical joint-system origin: circle centre, face centre of gravity,
    cylinder axis point, sphere centre). The joint type is inferred from the
    element geometry: cylinder+cylinder -> Revolute, plane+plane -> Fixed,
    cylinder+plane -> Fixed, sphere+sphere -> Ball, circle+circle ->
    Revolute, vertex+vertex -> Fixed; anything else needs an explicit
    ``joint_type``. Revolute inference requires parallel axes. The joint is
    created (pre-solving the parts) and the assembly is then solved; ground
    one component first with ground_component for predictable movement.

    The tool needs the FreeCAD GUI (RPC running inside FreeCAD).

    Args:
        doc_name: Name of the FreeCAD document.
        reference1: First element to mate: {"object", "element"[, "vertex"]}.
        reference2: Second element to mate: {"object", "element"[, "vertex"]}.
        joint_type: Override the inference (Fixed, Revolute, Cylindrical, Slider, Ball, Distance, Parallel, Perpendicular, Angle, RackPinion, Screw, Gears, Belt).
        name: Name for the joint object; defaults to AutoMate_<obj1>_<obj2>.
        assembly_name: Assembly to join; defaults to the document's only assembly.
        include_screenshot: Whether to return a screenshot of the model (default True).
            Set to False to save tokens when visual feedback is not needed.
        view_name: The view orientation of the returned screenshot (default "Isometric").
    """
    return auto_mate_operation(
        get_freecad_connection(),
        state.only_text_feedback,
        doc_name,
        reference1,
        reference2,
        joint_type,
        name,
        assembly_name,
        include_screenshot,
        view_name,
    )


@tool
def ground_component(
    ctx: Context,
    doc_name: str,
    object_name: str,
    assembly_name: str | None = None,
    include_screenshot: bool = True,
    view_name: ViewName = "Isometric",
) -> list[TextContent | ImageContent]:
    """Fix one component of an assembly in place.

    The solver keeps a grounded component where it is and moves the others
    to satisfy the joints. ``assembly_name`` defaults to the document's only
    assembly; ``object_name`` must be a component inside it. Grounding an
    already grounded component is refused. The tool needs the FreeCAD GUI.

    Args:
        doc_name: Name of the FreeCAD document.
        object_name: Assembly component to ground.
        assembly_name: Assembly to ground within; defaults to the document's only assembly.
        include_screenshot: Whether to return a screenshot of the model (default True).
            Set to False to save tokens when visual feedback is not needed.
        view_name: The view orientation of the returned screenshot (default "Isometric").
    """
    return ground_component_operation(
        get_freecad_connection(),
        state.only_text_feedback,
        doc_name,
        object_name,
        assembly_name,
        include_screenshot,
        view_name,
    )


@tool
def solve_assembly(
    ctx: Context,
    doc_name: str,
    assembly_name: str | None = None,
    include_screenshot: bool = True,
    view_name: ViewName = "Isometric",
) -> list[TextContent | ImageContent]:
    """Run the assembly solver so the joints are satisfied.

    The ungrounded parts move to meet the joint coordinate systems.
    ``assembly_name`` defaults to the document's only assembly. A non-zero
    solver status is reported as a failure. The tool needs the FreeCAD GUI.

    Args:
        doc_name: Name of the FreeCAD document.
        assembly_name: Assembly to solve; defaults to the document's only assembly.
        include_screenshot: Whether to return a screenshot of the model (default True).
            Set to False to save tokens when visual feedback is not needed.
        view_name: The view orientation of the returned screenshot (default "Isometric").
    """
    return solve_assembly_operation(
        get_freecad_connection(),
        state.only_text_feedback,
        doc_name,
        assembly_name,
        include_screenshot,
        view_name,
    )


@tool
def list_joints(
    ctx: Context,
    doc_name: str,
    assembly_name: str | None = None,
) -> list[TextContent]:
    """List the joints and grounded components of an assembly (read-only).

    Reports every joint (type and its two references) and every grounded
    component. ``assembly_name`` selects one assembly; by default all
    assemblies in the document are listed. The tool needs the FreeCAD GUI.

    Args:
        doc_name: Name of the FreeCAD document.
        assembly_name: Assembly to list; defaults to all assemblies.
    """
    return list_joints_operation(
        get_freecad_connection(),
        doc_name,
        assembly_name,
    )


@tool
def dxf_to_solid(
    ctx: Context,
    doc_name: str,
    path: str,
    name: str = "DxfSolid",
    height: float = 10.0,
    include_screenshot: bool = True,
    view_name: ViewName = "Isometric",
) -> list[TextContent | ImageContent]:
    """Import a DXF file and extrude its closed regions into solids.

    The DXF is read with FreeCAD's bundled C++ reader (no ezdxf needed).
    Connected edges form contours; closed contours become faces, faces nested
    inside bigger ones are subtracted as holes (a circle inside a rectangle
    becomes a through-hole), and the faces are extruded along +Z by ``height``
    millimetres into Part::Feature solids named ``name_001``, ``name_002``, ...
    Open contours are skipped and counted in the reply. The imported 2D edge
    objects are removed, so the document keeps only the solids. A missing
    document is created.

    Args:
        doc_name: Name of the FreeCAD document (created when missing).
        path: Path to the .dxf file on the FreeCAD machine.
        name: Prefix for the created solid objects.
        height: Extrusion height in millimetres along +Z (default 10.0).
        include_screenshot: Whether to return a screenshot of the model (default True).
            Set to False to save tokens when visual feedback is not needed.
        view_name: The view orientation of the returned screenshot (default "Isometric").
    """
    return dxf_to_solid_operation(
        get_freecad_connection(),
        state.only_text_feedback,
        doc_name,
        path,
        name,
        height,
        include_screenshot,
        view_name,
    )


@tool
def cam_profile(
    ctx: Context,
    doc_name: str,
    target_object: str,
    name: str = "CamProfile",
    tool_diameter: float = 6.0,
    final_depth: float | None = None,
    stepover: float | None = None,
    stepdown: float | None = None,
    postprocessor: str = "fanuc",
    path: str | None = None,
) -> list[TextContent]:
    """Create a CAM profile (perimeter) operation on a solid and post it to G-code.

    A Path job with a Profile operation is built on ``target_object`` (a
    solid with a Shape), computed with the FreeCAD CAM kernel and post
    processed through the named post processor (``<name>_post.py`` from the
    CAM post processor paths; "fanuc" by default). The G-code file is written
    on the FreeCAD machine: an absolute or document-relative ``path``, or a
    temporary file when omitted (its path is reported back).

    ``final_depth`` is an absolute Z depth in the document coordinate system;
    omitted keeps the operation default (a through cut derived from the
    stock). ``stepover``/``stepdown`` are optional toolpath increments in
    millimetres. The reply reports the toolpath segment count and length and
    the G-code file path and size.

    Args:
        doc_name: Name of the FreeCAD document with the part.
        target_object: Object whose shape is profiled (must be a solid).
        name: Prefix for the created job and operation.
        tool_diameter: Tool diameter in millimetres (default 6.0).
        final_depth: Absolute Z cutting depth; None keeps the default through cut.
        stepover: Optional radial toolpath increment in mm.
        stepdown: Optional axial toolpath increment in mm.
        postprocessor: Post processor name (default "fanuc").
        path: Output G-code file path; None writes a temporary file.
    """
    return cam_profile_operation(
        get_freecad_connection(),
        state.only_text_feedback,
        doc_name,
        target_object,
        name,
        tool_diameter,
        final_depth,
        stepover,
        stepdown,
        postprocessor,
        path,
    )


def _pool_or_error() -> NodePool | ErrorResponse:
    pool = state.pool
    if pool is None:
        return error_response(
            "The node pool is not configured. Start the server with --nodes PATH "
            "or FREECAD_MCP_NODES=PATH to manage a pool of FreeCAD nodes; without "
            "a registry the server uses its single configured FreeCAD connection.")
    return pool


def _node_summary(pool: NodePool, record: NodeRecord) -> dict[str, Any]:
    router = pool.router
    benchmark = record.benchmark or {}
    return {
        "name": record.name,
        "host": record.host,
        "port": record.port,
        "enabled": record.enabled,
        "healthy": router.is_healthy(record.name),
        "down": router.is_down(record.name),
        "weight": record.weight,
        "labels": record.labels,
        "load": router.load_of(record.name),
        "documents": router.documents_of(record.name),
        "has_benchmark": bool(benchmark),
        "benchmark_costs": benchmark.get("costs"),
    }


@tool
def list_nodes(ctx: Context) -> list[TextContent]:
    """List the FreeCAD nodes in the pool with health, weight and benchmark state.

    Returns the registry path, routing policy, and per-node details (host:port,
    enabled/healthy/down, weight, labels, current load, documents owned, and
    the benchmark cost profile when one has been attached).

    Returns:
        JSON with the pool summary and every node.
    """
    pool = _pool_or_error()
    if isinstance(pool, ErrorResponse):
        return pool
    router = pool.router
    nodes = [_node_summary(pool, record) for record in pool.registry.list()]
    return json_response({
        "registry": str(pool.registry.path),
        "policy": router.policy,
        "node_count": len(nodes),
        "healthy_count": sum(1 for node in nodes if node["healthy"]),
        "nodes": nodes,
    })


@tool
def add_node(
    ctx: Context,
    name: str,
    host: str = "localhost",
    port: int = 9875,
    token: str | None = None,
    labels: list[str] | None = None,
    weight: float = 1.0,
    enabled: bool = True,
    check: bool = True,
) -> list[TextContent]:
    """Register a FreeCAD node in the pool by hand (manual installation).

    ``name`` is a unique routing key (letters, digits, ``_`` and ``-``). ``host``
    and ``port`` point at the node's addon RPC (a remote FreeCAD, or another
    instance on this host). ``token`` is the addon auth token when set. ``weight``
    scales this node's share of new work; ``labels`` are free-form tags. With
    ``check`` (default) the node is pinged once and marked up/down accordingly.

    Args:
        name: Unique node name.
        host: Node host (default localhost).
        port: Addon RPC port (default 9875).
        token: Optional addon auth token.
        labels: Optional free-form labels.
        weight: Routing weight, positive (default 1.0).
        enabled: Whether the node participates in routing (default True).
        check: Ping the node once after registering (default True).

    Returns:
        JSON confirming registration and reachability.
    """
    pool = _pool_or_error()
    if isinstance(pool, ErrorResponse):
        return pool
    try:
        record = NodeRecord(name=name, host=host, port=port, token=token,
                            labels=list(labels or []), weight=weight, enabled=enabled)
        record.validate()
        pool.registry.add(record, replace=False)
        pool.registry.save()
    except RegistryError as exc:
        return error_response(f"Failed to add node: {exc}")
    reachable: bool | None = None
    error: str | None = None
    if check:
        try:
            connection = pool.connection_for(name)
            reachable = bool(connection.ping())
            connection.check_addon_version()
            if reachable:
                pool.router.mark_up(name)
                pool.mark_verified(name)
            else:
                pool.router.mark_down(name)
                reachable = None
                error = "node did not answer ping"
        except Exception as exc:
            pool.router.mark_down(name)
            reachable = False
            error = str(exc)
    return json_response({"added": name, "reachable": reachable, "error": error,
                          "node": _node_summary(pool, record)})


@tool
def remove_node(ctx: Context, name: str) -> list[TextContent]:
    """Remove a node from the pool and release the documents it owned.

    The registry file is updated. Documents whose affinity pointed at this node
    are dropped (a saved document can be reopened on another node from its file).

    Args:
        name: Node to remove.

    Returns:
        JSON confirming removal and any released documents.
    """
    pool = _pool_or_error()
    if isinstance(pool, ErrorResponse):
        return pool
    try:
        pool.registry.remove(name)
        released = pool.router.drop_node(name)
        pool.invalidate(name)
        pool.registry.save()
    except RegistryError as exc:
        return error_response(f"Failed to remove node: {exc}")
    return json_response({"removed": name, "released_documents": released})


@tool
def benchmark_node(
    ctx: Context,
    name: str,
    path: str | None = None,
    profile: dict[str, Any] | None = None,
) -> list[TextContent]:
    """Attach a benchmark capacity profile to a node (R5=a: import the report).

    Reads a ``benchmark_freecad.py --json`` report from ``path`` (a file on the
    server host) or an inline ``profile`` object, reduces it to per-task-class
    costs, and stores them on the node so capability routing can prefer it for
    the work it is fastest at. Run the benchmark on the node's machine and copy
    the JSON to the server, or paste it as ``profile``.

    Args:
        name: Node to score.
        path: Path to a benchmark JSON report (mutually exclusive with profile).
        profile: Inline benchmark report or cost profile object.

    Returns:
        JSON with the stored per-class costs and machine metadata.
    """
    pool = _pool_or_error()
    if isinstance(pool, ErrorResponse):
        return pool
    if (path is None) == (profile is None):
        return error_response("Provide exactly one of 'path' or 'profile'.")
    try:
        loaded = load_benchmark_profile(profile if profile is not None else path)
        pool.registry.set_benchmark(name, loaded.to_dict())
        pool.registry.save()
    except (RegistryError, BenchmarkError) as exc:
        return error_response(f"Failed to attach benchmark: {exc}")
    return json_response({"node": name, "costs": loaded.costs, "meta": loaded.meta})


@tool
def pool_status(ctx: Context) -> list[TextContent]:
    """Report overall pool health, routing configuration and task-queue state.

    Returns the registry path, routing policy, healthy/down node lists, task
    queue settings, task counters, and which documents each node owns.

    Returns:
        JSON pool status.
    """
    pool = _pool_or_error()
    if isinstance(pool, ErrorResponse):
        return pool
    router = pool.router
    tasks = pool.tasks
    names = pool.node_names()
    return json_response({
        "registry": str(pool.registry.path),
        "policy": router.policy,
        "node_count": len(pool.registry),
        "healthy_nodes": [record.name for record in router.healthy_nodes()],
        "down_nodes": sorted(n for n in names if router.is_down(n)),
        "routing": {
            "max_concurrent_tasks": tasks.max_concurrent,
            "max_retries": tasks.max_retries,
        },
        "tasks": {
            "total": len(tasks.list_tasks()),
            "running": tasks.running,
            "pending": len(tasks.list_tasks(state="pending")),
            "failed": len(tasks.list_tasks(state="failed")),
        },
        "documents": {n: router.documents_of(n) for n in names},
    })


@tool
def submit_pool_task(
    ctx: Context,
    code: str,
    doc_name: str | None = None,
    task_class: str | None = None,
    timeout: float | None = None,
) -> list[TextContent]:
    """Queue Python code to run asynchronously on a pool node (R6=b).

    The dispatcher assigns the task to a node (document affinity first, then
    capability/load), launches it with the node's ``execute_code_async`` so the
    FreeCAD GUI thread is never blocked, and polls until it finishes. If the node
    fails, the task fails over to another healthy node. Use
    ``get_pool_task_status`` with the returned id to follow progress. Long
    geometry work belongs here rather than in a synchronous tool call.

    Args:
        code: Python to execute on the node (may use the node's ``commit`` helper
            for GUI-thread document writes).
        doc_name: Document the task works on, for affinity routing (optional).
        task_class: Benchmark task family for capability routing (optional).
        timeout: Seconds before the task is abandoned (default from registry).

    Returns:
        JSON with the new task id and its initial state.
    """
    pool = _pool_or_error()
    if isinstance(pool, ErrorResponse):
        return pool
    try:
        task_id = pool.tasks.submit(code, doc_name=doc_name,
                                    task_class=task_class or "execute_code",
                                    timeout=timeout)
    except TaskQueueError as exc:
        return error_response(f"Failed to submit task: {exc}")
    return json_response({"task_id": task_id, "state": "pending",
                          "doc_name": doc_name, "task_class": task_class})


@tool
def get_pool_task_status(
    ctx: Context,
    task_id: str | None = None,
    state: str | None = None,
) -> list[TextContent]:
    """Get the state/result of a pool task, or list tasks.

    With ``task_id`` returns that task (state pending/running/done/failed/
    cancelled, node, job id, error/traceback). Without it returns tasks,
    optionally filtered by ``state``.

    Args:
        task_id: A task id from submit_pool_task (optional).
        state: Filter listed tasks by state (optional).

    Returns:
        JSON task record(s).
    """
    pool = _pool_or_error()
    if isinstance(pool, ErrorResponse):
        return pool
    if task_id:
        try:
            return json_response(pool.tasks.status(task_id))
        except TaskQueueError as exc:
            return error_response(str(exc))
    return json_response({"tasks": pool.tasks.list_tasks(state=state)})


@mcp.prompt()
def asset_creation_strategy() -> str:
    if state.restricted_mode:
        return ("Use create_document, create_object, edit_object and delete_object. "
                "Restricted mode permits only native Part::Box, Cylinder, Cone, Sphere and Torus "
                "with numeric dimensions, Label and structured Placement. Use only documents "
                "returned by list_documents. Python, file loading and solvers are unavailable.")
    return ASSET_CREATION_STRATEGY


def _validate_host(value: str) -> str:
    """Validate that *value* is a valid IP address or hostname.

    Used as the ``type`` callback for the ``--host`` argparse argument.
    Raises ``argparse.ArgumentTypeError`` on invalid input.
    """
    import argparse

    import validators

    if validators.ipv6(value):
        raise argparse.ArgumentTypeError("IPv6 is not supported by the addon listener; use IPv4 or a hostname resolving to IPv4")
    if validators.ipv4(value) or validators.hostname(value):
        return value
    raise argparse.ArgumentTypeError(
        f"Invalid host: '{value}'. Must be a valid IPv4 address or hostname."
    )


def main():
    """Run the MCP server"""
    import argparse
    import os

    parser = argparse.ArgumentParser()
    parser.add_argument("--restricted", action="store_true", help="Disable Python/headless/FEM and require an owner-configured restricted FreeCAD addon")
    parser.add_argument("--only-text-feedback", action="store_true", help="Only return text feedback")
    parser.add_argument("--host", type=_validate_host, default="localhost", help="Host address of the FreeCAD RPC server to connect to (default: localhost)")
    parser.add_argument("--rpc-port", type=int, default=None, help="Port of the FreeCAD RPC server to connect to (default: 9875, or the FREECAD_MCP_RPC_PORT environment variable)")
    parser.add_argument(
        "--nodes",
        default=None,
        help="Path to a node-pool registry JSON (falls back to the "
        "FREECAD_MCP_NODES environment variable). When set, the server routes "
        "work across the pool of FreeCAD nodes instead of a single connection; "
        "--host/--rpc-port are then ignored.",
    )
    parser.add_argument(
        "--auth-token",
        default=None,
        help="Auth token the FreeCAD RPC server requires (falls back to the "
        "FREECAD_MCP_TOKEN environment variable, which is preferable because "
        "other users can read command-line arguments; omit if the addon has "
        "no token set)",
    )
    parser.add_argument("--freecadcmd", default=None, help="Command that starts headless FreeCAD for execute_code_headless, e.g. 'flatpak run --command=freecadcmd org.freecad.FreeCAD' (default: auto-detect PATH, then Flatpak)")
    parser.add_argument(
        "--transport",
        choices=["stdio", "streamable-http", "sse"],
        default="stdio",
        help="How MCP clients connect to this server (default: stdio). HTTP modes "
        "listen on loopback only unless --listen-host says otherwise.",
    )
    parser.add_argument("--listen-host", type=parse_listen_host, default=None, help=f"Address to listen on for HTTP transports (default: {DEFAULT_LISTEN_HOST}). A non-loopback address requires a listen token.")
    parser.add_argument("--listen-port", type=parse_listen_port, default=None, help=f"Port to listen on for HTTP transports (default: {DEFAULT_LISTEN_PORT})")
    parser.add_argument(
        "--listen-token",
        default=None,
        help="Bearer token HTTP clients must send (falls back to the "
        "FREECAD_MCP_LISTEN_TOKEN environment variable, which is preferable "
        "because other users can read command-line arguments). Required when "
        "listening on a non-loopback address.",
    )
    parser.add_argument(
        "--allowed-host",
        action="append",
        default=[],
        metavar="HOST[:PORT]",
        help="Extra Host header value to accept for HTTP transports (repeatable). "
        "Loopback names are always accepted.",
    )
    parser.add_argument(
        "--allow-insecure-remote",
        action="store_true",
        default=os.environ.get("FREECAD_MCP_ALLOW_INSECURE_REMOTE") == "1",
        help="Allow listening on a non-loopback address without a token. Intended "
        "for containers whose published port is restricted to the host's loopback "
        "(-p 127.0.0.1:PORT:PORT). Also enabled by FREECAD_MCP_ALLOW_INSECURE_REMOTE=1.",
    )
    args = parser.parse_args()
    restricted_env = os.environ.get("FREECAD_MCP_RESTRICTED", "0")
    if restricted_env not in {"0", "1"}:
        parser.error("FREECAD_MCP_RESTRICTED must be 0 or 1")
    configure_restricted_mode(args.restricted or restricted_env == "1")
    listen_token = args.listen_token or os.environ.get("FREECAD_MCP_LISTEN_TOKEN") or None
    if args.transport == "stdio":
        given = [
            flag
            for flag, value in (
                ("--listen-host", args.listen_host),
                ("--listen-port", args.listen_port),
                ("--listen-token", args.listen_token),
                ("--allowed-host", args.allowed_host),
                ("--allow-insecure-remote", args.allow_insecure_remote),
            )
            if value
        ]
        if given:
            parser.error(f"{', '.join(given)} only apply to --transport streamable-http or sse")
    listen_host = args.listen_host or DEFAULT_LISTEN_HOST
    listen_port = args.listen_port or DEFAULT_LISTEN_PORT
    if args.transport != "stdio":
        try:
            validate_listen_config(listen_host, listen_token, args.allow_insecure_remote)
        except UnsafeListenConfigError as e:
            parser.error(str(e))
    state.only_text_feedback = args.only_text_feedback
    state.rpc_host = args.host
    rpc_port = args.rpc_port
    if rpc_port is None:
        try:
            rpc_port = int(os.environ.get("FREECAD_MCP_RPC_PORT", "9875"))
        except ValueError as e:
            parser.error(f"FREECAD_MCP_RPC_PORT must be an integer: {e}")
    if not 1 <= rpc_port <= 65535:
        parser.error("--rpc-port must be between 1 and 65535")
    state.rpc_port = rpc_port
    state.auth_token = args.auth_token or os.environ.get("FREECAD_MCP_TOKEN") or None
    from .headless import parse_command
    state.freecadcmd = parse_command(args.freecadcmd)
    nodes_path = args.nodes or os.environ.get("FREECAD_MCP_NODES")
    if nodes_path:
        from pathlib import Path
        registry_path = Path(nodes_path).expanduser()
        if not registry_path.exists():
            parser.error(f"node registry not found: {registry_path}")
        try:
            state.pool = NodePool.from_path(registry_path,
                                            restricted_mode=state.restricted_mode)
        except RegistryError as exc:
            parser.error(f"invalid node registry: {exc}")
        state.pool.sync_settings()
        logger.info(
            "Node pool enabled from %s with %d node(s); --host/--rpc-port ignored",
            state.pool.registry.path, len(state.pool.registry))
    logger.info(f"Only text feedback: {state.only_text_feedback}")
    if state.pool is None:
        logger.info(f"Connecting to FreeCAD RPC server at: {state.rpc_host}:{state.rpc_port}")
    if state.auth_token:
        logger.info("Auth token configured for RPC connection")
    if args.transport == "stdio":
        mcp.run()
    else:
        run_http(mcp, args.transport, listen_host, listen_port, listen_token, args.allowed_host, args.allow_insecure_remote)
