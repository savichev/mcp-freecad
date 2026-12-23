"""Parametric design table: a spreadsheet that drives model geometry.

The workflow this module supports turns a FreeCAD document into a
parametric model with a single source of truth:

1. ``create_design_table`` lays out named parameters as aliased spreadsheet
   cells (name in column A, value in column B).
2. ``bind_expressions`` binds object properties to those parameters with
   FreeCAD expressions (``DesignTable.length``), atomically.
3. Changing a parameter value (``set_spreadsheet``) and ``regenerate``
   rebuilds every bound object on the next document recompute.
4. ``diff_design`` previews a parameter change -- apply, measure, restore --
   so the caller sees the geometric effect without committing to it.

FreeCAD records spreadsheet-driven geometry changes only when the *document*
is recomputed; recomputing the sheet alone leaves dependent objects stale.
``regenerate`` is the explicit "settle the document" step for that reason.
"""

from __future__ import annotations

import re
from typing import Any

from rpc_server.sheets import _coerce_value
from rpc_server.transaction import run_transaction

# FreeCAD object names and spreadsheet aliases both have to read as plain
# identifiers, because expressions reference them as ``Name.alias``.
_IDENTIFIER = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")

# Tolerance for comparing restored geometry against the pre-experiment
# baseline; OCCT volumes carry float noise well above exact equality.
_RESTORE_TOLERANCE = 1e-6

# A study runs one apply-measure cycle per experiment; the cap keeps a huge
# sweep from pinning the GUI thread for minutes.
_MAX_STUDIES = 100


def _validate_identifier(value: Any, what: str) -> str:
    if not isinstance(value, str) or not _IDENTIFIER.match(value):
        raise ValueError(
            f"{what} must be a plain identifier (letters, digits, underscore, "
            f"not starting with a digit): {value!r}"
        )
    return value


def _require_sheet(doc: Any, name: str | None) -> Any:
    """Resolve a spreadsheet by name, or the document's only one."""
    if name is not None:
        sheet = doc.getObject(name)
        if sheet is None or sheet.TypeId != "Spreadsheet::Sheet":
            raise ValueError(f"Sheet '{name}' not found in document '{doc.Name}'.")
        return sheet
    sheets = [o for o in doc.Objects if o.TypeId == "Spreadsheet::Sheet"]
    if len(sheets) == 1:
        return sheets[0]
    if not sheets:
        raise ValueError(f"Document '{doc.Name}' has no spreadsheet.")
    raise ValueError(
        "Document has several spreadsheets; name one: "
        + ", ".join(s.Name for s in sheets)
    )


def create_design_table(
    doc: Any, name: str, parameters: dict[str, Any],
) -> dict[str, Any]:
    """Create an aliased parameter sheet: column A names, column B values.

    Every parameter becomes a spreadsheet alias on its value cell, so a bound
    expression references it as ``<name>.<alias>``. The whole layout is built
    in one transaction; a failure leaves no partial sheet behind.
    """
    _validate_identifier(name, "Table name")
    if doc.getObject(name) is not None:
        raise ValueError(
            f"An object named '{name}' already exists in document '{doc.Name}'."
        )
    if not isinstance(parameters, dict) or not parameters:
        raise ValueError("parameters must be a non-empty {alias: value} object")
    for alias in parameters:
        _validate_identifier(alias, "Parameter alias")

    prepared: list[tuple[str, str]] = []  # (alias, coerced value)
    for alias, value in parameters.items():
        prepared.append((alias, _coerce_value(value)))

    def build() -> dict[str, Any]:
        sheet = doc.addObject("Spreadsheet::Sheet", name)
        cells: dict[str, dict[str, Any]] = {}
        for row, (alias, value) in enumerate(prepared, start=1):
            address = f"B{row}"
            sheet.set(f"A{row}", alias)
            sheet.set(address, value)
            sheet.setAlias(address, alias)
            cells[alias] = {"cell": address, "value": value}
        sheet.recompute()
        return {
            "success": True,
            "sheet": sheet.Name,
            "expression_prefix": f"{sheet.Name}.",
            "parameters": cells,
            "mutation_outcome": "completed",
        }

    return run_transaction(doc, f"Create design table {name}", build)


def bind_expressions(doc: Any, bindings: list[Any]) -> dict[str, Any]:
    """Bind object properties to expressions in one atomic transaction.

    Each binding is ``{"object": name, "property": path, "expression": expr}``;
    an empty expression clears the binding. Every object is resolved before
    anything is applied, and any failure aborts the whole batch, so a document
    is never left half-bound.
    """
    if not isinstance(bindings, list) or not bindings:
        raise ValueError("bindings must be a non-empty list of binding objects")

    normalized: list[dict[str, str]] = []
    for index, binding in enumerate(bindings):
        if not isinstance(binding, dict):
            raise ValueError(f"Binding {index} must be an object")
        obj_name = binding.get("object")
        property_path = binding.get("property")
        expression = binding.get("expression")
        if not isinstance(obj_name, str) or not obj_name:
            raise ValueError(f"Binding {index}: 'object' must be a non-empty name")
        if doc.getObject(obj_name) is None:
            raise ValueError(
                f"Binding {index}: object '{obj_name}' not found in "
                f"document '{doc.Name}'."
            )
        if not isinstance(property_path, str) or not property_path:
            raise ValueError(f"Binding {index}: 'property' must be a non-empty path")
        if not isinstance(expression, str):
            raise ValueError(f"Binding {index}: 'expression' must be a string")
        normalized.append({
            "object": obj_name,
            "property": property_path,
            "expression": expression,
        })

    failure: dict[str, Any] = {}

    def build() -> dict[str, Any]:
        for index, binding in enumerate(normalized):
            obj = doc.getObject(binding["object"])
            try:
                if binding["expression"].strip():
                    obj.setExpression(binding["property"], binding["expression"])
                else:
                    obj.clearExpression(binding["property"])
            except Exception as exc:
                failure["index"] = index
                failure["error"] = f"{type(exc).__name__}: {exc}"
                raise
        return {
            "success": True,
            "count": len(normalized),
            "bindings": normalized,
            "mutation_outcome": "completed",
        }

    try:
        return run_transaction(doc, f"Bind {len(normalized)} expression(s)", build)
    except Exception as exc:
        return {
            "success": False,
            "code": "BIND_FAILED",
            "failed_index": failure.get("index"),
            "error": failure.get("error", str(exc)),
            "mutation_outcome": "rolled_back",
        }


def regenerate(doc: Any) -> dict[str, Any]:
    """Recompute the document and report how many objects were updated.

    Spreadsheet-driven geometry only refreshes on a *document* recompute; a
    sheet recompute alone leaves bound objects stale. A return of 0 means the
    document was already up to date.
    """
    try:
        recomputed = doc.recompute()
    except Exception as exc:
        return {
            "success": False,
            "code": "RECOMPUTE_FAILED",
            "document": doc.Name,
            "error": f"{type(exc).__name__}: {exc}",
        }
    return {
        "success": True,
        "document": doc.Name,
        "recomputed": int(recomputed) if isinstance(recomputed, int) else 0,
    }


def _measure(obj: Any) -> dict[str, Any]:
    """Snapshot the geometry-relevant state of one object."""
    snapshot: dict[str, Any] = {"name": obj.Name}
    shape = getattr(obj, "Shape", None)
    if shape is not None:
        try:
            box = shape.BoundBox
            snapshot["volume"] = shape.Volume
            snapshot["bbox"] = [box.XMin, box.YMin, box.ZMin,
                                box.XMax, box.YMax, box.ZMax]
            snapshot["valid"] = shape.isValid()
        except Exception:
            snapshot["volume"] = None
            snapshot["bbox"] = None
            snapshot["valid"] = None
    else:
        snapshot["volume"] = None
        snapshot["bbox"] = None
        snapshot["valid"] = None
    try:
        placement = obj.Placement
        rotation = placement.Rotation.Q
        snapshot["placement"] = [placement.Base.x, placement.Base.y, placement.Base.z,
                                 rotation[0], rotation[1], rotation[2], rotation[3]]
    except Exception:
        snapshot["placement"] = None
    return snapshot


def _numbers_close(before: Any, after: Any) -> bool:
    if before is None or after is None:
        return before is after
    if isinstance(before, (list, tuple)):
        return len(before) == len(after) and all(
            _numbers_close(a, b) for a, b in zip(before, after)
        )
    return abs(float(before) - float(after)) <= _RESTORE_TOLERANCE


def _changed(before: dict[str, Any], after: dict[str, Any]) -> bool:
    return (
        not _numbers_close(before.get("volume"), after.get("volume"))
        or not _numbers_close(before.get("bbox"), after.get("bbox"))
        or not _numbers_close(before.get("placement"), after.get("placement"))
    )


def diff_design(
    doc: Any,
    changes: dict[str, Any],
    table: str | None = None,
    objects: list[str] | None = None,
) -> dict[str, Any]:
    """Preview parameter changes: apply, measure, restore, and report deltas.

    The change is written to the design table, the document recomputed, the
    named objects measured, then the original cell contents are restored and
    the document recomputed again -- so the document is left exactly as it
    was. ``changes`` maps parameter aliases to new values; ``objects`` limits
    the measurement to named objects (default: every object with a shape).

    FreeCAD clamps some values (a negative length will not shrink a box below
    zero), so the report describes the geometry that actually resulted, not
    the requested intent.
    """
    sheet = _require_sheet(doc, table)
    if not isinstance(changes, dict) or not changes:
        raise ValueError("changes must be a non-empty {alias: value} object")

    # Resolve every alias and value before touching the sheet.
    addresses: dict[str, str] = {}
    prepared: list[tuple[str, str, str]] = []  # (alias, address, value)
    for alias, value in changes.items():
        address = sheet.getCellFromAlias(alias)
        if not address:
            raise ValueError(f"'{alias}' is not a parameter of sheet '{sheet.Name}'.")
        addresses[alias] = address
        prepared.append((alias, address, _coerce_value(value)))

    if objects is None:
        targets = [o for o in doc.Objects if getattr(o, "Shape", None) is not None]
        if not targets:
            raise ValueError(f"Document '{doc.Name}' has no objects with a shape.")
    else:
        targets = []
        for name in objects:
            obj = doc.getObject(name)
            if obj is None:
                raise ValueError(f"Object '{name}' not found in document '{doc.Name}'.")
            targets.append(obj)

    # Capture the baseline and the exact cell contents needed to restore it.
    baseline = {obj.Name: _measure(obj) for obj in targets}
    originals = {address: sheet.getContents(address) for _a, address, _v in prepared}

    recompute_errors: list[str] = []
    restore_mismatches: list[str] = []
    try:
        for _alias, address, value in prepared:
            sheet.set(address, value)
        sheet.recompute()
        try:
            doc.recompute()
        except Exception as exc:
            recompute_errors.append(f"experiment recompute: {type(exc).__name__}: {exc}")
        after = {obj.Name: _measure(obj) for obj in targets}
    finally:
        # Always put the sheet back, even if the experiment raised.
        for address, contents in originals.items():
            try:
                sheet.set(address, contents)
            except Exception as exc:
                restore_mismatches.append(f"restore {address}: {type(exc).__name__}: {exc}")
        sheet.recompute()
        try:
            doc.recompute()
        except Exception as exc:
            recompute_errors.append(f"restore recompute: {type(exc).__name__}: {exc}")
        restored = {obj.Name: _measure(obj) for obj in targets}
        for name, before in baseline.items():
            if not _numbers_close(before.get("volume"), restored[name].get("volume")) or \
               not _numbers_close(before.get("bbox"), restored[name].get("bbox")):
                restore_mismatches.append(
                    f"{name}: geometry after restore differs from the baseline"
                )

    report: list[dict[str, Any]] = []
    for obj in targets:
        before, moved = baseline[obj.Name], after[obj.Name]
        volume_before, volume_after = before.get("volume"), moved.get("volume")
        delta = None
        if volume_before is not None and volume_after is not None:
            delta = volume_after - volume_before
        report.append({
            "name": obj.Name,
            "changed": _changed(before, moved),
            "volume_before": volume_before,
            "volume_after": volume_after,
            "volume_delta": delta,
            "bbox_before": before.get("bbox"),
            "bbox_after": moved.get("bbox"),
            "placement_changed": not _numbers_close(
                before.get("placement"), moved.get("placement")
            ),
            "valid": moved.get("valid"),
        })

    return {
        "success": True,
        "table": sheet.Name,
        "changes": {alias: value for alias, _address, value in prepared},
        "objects": report,
        "restored": not restore_mismatches,
        "restore_mismatches": restore_mismatches,
        "recompute_errors": recompute_errors,
        "mutation_outcome": "completed" if not restore_mismatches else "cleanup_incomplete",
    }


def _study_experiments(
    mode: str,
    sheet: Any,
    variants: list[Any] | None,
    parameter: str | None,
    values: list[Any] | None,
) -> list[tuple[str, dict[str, Any]]]:
    """Normalize the mode-specific input into (label, changes) experiments."""
    if mode == "variants":
        if not isinstance(variants, list) or not variants:
            raise ValueError(
                "variants must be a non-empty list of {name?, changes} objects"
            )
        experiments: list[tuple[str, dict[str, Any]]] = []
        for index, variant in enumerate(variants, start=1):
            if not isinstance(variant, dict):
                raise ValueError(f"Variant {index} must be an object")
            changes = variant.get("changes")
            if not isinstance(changes, dict) or not changes:
                raise ValueError(
                    f"Variant {index}: 'changes' must be a non-empty "
                    "{alias: value} object"
                )
            name = variant.get("name")
            if name is not None and (not isinstance(name, str) or not name.strip()):
                raise ValueError(f"Variant {index}: 'name' must be a non-empty string")
            label = name.strip() if isinstance(name, str) else f"Variant {index}"
            experiments.append((label, dict(changes)))
        return experiments
    if mode == "sweep":
        if not isinstance(parameter, str) or not parameter:
            raise ValueError("sweep mode requires a 'parameter' alias")
        _validate_identifier(parameter, "Sweep parameter")
        if sheet.getCellFromAlias(parameter) is None:
            raise ValueError(
                f"'{parameter}' is not a parameter of sheet '{sheet.Name}'."
            )
        if not isinstance(values, list) or not values:
            raise ValueError("sweep mode requires a non-empty 'values' list")
        return [(f"{parameter}={value}", {parameter: value}) for value in values]
    raise ValueError("mode must be 'variants' or 'sweep'")


def parameter_study(
    doc: Any,
    mode: str,
    table: str | None = None,
    variants: list[Any] | None = None,
    parameter: str | None = None,
    values: list[Any] | None = None,
    objects: list[str] | None = None,
) -> dict[str, Any]:
    """Run design-table experiments and report the geometric sensitivity.

    ``variants`` mode studies a list of named parameter changes; ``sweep``
    mode varies a single parameter over ``values``. Every experiment is
    independent -- all cells the study touches are reset to their baseline
    before an experiment applies its own changes -- and the table is
    restored exactly once at the end, so a long sweep pays one restore
    instead of one per experiment. Per object each experiment reports the
    volume before/after/delta, whether anything changed and the validity of
    the resulting geometry; a failing experiment is recorded in its entry
    and does not abort the study.
    """
    sheet = _require_sheet(doc, table)
    experiments = _study_experiments(mode, sheet, variants, parameter, values)
    if len(experiments) > _MAX_STUDIES:
        raise ValueError(
            f"a study runs at most {_MAX_STUDIES} experiments, got {len(experiments)}"
        )

    # Resolve every alias before touching the sheet, so an unknown parameter
    # fails the whole study instead of half-running it.
    addresses: dict[str, str] = {}
    for _label, changes in experiments:
        for alias in changes:
            if alias not in addresses:
                address = sheet.getCellFromAlias(alias)
                if not address:
                    raise ValueError(
                        f"'{alias}' is not a parameter of sheet '{sheet.Name}'."
                    )
                addresses[alias] = address

    if objects is None:
        targets = [o for o in doc.Objects if getattr(o, "Shape", None) is not None]
        if not targets:
            raise ValueError(f"Document '{doc.Name}' has no objects with a shape.")
    else:
        targets = []
        for name in objects:
            obj = doc.getObject(name)
            if obj is None:
                raise ValueError(f"Object '{name}' not found in document '{doc.Name}'.")
            targets.append(obj)

    baseline = {obj.Name: _measure(obj) for obj in targets}
    originals = {address: sheet.getContents(address)
                 for address in addresses.values()}

    studies: list[dict[str, Any]] = []
    restore_mismatches: list[str] = []
    recompute_errors: list[str] = []
    try:
        for label, changes in experiments:
            prepared = [(alias, addresses[alias], _coerce_value(value))
                        for alias, value in changes.items()]
            entry: dict[str, Any] = {
                "label": label,
                "changes": {alias: value for alias, _address, value in prepared},
                "objects": [],
                "error": None,
            }
            try:
                # Reset every study cell so experiments stay independent --
                # an experiment only sets its own aliases -- then apply this
                # experiment's changes.
                for address, contents in originals.items():
                    sheet.set(address, contents)
                for alias, address, value in prepared:
                    sheet.set(address, value)
                sheet.recompute()
                try:
                    doc.recompute()
                except Exception as exc:
                    entry["error"] = f"recompute: {type(exc).__name__}: {exc}"
                after = {obj.Name: _measure(obj) for obj in targets}
                for obj in targets:
                    before, moved = baseline[obj.Name], after[obj.Name]
                    volume_before = before.get("volume")
                    volume_after = moved.get("volume")
                    delta = None
                    if volume_before is not None and volume_after is not None:
                        delta = volume_after - volume_before
                    entry["objects"].append({
                        "name": obj.Name,
                        "changed": _changed(before, moved),
                        "volume_before": volume_before,
                        "volume_after": volume_after,
                        "volume_delta": delta,
                        "valid": moved.get("valid"),
                    })
            except Exception as exc:
                entry["error"] = f"{type(exc).__name__}: {exc}"
            studies.append(entry)
    finally:
        # Always put the table back, even if a study raised.
        for address, contents in originals.items():
            try:
                sheet.set(address, contents)
            except Exception as exc:
                restore_mismatches.append(
                    f"restore {address}: {type(exc).__name__}: {exc}")
        sheet.recompute()
        try:
            doc.recompute()
        except Exception as exc:
            recompute_errors.append(
                f"restore recompute: {type(exc).__name__}: {exc}")
        restored = {obj.Name: _measure(obj) for obj in targets}
        for name, before in baseline.items():
            if (not _numbers_close(before.get("volume"), restored[name].get("volume"))
                    or not _numbers_close(before.get("bbox"), restored[name].get("bbox"))):
                restore_mismatches.append(
                    f"{name}: geometry after restore differs from the baseline"
                )

    return {
        "success": True,
        "table": sheet.Name,
        "mode": mode,
        "studies": studies,
        "restored": not restore_mismatches,
        "restore_mismatches": restore_mismatches,
        "recompute_errors": recompute_errors,
        "mutation_outcome": "completed" if not restore_mismatches else "cleanup_incomplete",
    }