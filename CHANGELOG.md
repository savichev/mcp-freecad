# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

This project is a fork of [neka-nat/freecad-mcp](https://github.com/neka-nat/freecad-mcp)
(MIT). Release notes below describe the changes this fork carries on top of the
upstream version they are based on.

## [0.12.0] - 2026-12-24

### Added

- `create_standard_part` — parametric standard-part generation: hex bolts, hex nuts and plain washers from `M5`..`M24` designations (ISO 4014/4017 heads, ISO 4032-style nut heights, DIN 125A washers as nominal reference tables, overridable with explicit parameters), true-involute spur gears (module, teeth, width, pressure angle, optional bore), helical compression springs (plain-ended helicoid sweeps), ball-bearing envelopes (two rings plus ball spheres on the pitch circle) and I-beam profiles. Parts are static `Part::Feature` geometry built along +Z; the reply reports the resolved parameters, volume, solid count and bounding box. Parameter errors are reported before any geometry work, and a failing generation leaves the document untouched.
- `auto_mate` — one-call assembly auto-assembly: two element references (`{"object", "element"}`, a Face/Edge/Vertex name, optional `vertex` override) are classified by geometry and a compatible joint type is inferred (cylinder+cylinder or circle+circle → Revolute with a parallel-axes check, plane+plane and cylinder+plane → Fixed, sphere+sphere → Ball, vertex+vertex → Fixed); `joint_type` overrides the inference. Without an explicit `vertex` the attachment point is the element's canonical joint-system origin (circle centre, face centre of gravity, cylinder axis point, sphere centre), the same reference shape the Assembly GUI produces on a centre click. The joint is created through the existing joint machinery (pre-solve included) and the assembly is then solved; the reply reports the inferred type, the resolved references and the element kinds, and a failed solve keeps the created joint and reports it. Ground one component first for predictable movement.
- `auto_dimension` — automatic dimensioning of a TechDraw view from its projected geometry: `diameters` places a Diameter dimension on every full circle (arcs carry no diameter), `overall` adds the width/height (DistanceX/DistanceY) between the silhouette-extreme vertices and `centers` chains centre-to-centre Distance dimensions between consecutive circles, each group independently toggleable. TechDraw creates a vertex at every circle centre, so the centre distances are true centre-to-centre measurements, and the expected value of every dimension is taken from the projected vertex/edge geometry (view units, scale-aware) — a created dimension whose `getRawValue` disagrees with its planned value is removed instead of publishing a wrong number. Dimensions that already exist are skipped, so repeating the call is idempotent, and views whose silhouette extremes are not vertices (curved or rounded outlines) skip the overall group rather than under-measure.
- `check_printability` and `slice_model` — the path from model to printer: `check_printability` tessellates every selected solid (or reads an existing mesh) and reports mesh health, the bed contact area, the downward overhang area beyond `overhang_angle` degrees from vertical (facets resting on the plate are excluded, so a flat bottom never counts) and the sampled wall thickness (min/median/max) by inward ray marching from facet centroids (~9 ms per sample, bounded by `max_thickness_samples`); the verdict is `fail` for broken meshes or walls under `min_wall_thickness`, `warn` for overhangs, parts with no bed contact or multiple components, and `pass` otherwise. `slice_model` cuts one solid with a horizontal plane via `Part.Shape.slice` — exact geometry, not a tessellation — and writes the section wires as DXF (R12 line entities on a `SLICE` layer) or SVG (polylines, y-axis flipped for screen coordinates) with hand-written output, resolving nested wires with even-odd containment so the reported area subtracts holes from the outline.

### Changed

- RPC protocol version bumped to 28, 29, 30 and 31 (one to three new methods per protocol). `create_standard_part` is blocked in restricted mode like the rest of the geometry-creating family (`dxf_to_solid`, `cam_profile`): generated parts are static non-primitive geometry. `auto_mate` is blocked like the rest of the joint family (`create_joint`, `ground_component`, `solve_assembly`): it creates and solves joints, and the solver moves parts. `auto_dimension` is blocked like the rest of the drawing family (`add_drawing_dimension`): it creates dimension objects on the page. `check_printability` is scoped read-only like `check_mesh` (a settling recompute included), and `slice_model` is scoped like `export_dxf`: it writes an export file without touching the document.

## [0.11.0] - 2026-12-24

### Added

- `audit_model` — one-pass quality audit over a whole document: shape diagnosis (validity, closedness, topology counts — no repair), mesh health (solidity, non-manifold facets, self-intersections), drawing design rules, pairwise body interference and a model overview are aggregated into a single severity report. Findings are `error` (the model is untrustworthy: invalid shapes, self-intersecting meshes, interfering bodies, unusable drawing pages), `warning` (suspicious but legitimate: open meshes and shells, drawing layout problems) or `info` (empty title-block fields), and the verdict is `pass`, `warn` or `fail`. A failing sub-check is reported as a finding instead of aborting the audit, and nothing is modified.
- `parameter_study` — design-table experiments in one call: `mode="variants"` studies a list of named parameter changes, `mode="sweep"` varies one parameter over a list of values. Every experiment is independent — all cells the study touches are reset to their baseline before an experiment applies its own changes, so values never leak between experiments — and the table is restored exactly once at the end instead of once per experiment. Per object each experiment reports the volume before/after/delta, whether anything changed and the resulting validity; a failing experiment is recorded in its entry and does not abort the study.
- `export_validate` — round-trip export fidelity: every selected object is exported to a temporary file (STEP/BREP for shapes, STL/OBJ/3MF for meshes) and imported back into a scratch document, then compared against the original — volume, solid count, bounding box and validity for CAD formats, volume for mesh formats. CAD files are read back with `Part.insert` so a multi-solid compound returns one-for-one instead of as an assembly tree with double-counted volumes; IGES is rejected because the format does not reliably preserve solids. Tolerances default to 0.5% for CAD (round-trips are exact to machine precision) and 5% for meshes (tessellation error grows for small curved parts); the scratch document and the temporary files are cleaned up and the original document is not modified.

### Changed

- RPC protocol version bumped to 27 (three new methods). `audit_model` is scoped read-only like `regenerate`: every validator it aggregates only reads, and the document is recomputed once up front so the checks see current geometry. `parameter_study` is blocked in restricted mode like the rest of the design-table family — its experiments write spreadsheet cells (restored afterwards), which is a mutation. `export_validate` is blocked like `export_objects` and `import_file` — the round-trip writes temporary files on the FreeCAD machine.

## [0.10.0] - 2026-12-23

### Added

- `diff_models` — compare a document against another open document or an FCStd file loaded from disk and report what changed: per-object volume, bounding-box and placement deltas for objects present on both sides, plus added, removed and renamed lists. An added object whose geometry and type exactly match a removed one is reported as a rename instead of a deletion plus a creation. Both documents are recomputed first so the measurements reflect the current parameters; neither document is modified. The reference side is the "before" state, so `volume_before` is measured on the reference and `volume_after` on the compared document.
- `validate_drawing` — read-only design-rule checks over TechDraw drawing pages: views falling outside the page, overlapping view footprints, views whose source object was deleted, dimensions that no longer resolve or measure, title-block fields left empty, and BOM tables that no longer match the document's solids. TechDraw view geometry is view-local, centred on the view origin, with the scale and rotation already applied, so projected views are checked exactly; annotation and spreadsheet views fall back to a centre-point check. One page or every page can be checked.
- `check_mesh` and `repair_mesh` — mesh health and conservative repair for `Mesh::Feature` objects: `check_mesh` (read-only) reports per mesh the solidity, non-manifold facets, self-intersections, connected components, volume and bounding box, and several connected components are reported but are not a defect. `repair_mesh` runs structural cleanup (duplicate points/facets, invalid indices, degenerations — verified no-ops on healthy meshes), removes non-manifold facets when present and fills holes with at most `max_hole_edges` boundary edges when the mesh is open, all in one undoable transaction with per-object before/after statistics. Self-intersections are reported, not repaired: FreeCAD's fix deletes every facet involved in an intersection, which destroys overlapping bodies, so the check report is the safe output there.
- `heal_shape` — diagnosis and guarded repair of static `Part::Feature` shapes: per object the validity, closedness, topology counts, volume and area. An invalid shape is offered OCCT's `fix` on a copy, and the repair is accepted only when it keeps the geometry — when faces, area or volume collapse the repair is rejected and the original shape is kept (probing showed `fix` collapsing an unrepairable solid from five faces to one). Parametric features (`Part::Box`, booleans) are not healed because their shapes regenerate from parameters on recompute, and an open shell counts as a defect only inside a solid — surface models are legitimately open.

### Changed

- RPC protocol version bumped to 24 (five new methods). `diff_models` is scoped (read-only compare, like `regenerate`); loading a model file for comparison is filesystem access and is refused in restricted mode, like `import_file`. `validate_drawing` is scoped too: the checks only read the pages, and the document is recomputed first so pending changes settle. `check_mesh` is scoped read-only like `regenerate`; `repair_mesh` is scoped like the other mutations and `require_mutable` confines it the same way as `edit_object` and `undo`/`redo` — mesh objects are not native primitives, so restricted mode refuses the repair. `heal_shape` is scoped like `repair_mesh` and confined by `require_mutable` the same way.

## [0.9.0] - 2026-12-21

### Added

- Parametric design table — a spreadsheet as the single source of truth for model geometry: `create_design_table` (named parameters as aliased spreadsheet cells, built in one transaction), `bind_expressions` (atomic batch binding of object properties to FreeCAD expressions such as `DesignTable.length`, rolled back as a whole on any failure), `regenerate` (recompute the document so spreadsheet-driven geometry refreshes — a sheet recompute alone leaves bound objects stale) and `diff_design` (preview a parameter change: apply, measure volume/bounding box/placement, restore, and report the geometric deltas without committing).
- Undo/redo of committed document changes: `get_undo_state` (undo/redo capacity, recent entry labels, whether the document records undo and whether a transaction is open), `undo` and `redo` (walk FreeCAD's undo history, one recorded transaction per step, then recompute). FreeCAD records history per transaction, so one step can revert several objects at once, and the reported label is FreeCAD's own. The tools refuse to run across an open transaction or on a document with `UndoMode` off instead of reporting a silent no-op, and a multi-step call that fails part-way reports how many steps it applied.

### Changed

- RPC protocol version bumped to 20 (seven new methods). The design-table tools are blocked in restricted mode like the rest of the spreadsheet/expression family; `regenerate` is scoped (it only recomputes the document). `undo`/`redo` are scoped like the other mutations and stay confined to the listener's own documents in restricted mode, while `get_undo_state` is read-only.

## [0.8.6] - 2026-12-08

### Added

- Practical batch of read-only model tools and file exports: `export_dxf` (document objects to a DXF file on the FreeCAD machine), `check_interference` (overlapping object pairs with shared volume and minimum distance), `export_bom` (the document's solids collected into a bill of materials and written as CSV) and `inspect_model` (read-only model report: objects, volumes, bounding boxes, validity, interference, drawing pages, FEM analyses).

### Changed

- RPC protocol version bumped to 18 (four new methods); the batch tools are scoped (read-only) like measurement — the DXF/BOM exports write files on the FreeCAD machine without touching the document.

### Fixed

- `import_file` (DXF) and `dxf_to_solid` no longer block on the modal DXF import dialog in the GUI: the Draft `dxfShowDialog` preference is temporarily cleared around an RPC-driven import and restored afterwards, so the GUI thread is not left waiting for a user who is not there.
- `cam_profile` no longer blocks on the modal G-code editor dialog that script post processors (fanuc, dynapath, estlcam) open in the GUI; the job's `PostProcessorArgs` now carry `--no-show-editor`, and the job/operation are built directly on the target document instead of switching the active document mid-dispatch.

## [0.8.5] - 2026-12-08

### Added

- `fem_results`: analyse the results of a solved FEM analysis (read-only) — von Mises max/min/mean with the p50/p90/p99 percentiles, the node and its position at the maximum stress, displacement statistics, the principal stress maximum and the safety factor against a yield strength; `csv_path` optionally exports the per-node table on the FreeCAD machine.

### Changed

- RPC protocol version bumped to 17 (new `fem_results` method); the tool is scoped (read-only) like measurement.

## [0.8.4] - 2026-12-08

### Added

- `cam_profile`: create a CAM profile (perimeter) operation on a solid and post it to G-code — a Path job with a Profile operation is computed by the FreeCAD CAM kernel and post processed through the named post processor ("fanuc" by default); the G-code file is written on the FreeCAD machine. The CAM workbench ships with FreeCAD, so the whole chain also works headless.

### Changed

- RPC protocol version bumped to 16 (new `cam_profile` method); the tool is blocked in restricted mode like the rest of the modelling family.

## [0.8.3] - 2026-12-08

### Added

- `create_drawing_package`: create a documented drawing package for a part in a single call — standard projected views (front/top/right/isometric) placed proportionally to the template size, the template's editable title block, a bill of materials collected from the document's solids, and an export to PDF/DXF/SVG. Any failure removes the created objects again.

### Changed

- RPC protocol version bumped to 15 (new `create_drawing_package` method); the tool is blocked in restricted mode like the rest of the drawing family.

## [0.8.2] - 2026-12-08

### Added

- `dxf_to_solid`: import a DXF file and extrude its closed regions into `Part::Feature` solids — connected edges form contours, closed contours become faces, nested faces are subtracted as holes, and the result is extruded along +Z by `height` millimetres. The imported 2D edge objects are removed, open contours are skipped and counted in the reply.

### Changed

- RPC protocol version bumped to 14 (new `dxf_to_solid` method); the tool is blocked in restricted mode like the rest of the geometry-creating family.

## [0.8.1] - 2026-12-08

### Added

- `get_view` render controls: `background` (current/white/black/transparent) and `display_mode` (shaded/wireframe/flat_lines/points). The display mode is applied to viewable objects only for the capture and restored afterwards, so the document state stays untouched.
- `fem_mesh`: generate a Gmsh volume mesh of a solid (`Fem::FemMeshGmsh`) with an element size and 1st/2nd order elements, optionally joining a `Fem::FemAnalysis` container so `run_fem_analysis` can solve it. Requires the Gmsh binary on the FreeCAD machine (FEM preferences or PATH).
- Assembly joint tools for the FreeCAD 1.1 Assembly workbench: `create_joint` (13 joint types, references as object+element+vertex, coordinate systems pre-solved), `ground_component` (fix one component), `solve_assembly` (run the assembly solver) and the read-only `list_joints`.

### Changed

- RPC protocol version bumped to 13 (the `get_active_screenshot` background/display_mode parameters, the new `fem_mesh` method and the assembly joint methods). Joint mutation tools are blocked in restricted mode like the rest of parametric modelling; `list_joints` is scoped (read-only); `fem_mesh` is blocked like the rest of the FEM family.

## [0.8.0] - 2026-12-07

### Added

- `import_file` accepts DXF (.dxf): imported through FreeCAD's bundled C++ reader as 2D Draft geometry (lines, circles, arcs) plus the drawing's layers, with no ezdxf dependency.
- `create_pattern`: repeat body features as a `PartDesign::LinearPattern` (direction reference + total span) or `PartDesign::PolarPattern` (axis reference + angle), chained into the body from its Tip.

### Changed

- RPC protocol version bumped to 12 (new `create_pattern` method); `create_pattern` is blocked in restricted mode like the rest of Part Design.

## [0.7.1] - 2026-12-07

### Fixed

- The launcher no longer mistakes the MCP server process (`freecad-mcp`) for a running FreeCAD GUI: GUI detection is now scope-based (the GUI's own `{SCOPE_UNIT}.scope`), so the on-demand start is not wrongly suppressed when an MCP server process is visible. This also makes detection per-instance for multi-host launchers.

### Added

- Multi-instance support on one host: the addon reads its RPC port from the `FREECAD_MCP_RPC_PORT` environment variable (default 9875, unchanged when unset), and the launcher forwards that port to the GUI it starts — so several FreeCAD instances can bind distinct ports instead of colliding on 9875.
- `install_addon.py --launcher` now also installs the multi-instance template unit `freecad-mcp-launcher@.service` (enabled per instance with `freecad-mcp-launcher@<N>.service` and a `~/.config/freecad-mcp/launcher-<N>.env` file).

These complete the multi-node topology announced in 0.7.0; the RPC protocol version stays 11 (the addon's RPC methods are unchanged).

## [0.7.0] - 2026-12-07

### Added

- Node pool: drive several FreeCAD nodes from one MCP server and spread work across them, enabled by a registry (`--nodes` / `FREECAD_MCP_NODES`). Document affinity keeps a document on its owner; document-less work routes by benchmark/weight/load score.
- Node tools: `list_nodes`, `add_node`, `remove_node`, `benchmark_node`, `pool_status`, `submit_pool_task`, `get_pool_task_status`.
- Asynchronous task queue with failover: `submit_pool_task` runs code through a node's `execute_code_async` (the FreeCAD GUI thread is never blocked) and moves the task to another healthy node when one becomes unreachable; a code error on a healthy node is not retried.
- Benchmark integration: `benchmark_node` imports a `benchmark_freecad.py` JSON report as a per-node capacity profile (`booleans`/`part_design`/`measurements`/`techdraw`/`meshing`).
- Multi-instance launcher template `scripts/freecad-mcp-launcher@.service` (per-instance env file) to run several isolated FreeCAD GUI instances on one host.
- Documentation: `docs/node-pool.md` + `docs/ru/node-pool.md`, a node-pool section in the tool catalogs, and a note that pool management tools are hidden in restricted mode.

The RPC protocol version stays at 11: the pool is server-side and reuses the
existing addon RPC methods (`ping`, `get_rpc_status`, `create_document`,
`execute_code_async`, `get_async_status`).

## [0.6.0] - 2026-12-07

### Added

- `create_body`: create an empty Part Design body.
- `create_pad` / `create_pocket`: extrude or cut a body profile sketch (Part::Fillet-style chaining is automatic via `body.addObject`).
- `create_revolution`: revolve a body profile sketch around a sketch axis (`axis_name` V_Axis/H_Axis/N_Axis wired to `ReferenceAxis`).
- `measure_distance`: minimum distance between two object shapes with closest points.
- `measure_angle`: angle between two objects via face normals or edge tangents, with optional 0-based `FaceN`/`EdgeN` sub-elements.
- `create_sketch` accepts `body_name` to place the sketch inside a Part Design body as a feature profile.

### Changed

- RPC protocol version bumped to 11.
- Restricted mode: Part Design tools are blocked like the rest of the parametric modelling family; inter-object measurement is scoped (read-only, like mass properties).

## [0.5.0] - 2026-12-07

### Added

- `boolean_operation`: combine, subtract or intersect solids into a new Part object (fuse/common take N shapes; cut fuses extra tools first, since `Part::Cut` is binary).
- `fillet` and `chamfer`: round or bevel solid edges from 0-based edge indices, validated against the real edge count, with a topological-naming warning in the reply.
- `add_drawing_section`: add a TechDraw section view cut from an existing drawing view.
- `add_drawing_bom`: add a bill-of-materials table to a drawing page, backed by a spreadsheet and auto-collected from the document's solids or given explicitly.

### Changed

- RPC protocol version bumped to 10.
- Restricted mode now admits boolean/fillet/chamfer results: the native Part composites they create may live in scoped documents (their properties stay read-only), while section views and BOM spreadsheets stay blocked with the rest of the drawing family.

## [0.4.0] - 2026-12-07

### Added

- `add_drawing_dimension`: add a distance/radius/diameter/angle dimension to a TechDraw view.
- `add_drawing_annotation`: add note/label annotations to a TechDraw page; multi-line text splits into one annotation per line so DXF export keeps it.
- `create_sketch`: build a 2D Sketcher sketch (lines, circles, arcs) with geometric and dimensional constraints from a declarative spec, reporting solver status, DoF and constrained state.
- `create_assembly`: create an App::Part assembly container, optionally grouping existing objects.
- `create_link`: create a placed App::Link copy of an object.
- `set_placement`: set an object's placement (position and/or rotation), keeping unspecified parts.

### Changed

- RPC protocol version bumped to 9.

## [0.3.0] - 2026-12-07

### Added

- `find_objects`: search for objects in a document by type, name, shape, or volume.
- `create_array`: create linear and polar Draft arrays from an existing object, with an optional fuse into a single solid.
- `set_appearance`: set an object's colour, transparency, line colour and line width (GUI only).
- `set_appearance` falls back to an integer transparency value on FreeCAD builds whose ViewObject rejects a float (1.1 daily), instead of failing.

### Changed

- RPC protocol version bumped to 8.

## [0.2.0] - 2026-12-07

First release of this fork. Based on upstream neka-nat/freecad-mcp v0.1.33+ and
adds RPC protocol 7.

### Added

- TechDraw integration: `create_drawing_page` builds a drawing page with projected
  views, and `export_drawing` exports it to DXF, SVG, or PDF.
- `get_mass_properties` reports volume, area, centre of mass, bounding box, the
  matrix of inertia, and validity flags, with an optional pairwise interference
  check.
- File transfer: `import_file` (STEP/IGES/BREP/STL/OBJ/3MF/PLY) and
  `export_objects` (STEP/IGES/BREP/STL/OBJ/3MF).
- Document lifecycle: `save_document`, `save_document_as`, and `close_document`.
- Parametric tooling: `get_spreadsheet`, `set_spreadsheet`, and `set_expression`
  for spreadsheet-backed designs.
- Russian user documentation under `docs/ru/` and `README.ru.md`.
- Container image publishing to GitHub Container Registry on version tags.

### Changed

- Repository and registry links point to `savichev/mcp-freecad`.
- Package maintainer set to Alexandr Savichev.

### Fixed

- Restricted mode now blocks the `get_spreadsheet` method.
- Measurement code uses the correct `BoundBox` field names.

## [0.1.33] - upstream baseline

Imported from neka-nat/freecad-mcp v0.1.33+ (server, addon, tests, docs). See the
upstream repository for its changelog.