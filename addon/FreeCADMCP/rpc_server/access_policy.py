"""Owner-configured restrictions for typed CAD operations.

This narrows the RPC interface. It is not an OS sandbox for FreeCAD or addons.
"""
from dataclasses import dataclass, field
import json
import math
import os
from pathlib import Path
import re
from typing import Any

PRIMITIVES = {
    "Part::Box": {"Length", "Width", "Height"},
    "Part::Cylinder": {"Radius", "Height", "Angle"},
    "Part::Cone": {"Radius1", "Radius2", "Height", "Angle"},
    "Part::Sphere": {"Radius", "Angle1", "Angle2", "Angle3"},
    "Part::Torus": {"Radius1", "Radius2", "Angle1", "Angle2", "Angle3"},
}
# Composite Part features that the solid-modelling tools create. They are
# native C++ objects without a Proxy or expressions, so a restricted document
# may contain them; their properties stay read-only there -- only the typed
# tool that produced them, or delete_object, may change them.
COMPOSITE_TYPES = {
    "Part::MultiFuse",
    "Part::MultiCommon",
    "Part::Cut",
    "Part::Fillet",
    "Part::Chamfer",
}
BLOCKED_METHODS = {
    "execute_code", "execute_code_async", "run_fem_analysis",
    "reload_document", "insert_part_from_library", "get_parts_list", "get_async_status",
    # Filesystem access and advanced parametric tooling stay out of restricted mode.
    "import_file", "export_objects", "save_document_as",
    "create_drawing_page", "create_drawing_package", "export_drawing",
    "get_spreadsheet", "set_spreadsheet", "set_expression",
    # Draft arrays create Part::FeaturePython objects (with a Proxy), which the
    # restricted-mode primitive-only invariant does not allow downstream.
    "create_array",
    # Protocol 9: drawing dimensions/annotations, Sketcher sketches and assembly
    # containers/links all introduce non-primitive or advanced parametric objects.
    "add_drawing_dimension", "add_drawing_annotation",
    "create_sketch", "create_assembly", "create_link",
    # Protocol 10: section views and BOM spreadsheets are advanced TechDraw
    # tooling, blocked like the rest of the drawing family.
    "add_drawing_section", "add_drawing_bom",
    # Protocol 11: Part Design bodies and sketch-based features are complex
    # parametric modelling, blocked like create_sketch/create_assembly.
    "create_body", "create_pad", "create_pocket", "create_revolution",
    "create_pattern",
    # Protocol 13: FEM mesh generation shells out to the external Gmsh binary
    # and creates analysis objects, blocked like the rest of the FEM family.
    "fem_mesh",
    # Protocol 13: assembly joints are advanced solver-driven modelling; the
    # solver moves parts, so creating, grounding and solving stay blocked.
    "create_joint", "ground_component", "solve_assembly",
    # Protocol 29: auto_mate infers a joint type from element geometry and
    # then creates and solves, so it is blocked like the rest of the joint
    # family (the inference alone needs no RPC access).
    "auto_mate",
    # Protocol 14: DXF profiles are extruded into new geometry, blocked like
    # the rest of the geometry-creating family (import_file).
    "dxf_to_solid",
    # Protocol 16: CAM operations run the Path kernel and create job/operation
    # objects, blocked like the rest of the modelling family.
    "cam_profile",
    # Protocol 20: the design table creates a Spreadsheet::Sheet and binds
    # expressions to it, and diff_design writes those cells (then restores
    # them); both are advanced parametric tooling, blocked like the rest of
    # the spreadsheet/expression family. regenerate only settles the document.
    "create_design_table", "bind_expressions", "diff_design",
    # Protocol 26: parameter_study runs design-table experiments (writing
    # cells, then restoring them once), blocked like the rest of the
    # parametric family.
    "parameter_study",
    # Protocol 27: export_validate round-trips objects through temporary
    # files, which is filesystem access, blocked like export_objects and
    # import_file.
    "export_validate",
    # Protocol 28: standard parts are static non-primitive geometry built
    # from reference dimension tables, blocked like the rest of the
    # geometry-creating family (dxf_to_solid, cam_profile).
    "create_standard_part",
    # Protocol 30: auto_dimension places dimensions on a TechDraw view,
    # blocked like the rest of the drawing family (add_drawing_dimension).
    "auto_dimension",
}
SCOPED_METHODS = {
    "ping", "get_rpc_status", "get_task_status", "list_documents",
    "create_document", "create_object", "edit_object", "delete_object",
    "get_objects", "get_object", "get_active_screenshot",
    # Read-only measurement and document-lifecycle calls stay available.
    "get_mass_properties", "save_document", "close_document",
    # Search and appearance are safe scoped operations (no new geometry, no code).
    "find_objects", "set_appearance",
    # Placement only moves/turns an existing in-scope object, like edit_object.
    "set_placement",
    # Protocol 10: boolean combinations and edge treatments create native Part
    # composites (COMPOSITE_TYPES) -- no scripting, no filesystem access.
    "boolean_operation", "fillet", "chamfer",
    # Protocol 11: inter-object measurement is read-only, like
    # get_mass_properties -- it never modifies geometry.
    "measure_distance", "measure_angle",
    # Protocol 13: the assembly joint inventory is read-only, like find_objects.
    "list_joints",
    # Protocol 17: FEM result analysis only reads a solved analysis (the
    # optional CSV export does not touch the document), scoped like measurement.
    "fem_results",
    # Protocol 18: the practical batch reads the model and writes export files
    # (DXF/BOM) without touching the document, scoped like measurement.
    "export_dxf", "check_interference", "export_bom", "inspect_model",
    # Protocol 19: undo/redo walk FreeCAD's own undo history. They are
    # mutations, but unlike the geometry-creating family they move a document
    # back towards an earlier state rather than past one, so they stay scoped
    # and require_mutable still confines them to this listener's documents.
    "get_undo_state", "undo", "redo",
    # Protocol 20: regenerate only recomputes the document -- no new objects,
    # no property writes -- so it stays scoped like the read-only family.
    "regenerate",
    # Protocol 21: diff_models compares two documents read-only (a recompute
    # settles them, like regenerate). Loading a model file is filesystem
    # access, so the GUI helper refuses file_path in restricted mode.
    "diff_models",
    # Protocol 22: validate_drawing runs read-only design-rule checks over
    # drawing pages -- it never modifies the document beyond the settling
    # recompute, like regenerate and diff_models.
    "validate_drawing",
    # Protocol 23: check_mesh only reads the meshes (like regenerate), while
    # repair_mesh is a mutation confined by require_mutable in its GUI helper,
    # the same way edit_object and undo/redo are.
    "check_mesh", "repair_mesh",
    # Protocol 24: heal_shape replaces shapes of static Part::Feature objects,
    # so it is scoped like repair_mesh and confined by require_mutable too.
    "heal_shape",
    # Protocol 25: audit_model only reads -- it aggregates the read-only
    # validators (shape diagnosis without repair, mesh health, drawing rules,
    # interference, overview) into one severity report, like regenerate.
    "audit_model",
    # Protocol 31: check_printability only measures the geometry (like
    # check_mesh), while slice_model writes an export file without touching
    # the document -- scoped like export_dxf.
    "check_printability", "slice_model",
}


def denied(message: str) -> dict[str, Any]:
    return {"success": False, "code": "RESTRICTED_MODE", "mutation_outcome": "not_started",
            "error": message}


def _number(value: Any) -> None:
    if (isinstance(value, bool) or not isinstance(value, (int, float))
            or abs(value) > 1e6 or not math.isfinite(value)):
        raise PermissionError("Restricted properties require finite numbers within +/- 1,000,000")


def _vector(value: Any) -> None:
    if not isinstance(value, dict) or set(value) - {"x", "y", "z"}:
        raise PermissionError("A vector must contain only x, y and z")
    for item in value.values():
        _number(item)


@dataclass
class AccessPolicy:
    restricted: bool = False
    roots: tuple[Path, ...] = ()
    created: list[Any] = field(default_factory=list, repr=False)

    @classmethod
    def from_settings(cls, settings: dict[str, Any]) -> "AccessPolicy":
        enabled = settings.get("restricted_mode", False)
        override = os.environ.get("FREECAD_MCP_RESTRICTED")
        if override is not None:
            if override not in {"0", "1"}:
                raise ValueError("FREECAD_MCP_RESTRICTED must be 0 or 1")
            enabled = override == "1"
        if not isinstance(enabled, bool):
            raise ValueError("restricted_mode must be a boolean")
        roots = settings.get("project_roots", [])
        if "FREECAD_MCP_PROJECT_ROOTS" in os.environ:
            roots = json.loads(os.environ["FREECAD_MCP_PROJECT_ROOTS"])
        if not isinstance(roots, list) or any(not isinstance(p, str) for p in roots):
            raise ValueError("project_roots must be a list of absolute directory paths")
        resolved = []
        if enabled:
            for value in roots:
                path = Path(value).expanduser()
                if not path.is_absolute():
                    raise ValueError("project_roots must be absolute")
                path = path.resolve(strict=True)
                if not path.is_dir():
                    raise ValueError("project_roots entries must be directories")
                resolved.append(path)
        return cls(enabled, tuple(resolved))

    def status(self) -> dict[str, Any]:
        return {"mode": "restricted" if self.restricted else "trusted",
                "policy_version": 1, "project_roots": [str(p) for p in self.roots]}

    def require_document(self, doc: Any) -> None:
        if not self.restricted:
            return
        filename = getattr(doc, "FileName", "")
        if not filename:
            if any(doc is created for created in self.created):
                return
            raise PermissionError("Unsaved document was not created by this restricted listener")
        try:
            path = Path(filename).resolve(strict=True)
        except (OSError, ValueError) as exc:
            raise PermissionError("Document path cannot be verified") from exc
        if not any(path.is_relative_to(root) for root in self.roots):
            raise PermissionError("Document is outside the configured project_roots")

    def can_access(self, doc: Any) -> bool:
        try:
            self.require_document(doc)
            return True
        except (OSError, ValueError, PermissionError):
            return False

    def require_mutable(self, doc: Any) -> None:
        self.require_document(doc)
        if not self.restricted:
            return
        for obj in doc.Objects:
            if ((obj.TypeId not in PRIMITIVES and obj.TypeId not in COMPOSITE_TYPES)
                    or getattr(obj, "Proxy", None) is not None
                    or getattr(getattr(obj, "ViewObject", None), "Proxy", None) is not None
                    or getattr(obj, "ExpressionEngine", ())):
                raise PermissionError(
                    "Restricted edits require a document containing only native primitives "
                    "(and boolean/edge-treatment composites) without expressions"
                )

    def validate_name(self, name: Any) -> None:
        if self.restricted and (not isinstance(name, str) or re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,99}", name) is None):
            raise PermissionError("Restricted names must be simple identifiers of at most 100 characters")

    def validate_properties(self, type_id: str, properties: Any) -> None:
        if not self.restricted:
            return
        if not isinstance(type_id, str) or type_id not in PRIMITIVES or not isinstance(properties, dict):
            raise PermissionError("Restricted mode supports only native Box, Cylinder, Cone, Sphere and Torus")
        for prop, value in properties.items():
            if prop in PRIMITIVES[type_id]:
                _number(value)
                if not prop.startswith("Angle") and value < 0:
                    raise PermissionError("Dimensions must not be negative")
            elif prop == "Label":
                if not isinstance(value, str) or len(value) > 200:
                    raise PermissionError("Label must be a string of at most 200 characters")
            elif prop == "Placement":
                if not isinstance(value, dict) or set(value) - {"Base", "Rotation"}:
                    raise PermissionError("Placement accepts only Base and Rotation")
                if "Base" in value:
                    _vector(value["Base"])
                if "Rotation" in value:
                    rot = value["Rotation"]
                    if not isinstance(rot, dict) or set(rot) - {"Axis", "Angle"}:
                        raise PermissionError("Rotation accepts only Axis and Angle")
                    if "Axis" in rot:
                        _vector(rot["Axis"])
                    if "Angle" in rot:
                        _number(rot["Angle"])
            else:
                raise PermissionError(f"Property {prop!r} is unavailable in restricted mode")
