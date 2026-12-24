"""Version handshake between the MCP server and the FreeCAD addon.

The two ship separately (pip/uvx vs. a manual copy into FreeCAD's Mod
directory), so either side can be older. The addon reports its versions via
get_rpc_status; this module turns that report into a warning the user sees.
"""

import xmlrpc.client
import re
from importlib.metadata import PackageNotFoundError, version
from typing import Any

# Must match PROTOCOL_VERSION in addon/FreeCADMCP/rpc_server/version.py.
# Protocol 6 adds an owner-enforced restricted_call endpoint.
# Protocol 7 adds drawing pages/export, mass properties, file import/export,
# document save/close and spreadsheet/expression methods.
# Protocol 8 adds object search, Draft arrays and appearance control.
# Protocol 9 adds TechDraw dimensions/annotations, Sketcher sketches and
# assembly (App::Part / App::Link / placement) methods.
# Protocol 10 adds boolean operations, fillet/chamfer edge treatments,
# TechDraw section views and BOM spreadsheets.
# Protocol 11 adds Part Design bodies/features and inter-object measurement.
# Protocol 12 adds the Part Design create_pattern method (linear/polar).
# Protocol 13 adds get_active_screenshot background/display_mode controls,
# the fem_mesh method and the assembly joint methods (create_joint,
# ground_component, solve_assembly, list_joints).
# Protocol 14 adds the dxf_to_solid method (DXF profiles extruded into solids).
# Protocol 15 adds the create_drawing_package method (documented drawing
# package: standard views + title block + BOM + export).
# Protocol 16 adds the cam_profile method (CAM profile operation posted to
# G-code through the Path kernel).
# Protocol 17 adds the fem_results method (read-only analysis of a solved
# FEM analysis: statistics, safety factor, optional CSV export).
# Protocol 18 adds the practical batch: export_dxf, check_interference,
# export_bom and inspect_model (read-only model tools and file exports).
# Protocol 19 adds undo/redo of committed changes: get_undo_state, undo and
# redo walk FreeCAD's per-transaction undo history through the RPC interface.
# Protocol 20 adds the parametric design table: create_design_table,
# bind_expressions, regenerate and diff_design turn a spreadsheet into the
# single source of truth for model geometry.
# Protocol 21 adds diff_models: compare a document against another document
# or an FCStd file and report the geometric deltas between the two states.
# Protocol 22 adds validate_drawing: read-only design-rule checks over
# TechDraw drawing pages (off-page and overlapping views, orphan views,
# stale dimensions, empty title fields, BOM drift).
# Protocol 23 adds check_mesh and repair_mesh: mesh health reporting
# (solidity, non-manifold facets, self-intersections, components) and
# conservative repair (structural cleanup, non-manifold removal, hole
# filling); self-intersections are reported, not repaired.
# Protocol 24 adds heal_shape: diagnosis (validity, closedness, topology,
# volume, area) and guarded repair of static Part::Feature shapes; OCCT's
# fix runs only when the repaired copy preserves the geometry.
# Protocol 25 adds audit_model: a one-pass quality audit aggregating shape
# diagnosis, mesh health, drawing design rules, interference and a model
# overview into a severity report; read-only.
# Protocol 26 adds parameter_study: design-table experiments in one call --
# named variants or a value sweep -- measuring each experiment's geometric
# effect independently and restoring the table once at the end.
# Protocol 27 adds export_validate: round-trip export fidelity validation --
# export objects to temporary STEP/BREP/STL/OBJ/3MF files, re-import them
# into a scratch document and compare volume, solid count, bounding box and
# validity against the original; filesystem access, blocked in restricted mode.
# Protocol 28 adds create_standard_part: parametric standard-part generators
# (hex bolts, nuts, washers, involute spur gears, compression springs,
# ball-bearing envelopes, I-beams) built from reference dimension tables;
# static non-primitive geometry, blocked in restricted mode.
# Protocol 29 adds auto_mate: assembly auto-assembly from two element
# references -- the tool infers a compatible joint type from the element
# geometry, creates the joint and solves the assembly; solver-driven
# modelling, blocked in restricted mode like the rest of the joint family.
# Protocol 30 adds auto_dimension: automatic dimensioning of a TechDraw
# view from its projected geometry (circle diameters, overall width/height,
# centre-to-centre distances), every created dimension verified against its
# planned value; blocked in restricted mode like the rest of the drawing
# family.
# Protocol 31 adds check_printability and slice_model: 3D-print readiness
# analysis (mesh health, bed contact, overhangs, sampled wall thickness) and
# exact horizontal cross-sections exported as hand-written DXF/SVG; both are
# read-only for the document and scoped like the export/measurement family.
PROTOCOL_VERSION = 31

try:
    __version__ = version("freecad-mcp")
except PackageNotFoundError:
    __version__ = "unknown"

_UPDATE_ADDON = (
    "Update the addon: copy addon/FreeCADMCP from the matching freecad-mcp "
    "release into FreeCAD's Mod directory and restart FreeCAD."
)
_UPDATE_SERVER = "Update the MCP server: run `uvx freecad-mcp@latest` or upgrade the package."


def is_missing_method_fault(error: BaseException) -> bool:
    """True when an XML-RPC error says the addon lacks the called method.

    SimpleXMLRPCServer reports an unknown method as 'method "x" is not
    supported'. Any other Fault is a failure inside a method the addon has.
    """
    return isinstance(error, xmlrpc.client.Fault) and re.fullmatch(
        r'(?:<class \'Exception\'>:)?method "[^"\n]+" is not supported',
        str(error.faultString),
    ) is not None


def addon_version_warning(status: dict[str, Any] | None) -> str | None:
    """Return a warning when the addon does not match this server, else None.

    ``status`` is the addon's get_rpc_status reply, or None when the addon is
    too old to have that method.
    """
    server = f"freecad-mcp {__version__} (protocol {PROTOCOL_VERSION})"
    if status is None:
        return (
            f"The FreeCAD addon is older than {server}: it has no get_rpc_status. "
            f"{_UPDATE_ADDON}"
        )

    addon_protocol = status.get("protocol_version")
    if not isinstance(addon_protocol, int) or isinstance(addon_protocol, bool):
        return (
            f"The FreeCAD addon does not report a version, so it is older than "
            f"{server}. {_UPDATE_ADDON}"
        )
    if addon_protocol == PROTOCOL_VERSION:
        return None

    addon = f"FreeCAD addon {status.get('addon_version', 'unknown')} (protocol {addon_protocol})"
    fix = _UPDATE_ADDON if addon_protocol < PROTOCOL_VERSION else _UPDATE_SERVER
    return f"{addon} does not match {server}. {fix}"
