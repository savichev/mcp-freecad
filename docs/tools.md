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
| `edit_object` | Edit an object's properties. |
| `delete_object` | Delete an object from a document. |
| `get_objects` | Get all objects in a document. |
| `get_object` | Get one object in a document. |
| `find_objects` | Search objects by type, name, shape, or volume. |
| `get_view` | Get a screenshot of the active view. |
| `set_appearance` | Set an object's colour, transparency, line colour and width (GUI only). |
| `get_mass_properties` | Measure shapes: volume, area, centre of mass, inertia, bounding box, optional pairwise interference. |
| `create_drawing_page` | Create a TechDraw drawing page with projected views of existing objects. |
| `export_drawing` | Export a TechDraw page to DXF, SVG or PDF on the FreeCAD machine. |
| `import_file` | Import STEP/IGES/BREP/STL/OBJ/3MF/PLY files into a document. |
| `export_objects` | Export document objects to STEP/IGES/BREP/STL/OBJ/3MF files. |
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

See [code execution](execution.md) for execution modes, shared script state,
background job tracking, and timeout handling.

The MCP server connects to the GUI addon on the first RPC-backed tool call.
Tool discovery and headless execution remain available when GUI RPC is unavailable.
Cancelling `execute_code_headless` terminates its subprocess and ordinary child
processes and waits for cleanup. Cancellation does not undo files already written;
children that deliberately detach from the process group may survive.

## Screenshot options

The following tools return optional screenshots: `create_object`, `create_array`,
`edit_object`, `set_appearance`, `delete_object`, `execute_code`,
`insert_part_from_library`, `get_objects`, `get_object`, `find_objects`, and
`run_fem_analysis`.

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

## Measurements

`get_mass_properties` reports per-object volume, area, centre of mass, bounding
box, validity/closure flags, solid/face/edge/vertex counts and the 3x3 matrix of
inertia for every object with a Shape (or a selected subset). Mass itself needs
a material density, which documents do not carry by default; derive it as
volume x density. With `check_interference: true` every pair of measured shapes
is checked for overlap and interfering pairs are reported with their shared
volume and minimum distance — the check is O(n^2), so keep the selection small.

## File import and export

`import_file` reads STEP (.step/.stp), IGES (.iges/.igs), BREP (.brep), STL
(.stl), OBJ (.obj), 3MF (.3mf) or PLY (.ply) from the FreeCAD machine into an
open document; CAD formats import as Part objects, mesh formats as Mesh
objects. `export_objects` writes selected objects back to a file of the same
families: STEP/IGES/BREP require Part shapes; STL/OBJ/3MF accept Mesh objects
and also mesh Part shapes automatically (linear deflection 0.1 mm). `format`
overrides the extension inferred from the path. Both tools report the file
path and size; the files live on the FreeCAD machine, not on the MCP client.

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
