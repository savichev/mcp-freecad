# Tools

[Back to README](../README.md) · [Configuration](configuration.md) · [Code execution](execution.md) · [Русский](ru/tools.md)

## Available tools

| Tool | Purpose |
| --- | --- |
| `create_document` | Create a new FreeCAD document. |
| `list_documents` | List open documents. |
| `reload_document` | Close and reopen a saved document to pick up external file changes, such as results from a headless script. |
| `save_document` | Write an open document back to its file. |
| `save_document_as` | Save an open document under a new file name. |
| `close_document` | Close an open document (unsaved changes are lost). |
| `create_object` | Create an object in a document. |
| `create_array` | Create a linear or polar Draft array from an existing object. |
| `create_sketch` | Create a 2D Sketcher sketch from a declarative geometry/constraint spec. |
| `create_assembly` | Create an App::Part assembly container, optionally grouping existing objects. |
| `create_link` | Create an App::Link placed copy of an existing object. |
| `set_placement` | Set an object's placement (position and/or rotation). |
| `create_joint` | Create an assembly joint (Fixed/Revolute/...) between two object references. |
| `auto_mate` | Infer a joint type from two element references, create the joint and solve the assembly. |
| `ground_component` | Fix one assembly component in place. |
| `solve_assembly` | Run the assembly solver so the joints are satisfied. |
| `list_joints` | List the joints and grounded components of an assembly (read-only). |
| `boolean_operation` | Combine, subtract or intersect solids into a new Part object. |
| `fillet` | Round the edges of a solid. |
| `chamfer` | Bevel the edges of a solid. |
| `create_body` | Create an empty Part Design body. |
| `create_pad` | Extrude a body profile sketch into a solid. |
| `create_pocket` | Cut a body profile sketch out of the existing solid. |
| `create_revolution` | Revolve a body profile sketch around a sketch axis. |
| `create_pattern` | Repeat body features as a linear or polar pattern. |
| `edit_object` | Edit an object's properties. |
| `delete_object` | Delete an object from a document. |
| `get_objects` | Get all objects in a document. |
| `get_object` | Get one object in a document. |
| `find_objects` | Search objects by type, name, shape, or volume. |
| `get_view` | Get a screenshot of the active view, optionally with a background (`white`/`black`/`transparent`) and a display mode (`shaded`/`wireframe`/`flat_lines`/`points`). |
| `set_appearance` | Set an object's colour, transparency, line colour and width (GUI only). |
| `get_mass_properties` | Measure shapes: volume, area, centre of mass, inertia, bounding box, optional pairwise interference. |
| `measure_distance` | Minimum distance between two object shapes, with closest points. |
| `measure_angle` | Angle between two objects via face normals or edge tangents. |
| `create_drawing_page` | Create a TechDraw drawing page with projected views of existing objects. |
| `create_drawing_package` | Create a documented drawing package (standard views + title block + BOM + export). |
| `export_drawing` | Export a TechDraw page to DXF, SVG or PDF on the FreeCAD machine. |
| `add_drawing_dimension` | Add a dimension (distance/radius/diameter/angle) to a TechDraw view. |
| `add_drawing_annotation` | Add note/label annotations to a TechDraw page (multi-line splits per line). |
| `add_drawing_section` | Add a TechDraw section view cut from an existing drawing view. |
| `add_drawing_bom` | Add a bill-of-materials table to a drawing page. |
| `auto_dimension` | Dimension a TechDraw view automatically: hole diameters, overall size, centre-to-centre distances. |
| `import_file` | Import STEP/IGES/BREP/DXF/STL/OBJ/3MF/PLY files into a document. |
| `dxf_to_solid` | Import a DXF file and extrude its closed regions into solids. |
| `create_standard_part` | Generate standard parts (hex bolts, nuts, washers, spur gears, springs, bearings, I-beams) from reference dimension tables. |
| `export_dxf` | Export document objects to a DXF file on the FreeCAD machine. |
| `check_interference` | Report overlapping object pairs with shared volume and minimum distance. |
| `export_bom` | Collect the document's solids into a bill of materials and write a CSV. |
| `inspect_model` | Read-only model report: objects, volumes, bounding boxes, interference. |
| `get_undo_state` | Report a document's undo/redo capacity and its most recent entries. |
| `undo` | Undo committed changes, walking FreeCAD's undo history back. |
| `redo` | Re-apply changes that were undone. |
| `create_design_table` | Create a parametric design table: named parameters as aliased spreadsheet cells. |
| `bind_expressions` | Bind object properties to FreeCAD expressions, atomically. |
| `regenerate` | Recompute the document so spreadsheet-driven geometry refreshes. |
| `diff_design` | Preview a design-table change and report the geometric deltas. |
| `diff_models` | Compare a document against another document or an FCStd file. |
| `validate_drawing` | Run read-only drawing checks: off-page and overlapping views, orphans, stale dimensions, empty title fields, BOM drift. |
| `check_mesh` | Report mesh health: solidity, non-manifold facets, self-intersections, components. |
| `repair_mesh` | Conservatively repair meshes: structural cleanup, non-manifold removal, hole filling. |
| `heal_shape` | Diagnose and guarded-repair static shapes: validity, closedness, volume, area. |
| `audit_model` | One-pass quality audit: shape diagnosis, mesh health, drawing rules, interference and an overview in one severity report. |
| `check_printability` | 3D-print readiness: mesh health, bed contact, overhangs beyond an angle, sampled wall thickness. |
| `slice_model` | Cut a solid with a horizontal plane and export the exact cross-section as DXF or SVG. |
| `parameter_study` | Run design-table experiments: named variants or a value sweep, measured independently. |
| `cam_profile` | Create a CAM profile operation on a solid and post it to G-code. |
| `export_objects` | Export document objects to STEP/IGES/BREP/STL/OBJ/3MF files. |
| `export_validate` | Round-trip export fidelity: export to a temp file, re-import, compare geometry. |
| `get_spreadsheet` | Read spreadsheet cells with values, formulas and aliases. |
| `set_spreadsheet` | Write spreadsheet cells, values or `=` formulas. |
| `set_expression` | Bind an object property to a FreeCAD expression (parametric design). |
| `execute_code` | Execute Python code on FreeCAD's GUI thread. |
| `execute_code_async` | Start a background computation and return its job ID; use `commit()` for document and view access. |
| `get_async_status` | Get background job state and failure tracebacks without using the GUI thread. |
| `execute_code_headless` | Run a script in a separate `freecadcmd` process and return its exit status and output. |
| `get_rpc_status` | Report RPC and GUI-dispatch health, addon version, and version check without using the GUI thread. |
| `insert_part_from_library` | Insert a part from the [FreeCAD parts library](https://github.com/FreeCAD/FreeCAD-library). |
| `get_parts_list` | List parts in the [FreeCAD parts library](https://github.com/FreeCAD/FreeCAD-library). |
| `run_fem_analysis` | Run CalculiX on an existing analysis and return summary results. |
| `fem_mesh` | Generate a Gmsh mesh of a solid as `Fem::FemMeshGmsh`, optionally joining an analysis. |
| `fem_results` | Analyse the results of a solved FEM analysis (read-only): statistics, safety factor, optional CSV export. |

See [code execution](execution.md) for execution modes, shared script state,
background job tracking, and timeout handling.

The MCP server connects to the GUI addon on the first RPC-backed tool call.
Tool discovery and headless execution remain available when GUI RPC is unavailable.
Cancelling `execute_code_headless` terminates its subprocess and ordinary child
processes and waits for cleanup. Cancellation does not undo files already written;
children that deliberately detach from the process group may survive.

## Screenshot options

The following tools return optional screenshots: `create_object`, `create_array`,
`boolean_operation`, `fillet`, `chamfer`, `create_body`, `create_pad`,
`create_pocket`, `create_revolution`, `edit_object`, `set_appearance`,
`delete_object`, `execute_code`, `insert_part_from_library`, `get_objects`,
`get_object`, `find_objects`, and `run_fem_analysis`.

| Parameter | Default | Purpose |
| --- | --- | --- |
| `include_screenshot` | `true` | Set to `false` for text-only feedback, such as analytical scripts or intermediate steps. |
| `view_name` | `"Isometric"` | Orient the returned screenshot, for example `"Front"`, `"Top"`, or `"Right"`. |

The [`--only-text-feedback` flag](configuration.md#text-feedback-and-screenshots)
suppresses these optional screenshots regardless of `include_screenshot`.

Use `get_view` to request a screenshot explicitly; it is available even with
`--only-text-feedback`. It takes `view_name` and optional `width`, `height`, and
`focus_object` parameters. With both dimensions omitted, images retain the viewport aspect ratio with a
maximum edge of 1024 pixels. With only one dimension supplied, the other uses
the viewport dimension. Optional screenshots are omitted when the requested
document is not the displayed document; they never show another document.
Capture fails if event processing changes the displayed document or view.
Compositor and framebuffer fallbacks produce the exact requested dimensions;
they preserve the viewport's aspect ratio and add transparent padding when needed.

Supported views are `Isometric`, `Front`, `Top`,
`Right`, `Back`, `Left`, `Bottom`, `Dimetric`, and `Trimetric`.

## FEM analysis

`run_fem_analysis` runs the CalculiX solver on an existing `Fem::FemAnalysis`
container. It auto-creates a `SolverCcxTools` if the analysis has none and returns
max von Mises stress, max/min displacement, node count, and the solver's working
directory. The default `timeout` is 600 seconds.

`fem_mesh` generates that mesh: it meshes a target object's shape with Gmsh
(maximum characteristic element length in millimetres, first- or second-order
elements) and stores the result as `Fem::FemMeshGmsh`. When `analysis_name` is
given, the mesh joins that `Fem::FemAnalysis` container, ready for
`run_fem_analysis`. The FreeCAD machine needs the Gmsh binary (FEM preferences
or PATH); the reply reports the node and element counts.

`fem_results` analyses a solved analysis (read-only): von Mises max/min/mean
and the p50/p90/p99 percentiles, the node and its position at the maximum
stress, displacement statistics and the safety factor against `yield_strength`
(MPa) when given. `csv_path` optionally exports the per-node table (node id,
von Mises MPa, displacement mm) on the FreeCAD machine. Run
`run_fem_analysis` first; the analysis is not modified.

The reply includes `solver_object`, the new `result_objects`, and
`applied_loads` (forces in N with faces and direction, pressures in MPa, fixed
faces). Loads are captured inside the same GUI operation as the solve, after
recomputation. If a supported load cannot be read, the solve stops with an error.

Set `ConstraintForce.Force` with an explicit unit, e.g. `"1000 N"`.
`create_object` and `edit_object` reject unitless force values. Existing documents
and `execute_code` retain FreeCAD's native units: `Force = 1000` means **1 N**, not
1000 N. Always check the returned loads when interpreting stress and displacement.
This summary covers force, pressure and fixed constraints, not every FEM load type.
The force follows the loaded face's normal unless `Direction` links an edge or
face, e.g. `{"object_name": "Beam", "edge": "Edge3"}`. `Reversed` flips it.

The addon reuses the existing CalculiX solver and imports each solve's results
once. Its working directory is isolated per call; only new mechanical results
are returned. Existing results in the selected analysis are purged before solving.

See [`examples/cantilever_fem.py`](../examples/cantilever_fem.py) for an end-to-end
example, including geometry, material, mesh, constraints, and an analytical
comparison. For long analyses, configure the client to allow the
[queue and execution timeout budgets](execution.md#gui-dispatch-timeouts).

## Drawings (TechDraw)

`create_drawing_page` builds a `TechDraw::DrawPage` with a drawing template and
one `TechDraw::DrawViewPart` per requested view, projected from the shapes of
existing objects. Each view entry accepts `object_name` (required),
`direction`/`x_direction` (projection vectors as `{x, y, z}` or `[x, y, z]`),
`x`/`y` (page position in mm), `scale`, `rotation` (degrees) and `caption`.
`template` names a TechDraw template file; when omitted, the first installed
template in alphabetical order is used and its name is reported. Creation runs
in one transaction: a failed page build is rolled back and partial objects are
removed.

`export_drawing` writes the page to DXF (`TechDraw.writeDXFPage`, works
headless too), SVG or PDF (both need the GUI process). The file is written on
the **FreeCAD machine**; the reply reports the absolute path and size. Relative
paths anchor at the directory of the document's saved file; an unsaved document
needs an absolute path. Omit `path` to write into a temporary file and get its
path back.

`create_drawing_package` composes the whole workflow in one call: a page with
the standard projected views of `source_object` (front/top/right/isometric by
default, placed proportionally to the template size), the template's editable
title block filled from `title_block`, a bill of materials collected from the
document's solids, and an export to the requested formats (PDF by default;
DXF works headless, SVG/PDF need the GUI). On any failure the created objects
are removed again.

`add_drawing_dimension` adds a `TechDraw::DrawViewDimension` to a view. Name
the view sub-elements to measure in `references` (for example
`["Vertex0", "Vertex2"]` for a distance, `["Edge0"]` for a radius); the count
must match what `dim_type` measures (Distance/DistanceX/DistanceY/DistanceZ and
Angle take two, Radius and Diameter take one). `format_spec` sets the text
format (for example `"%.1f mm"`), `arbitrary` displays it literally instead of
the measured value, and `x`/`y` position the text. The measured value renders
on the page and in exports; it is not returned.

`add_drawing_annotation` adds note/label annotations. `text` may be a string or
a list of lines; multi-line text becomes one annotation per line, because DXF
export keeps only the first line of a multi-line annotation. With `y` set,
multiple lines stack downwards.

`add_drawing_section` adds a `TechDraw::DrawViewSection` cut from an existing
`DrawViewPart`. `direction` is the cutting-plane normal and `origin` a point on
the plane (both 3D vectors). For a clean section the normal must not be parallel
to the base view's `XDirection` -- TechDraw then fails to build the section
coordinate system; a normal perpendicular to both the view direction and
`XDirection` is the safe choice. `section_direction` optionally picks the
section-arrow enum (Right/Left/Up/Down/Aligned) and `symbol` labels the section.

`add_drawing_bom` adds a bill-of-materials table: a `Spreadsheet::Sheet` is filled and
shown on the page through a `TechDraw::DrawViewSpreadsheet`. `items` is a list
of row objects with optional `position`/`name`/`quantity`/`volume` keys; when
omitted, rows are collected from the document's solid objects (grouped by label,
with quantities and summed volumes). The spreadsheet lives on the FreeCAD
machine, like every other drawing object.

`auto_dimension` dimensions a view automatically from its projected geometry.
`diameters` places a Diameter dimension on every full circle, `overall` adds
the width/height (DistanceX/DistanceY) between the silhouette-extreme vertices
and `centers` chains centre-to-centre Distance dimensions between consecutive
circles (sorted by centre); each group can be disabled with its flag. Every
created dimension is verified against the value planned from the view geometry
(`getRawValue` vs the projected measurement, scale-aware), and a mismatch
removes the dimension instead of publishing a wrong number. Dimensions that
already exist are skipped, so repeating the call is idempotent. Views whose
silhouette extremes are not vertices (curved or rounded outlines) skip the
overall group rather than under-measure.

## Solid modelling

`boolean_operation` combines existing solids into a new object: `fuse` (union),
`cut` (base minus tools) or `common` (intersection). `objects` names the inputs
-- `fuse`/`common` combine all of them, `cut` takes the first as the base and
the rest as tools (extra tools are fused first, since `Part::Cut` is binary).
The result is a new `Part::MultiFuse`/`Part::MultiCommon`/`Part::Cut` object;
the inputs stay in the document.

`fillet` and `chamfer` round or bevel the edges of a solid (`Part::Fillet` /
`Part::Chamfer`). `edges` takes 0-based edge indices of the object (positions in
its `Shape.Edges`), each validated against the real edge count. `radius`
(`distance`) is the size in model units, and `radius2` (`distance2`) is optional
for a variable fillet/chamfer. Edge references are topological: if the base
shape changes later, the treated edges may move or the feature may fail to
recompute -- the reply carries that warning.

## Standard parts

`create_standard_part` generates fasteners and machine elements as static
`Part::Feature` geometry from reference dimension tables: `hex_bolt`,
`hex_nut` and `washer` take an `M5`..`M24` `size` whose ISO/DIN values act
as defaults that `params` override (without a size, give the explicit
dimensions); `spur_gear` builds a true-involute gear (`module`, `teeth`,
`width`, optional `pressure_angle` and `bore`); `coil_spring` sweeps a
plain-ended helical compression spring; `ball_bearing` produces a
ring-and-ball envelope, not raceway-accurate geometry; `i_beam` extrudes an
I-profile. The tables hold nominal reference values, not a substitute for
the current standard revision -- pass explicit parameters when the exact
dimensions matter. The reply reports the resolved parameters, volume, solid
count and bounding box; a parameter error is reported before any geometry
work, and a failing generation leaves the document untouched.

## CAM (G-code)

`cam_profile` builds a Path job with a Profile operation on a solid, computes
the toolpath with the FreeCAD CAM kernel and posts it to G-code through the
named post processor ("fanuc" by default). The G-code file is written on the
FreeCAD machine; the reply reports the toolpath segments and the file path.
The CAM workbench ships with FreeCAD, so no extra dependency is needed.

## Part Design

`create_body` creates an empty `PartDesign::Body` -- the container for
sketch-based solid features. `create_pad` extrudes a profile sketch into a
solid, `create_pocket` cuts one out, and `create_revolution` revolves one
around a sketch axis. `profile` must be a `Sketcher::SketchObject` inside the
same body; create it with `create_sketch(..., body_name=...)` (see below).
`length` is the extrusion/cut depth; `reversed` flips the direction and
`midplane` works symmetrically around the sketch plane. For a pocket with the
sketch on the profile plane, `reversed=True` cuts into the material.

A feature chains onto the body automatically (`body.addObject` wires
`BaseFeature`/`Tip`), so several features can be stacked in one body.
`create_revolution` takes `axis_name` -- `V_Axis`, `H_Axis` or `N_Axis`
(default `V_Axis`) -- which is wired to the feature's `ReferenceAxis`; the
profile must sit off the axis and in a plane that contains it (for a torus,
rotate the sketch so its plane holds the axis). `angle` is the sweep in
degrees, in (0, 360].

`create_pattern` repeats existing body features as a `PartDesign::LinearPattern`
or `PartDesign::PolarPattern`. `originals` names the features to repeat (they
must live in the body); `occurrences` is the total count including the original
(>= 2). A linear pattern takes `direction` -- a `{"object": sketch,
"subelement": "H_Axis"/"V_Axis"/"EdgeN"}` reference -- and a positive `length`
(the total span; spacing is `length / (occurrences - 1)`). A polar pattern takes
`axis` -- the same kind of reference, e.g. a sketch `N_Axis` -- and an `angle`
in (0, 360]. The pattern chains from the body's current Tip; features that sit
on the base solid keep it a single solid.

## Sketches

`create_sketch` builds a `Sketcher::SketchObject` from a declarative spec in one
transaction. Each `geometry` entry has a `type`:

- `{"type": "line", "start": [x, y], "end": [x, y]}`
- `{"type": "circle", "center": [x, y], "radius": r}`
- `{"type": "arc", "center": [x, y], "radius": r, "start_angle": a0, "end_angle": a1}`
  (angles in degrees, counter-clockwise).

Each `constraints` entry binds geometries by index (`geo`/`geo1`/`geo2`, where
`-1` is the sketch origin) and point position (`pos`/`pos1`/`pos2`: 1 start,
2 end, 3 centre): `coincident {geo1, pos1, geo2, pos2}`, `horizontal`/`vertical
{geo}`, `parallel`/`perpendicular`/`equal {geo1, geo2}`, `tangent {geo1, geo2}`
(optionally with `pos1`/`pos2`), `distance`/`distanceX`/`distanceY`
(`{geo, pos1, pos2, value}` for two points on one geometry or
`{geo1, pos1, geo2, pos2, value}` for two geometries), and `radius`/`diameter
{geo, value}`. The reply reports the solver status, the degrees of freedom and
whether the sketch is fully constrained; a non-zero solver status carries a
warning about redundant or conflicting constraints. An optional `attachment`
(`{"object": name, "subelement": "Face1" or "", "map_mode": "FlatFace"}`) maps
the sketch onto a plane or face. The optional `body_name` places the sketch
inside a `PartDesign::Body`, which is what Part Design features expect as a
profile (see Part Design above).

## Assemblies and placements

`create_assembly` creates an `App::Part` container; `members` names existing
objects to move into it, resolved before anything is created so a bad name
fails without leaving an empty assembly. `create_link` creates an `App::Link`
placed copy of an object (the link tracks its source); `position` is
`[x, y, z]`, `rotation` is `{"axis": [x, y, z], "angle": <degrees>}` and
`scale` is a uniform positive factor. `set_placement` sets any object's
Placement, keeping unspecified parts as they were, so it can move or turn an
object without resetting the other; at least one of `position`/`rotation` is
required and the reply reports the resulting placement.

Assembly joints work with FreeCAD 1.1's Assembly workbench
(`Assembly::AssemblyObject`, created with `create_object`). `create_joint`
connects two references — each `{"object", "element", "vertex"}` locates the
joint coordinate system on an object (e.g. Face1 at Vertex1) — and
pre-solves the parts so the coordinate systems meet; `ground_component`
fixes one component; `solve_assembly` runs the solver so the ungrounded
parts satisfy the joints; `list_joints` inventories joints and grounded
components. The joint tools need the FreeCAD GUI (RPC running inside
FreeCAD); creating, grounding and solving are blocked in restricted mode,
the inventory stays read-only.

`auto_mate` is the one-call assembly helper: it takes two element
references — `{"object", "element"}`, the element being a Face, Edge or
Vertex name (an optional `vertex` key overrides the derived attachment
point) — classifies the geometry, infers a compatible joint type
(cylinder+cylinder or circle+circle -> Revolute, plane+plane,
cylinder+plane -> Fixed, sphere+sphere -> Ball, vertex+vertex -> Fixed;
Revolute needs parallel axes), creates the joint and solves the assembly.
Without an explicit `vertex` the attachment point is the element's
canonical joint-system origin (circle centre, face centre of gravity,
cylinder axis point, sphere centre); `joint_type` overrides the inference
and `name` defaults to `AutoMate_<obj1>_<obj2>`. Ground one component
first for predictable movement. The joint is reported with its inferred
type, the resolved references and the element kinds; a failed solve keeps
the created joint and reports it. Like the rest of the joint family it is
blocked in restricted mode.

## Measurements

`get_mass_properties` reports per-object volume, area, centre of mass, bounding
box, validity/closure flags, solid/face/edge/vertex counts and the 3x3 matrix of
inertia for every object with a Shape (or a selected subset). Mass itself needs
a material density, which documents do not carry by default; derive it as
volume x density. With `check_interference: true` every pair of measured shapes
is checked for overlap and interfering pairs are reported with their shared
volume and minimum distance — the check is O(n^2), so keep the selection small.

`check_interference` compares every pair of the named objects (at least two)
and reports only the overlapping pairs with their shared volume and minimum
distance — the standalone counterpart of the `check_interference: true` option
of `get_mass_properties`. `inspect_model` returns a read-only model report:
every object with its type, volume, bounding box and validity flag, the
interfering solid pairs, plus the drawing pages and FEM analyses present.
`export_bom` collects the document's solids into a bill of materials (grouped
by label, volumes summed) and writes it as a CSV on the FreeCAD machine.

`get_undo_state` reports how many undo and redo steps a document has, the
newest labels, whether the document records undo at all and whether a
transaction is still open. `undo`/`redo` walk that history, one recorded
transaction per step, and recompute afterwards. FreeCAD records history per
transaction, so a single step can revert several objects at once; the label it
reports is FreeCAD's own.

Three limits are worth knowing before relying on `undo`:

- It only reverts changes that are **already committed**. Work still inside an
  open transaction is untouched — FreeCAD does not refuse an undo across one,
  it records a half-applied step, so the tool refuses first and says so.
  `execute_code(rollback=True)` is the tool for that case.
- FreeCAD records history **per transaction**, and a document with `UndoMode`
  off records nothing at all. A headless document starts with `UndoMode` off,
  so drive headless edits through transactions or the history stays empty;
  `get_undo_state` reports this rather than letting an empty history look like
  "nothing happened yet".
- FreeCAD's undo does not cover everything: object type changes and some
  document-level settings are not recorded. Verify the result instead of
  assuming it was restored.

A multi-step call that fails part-way reports how many steps it did apply, so a
partial rollback is never mistaken for a no-op.

The design-table family turns a spreadsheet into the single source of truth for
a model. `create_design_table` lays out named parameters as aliased cells (name
in column A, value in column B), `bind_expressions` points object properties at
them with FreeCAD expressions (`DesignTable.length`) in one atomic transaction,
`set_spreadsheet` changes the values, and `regenerate` recomputes the document
so every bound object refreshes. `diff_design` previews a change instead of
committing it: it applies the new values, measures the affected objects, then
restores the originals and reports the volume, bounding-box and placement
deltas — so you can see "what if I double the length?" before doing it.

Two things to know: FreeCAD refreshes expression-bound geometry only on a
*document* recompute, so a spreadsheet write alone will not move the model —
call `regenerate` (or any tool that recomputes) afterwards. And FreeCAD clamps
some values, so a negative length will not shrink a box below zero; `diff_design`
reports the geometry that actually resulted, not the requested intent.

`parameter_study` runs design-table experiments instead of a single preview:
`mode="variants"` studies a list of named parameter changes, `mode="sweep"`
varies one parameter over a list of values. Every experiment is independent --
all cells the study touches are reset to their baseline before an experiment
applies its own changes, so values never leak between experiments -- and the
table is restored exactly once at the end, so a long sweep pays one restore
instead of one per experiment. Per object each experiment reports the volume
before/after/delta and the resulting validity; a failing experiment is
recorded in its entry and does not abort the study.

`diff_models` compares the current state of a document against a reference —
another open document, or an FCStd file loaded from disk — and reports what
changed: volume, bounding-box and placement deltas for every object present on
both sides, plus added, removed and renamed lists. An added object whose
geometry and type exactly match a removed one is reported as a rename instead
of a deletion plus a creation, so renaming a box does not read as two
structural changes. Both documents are recomputed first so the measurements
reflect the current parameters; neither document is modified. The reference is
the "before" state: `volume_before` is measured on it and `volume_after` on
the compared document. Comparing against a file is filesystem access and stays
out of restricted mode, like `import_file`.

`validate_drawing` runs the checks a draughtsman makes by eye over TechDraw
pages, without touching the document: views whose footprint falls outside the
page, views whose footprints overlap, views left orphaned by a deleted source
object, dimensions that no longer resolve or measure, title-block fields left
empty, and BOM tables that no longer match the document's solids. Projected
views are checked exactly — TechDraw view geometry is view-local, centred on
the view origin, with the scale and rotation already applied — while
annotations and spreadsheet tables fall back to a centre-point check. Pass
`page` to check one page; every page is checked when it is omitted.

`check_mesh` and `repair_mesh` report and fix the health of `Mesh::Feature`
objects. `check_mesh` is read-only and reports per mesh the solidity,
non-manifold facets, self-intersections, connected components, volume and
bounding box; several connected components are reported but are not a defect
-- an assembly mesh legitimately has them. `repair_mesh` runs structural
cleanup first (duplicate points/facets, invalid indices, degenerations --
no-ops on healthy meshes), then removes non-manifold facets when present and
fills holes with at most `max_hole_edges` boundary edges when the mesh is
open. The whole repair is one undoable transaction and reports per-object
before/after statistics. Self-intersections are reported, never repaired:
FreeCAD's fix deletes every facet involved in an intersection, which
destroys overlapping bodies, so the check report is the safe output there.

`heal_shape` diagnoses the document's static `Part::Feature` shapes --
validity, closedness, topology counts, volume and area -- and repairs what
it safely can. An invalid shape is offered OCCT's `fix` on a copy, and the
repair is accepted only when it keeps the geometry: if faces, area or
volume collapse, the repair is rejected and the original shape is kept
(probing showed `fix` collapsing an unrepairable solid from five faces to
one). Parametric features (`Part::Box`, booleans) are not healed -- their
shapes regenerate from parameters on recompute -- and an open shell counts
as a defect only inside a solid, since surface models are legitimately
open.

`audit_model` runs every read-only validator over the document in one pass
-- shape diagnosis (validity, closedness, topology, no repair), mesh
health, drawing design rules, pairwise interference and a model overview --
and aggregates the results into a single severity report. Findings are
`error` (the model is untrustworthy), `warning` (suspicious but
legitimate) or `info` (empty title-block fields), and the verdict is
`pass`, `warn` or `fail`. A failing sub-check is reported as a finding
instead of aborting the audit; nothing is modified.

`check_printability` and `slice_model` cover the path from model to printer.
`check_printability` tessellates every selected solid (or reads an existing
mesh) and reports what a slicer cares about: mesh health, the bed contact
area, the downward overhang area beyond `overhang_angle` degrees from
vertical -- facets resting on the plate are excluded, so a flat bottom never
counts -- and the sampled wall thickness (min/median/max) by inward ray
marching from facet centroids, about 9 ms per sample, so
`max_thickness_samples` bounds the cost. The verdict is `fail` for broken
meshes or walls under `min_wall_thickness`, `warn` for overhangs, parts
with no bed contact or multiple components, and `pass` otherwise.
`slice_model` cuts one solid with a horizontal plane using
`Part.Shape.slice` -- exact geometry, not a tessellation -- and writes the
section wires as DXF (R12 line entities on a `SLICE` layer) or SVG
(polylines, y-axis flipped for screen coordinates); nested wires are
resolved with even-odd containment, so the reported area subtracts holes
from the outline. Both are read-only for the document; the slice file is
written on the FreeCAD machine.

`measure_distance` reports the minimum distance between two object shapes plus
the closest point pairs (a planar gap can yield several pairs). `measure_angle`
reports the angle in degrees between two objects: by default between the
normals of each object's first face, or between explicit sub-elements passed
as `sub1`/`sub2` (`"Face2"`/`"Edge3"`, 0-based) — faces contribute their
normal, edges their tangent. Both are read-only.

## File import and export

`import_file` reads STEP (.step/.stp), IGES (.iges/.igs), BREP (.brep), DXF
(.dxf), STL (.stl), OBJ (.obj), 3MF (.3mf) or PLY (.ply) from the FreeCAD
machine into an open document; CAD formats import as Part objects, DXF imports
as 2D Draft geometry (lines, circles, arcs) plus its layers, and mesh formats
as Mesh objects. `export_objects` writes selected objects back to a file of
the same families: STEP/IGES/BREP require Part shapes; STL/OBJ/3MF accept Mesh
objects and also mesh Part shapes automatically (linear deflection 0.1 mm).
`format` overrides the extension inferred from the path. Both tools report the
file path and size; the files live on the FreeCAD machine, not on the MCP
client.

`export_validate` checks that an export pipeline is trustworthy: every
selected object is exported to a temporary file and imported back into a
scratch document, then compared against the original -- volume, solid count,
bounding box and validity for STEP/BREP, volume for STL/OBJ/3MF. CAD files
are read back with `Part.insert` so a multi-solid compound returns
one-for-one; IGES is rejected because the format does not reliably preserve
solids. Tolerances default to 0.5% for CAD (round-trips are exact to machine
precision) and 5% for meshes (tessellation error grows for small curved
parts); the scratch document and the temporary files are cleaned up, and the
original document is not modified.

`dxf_to_solid` turns a DXF drawing into 3D geometry: connected edges form
contours, closed contours become faces (nested faces are subtracted as holes),
and the faces are extruded along +Z into `Part::Feature` solids. The imported
2D edge objects are removed, so the document keeps only the solids; open
contours are skipped and counted in the reply.

`export_dxf` writes document objects back to a DXF file on the FreeCAD
machine (Draft geometry and Part wires/edges become DXF entities); `path` is
absolute, document-relative, or omitted for a temporary file whose path is
reported back.

## Spreadsheets and expressions

`get_spreadsheet` returns every used cell with its evaluated value (formula
cells report their result), the stored formula text and the cell alias.
`set_spreadsheet` writes a `{address_or_alias: value}` mapping; values starting
with `=` are stored as formulas, and the reply reports the evaluated value of
every updated cell.

`set_expression` binds an object property through FreeCAD's expression engine
so it recomputes when its references change — a spreadsheet cell alias can be
used as a plain name (`"width / 2"`), or qualified with the object name
(`"Sheet.width / 2"`); properties of other objects are referenced by name
(`"Box.Length"`). An empty expression clears the binding.

## Document lifecycle

`save_document` writes a document back to its existing file; `save_document_as`
saves it under a new name (existing files are overwritten without asking);
`close_document` closes it — unsaved changes are lost, there is no confirmation
dialog over RPC, so save first when the work must be kept. `reload_document`
(the existing tool) re-reads a file changed outside the GUI process.

## Search, arrays and appearance

`find_objects` is a read-only query: it returns every object matching all the
provided filters (exact `type_id`, a `name_contains` substring, `has_shape`,
`volume_min`/`volume_max`) and reports the total count and whether `limit`
truncated the results. Objects without a Shape are excluded once a volume
filter is set.

`create_array` builds a `use_link=False` Draft array — a plain
`Part::FeaturePython` object that boolean operations can consume directly.
Linear arrays take per-axis `count_x`/`count_y`/`count_z` and 3-number
`spacing_*` vectors; polar arrays take `count`, `angle` in degrees and an
optional `center`. `fuse=True` merges the copies into a single solid. The base
object is left untouched.

`set_appearance` changes an object's ViewObject — `color` (RGB or RGBA,
components 0-1), `transparency` (0-100), `line_color` and `line_width`; at
least one field is required. ViewObject exists only in the FreeCAD GUI
process, so this tool reports an error for headless documents, and geometry is
never touched.

## Node pool

When the server runs with a node registry (`--nodes` / `FREECAD_MCP_NODES`),
work is spread across several FreeCAD nodes: document affinity keeps a
document on its owner, and document-less work goes to the node with the best
benchmark/weight/load score. `list_nodes`, `add_node`, `remove_node`,
`benchmark_node`, `pool_status`, `submit_pool_task` and
`get_pool_task_status` manage and use the pool. The pool coordinates tasks, not
a shared file — see [Node pool](node-pool.md) for the registry format, routing,
benchmarks and the multi-instance launcher.

## Property and error contracts

Rotation angles in property input and output are in degrees (protocol 2).
Dictionaries and null values retain their JSON types. Object links use internal
object names; subelement links use `[object_name, [subelement, ...]]`.

Missing documents and objects are errors, not empty query results. Failed edits
roll back their transaction, including when undo was initially disabled. A failed
rollback explicitly reports that changes may remain. Creation failures remove
new objects; objects created successfully but invalid after recompute remain
available for inspection as reported in the error.

Mesh creation rejects unknown properties and requires a successful mesher run
with nonempty elements. Mesh `Shape` links and legacy `Part`/`ElementSizeMax/Min`
aliases are accepted by both creation and editing.

`get_task_status(task_id)` retrieves a GUI operation after a timeout without
waiting for the GUI. Omit the ID to list pending and recently completed tasks.
In recorded results, integers outside XML-RPC's signed 32-bit range are returned
as exact decimal strings so they cannot prevent status polling.
See [execution lifecycle and outcomes](execution.md#listener-readiness-and-operation-outcomes).
