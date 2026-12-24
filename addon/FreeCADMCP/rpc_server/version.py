"""Addon version reported to the MCP server through get_rpc_status."""

from pathlib import Path
import xml.etree.ElementTree as ET


def _read_version() -> str:
    """Read the metadata shipped with the independently installed addon."""
    metadata = Path(__file__).resolve().parents[1] / "package.xml"
    value = ET.parse(metadata).getroot().findtext(
        "{https://wiki.freecad.org/Package_Metadata}version"
    )
    if not value or not value.strip():
        raise ValueError(f"Missing addon version in {metadata}")
    return value.strip()


__version__ = _read_version()

# Bump when the RPC contract changes in a way the MCP server must know about:
# a method or parameter is added or removed, or a response shape changes.
# Must match PROTOCOL_VERSION in src/freecad_mcp/version.py.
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
