"""Native model-diff checks against real FreeCAD (headless).

The diff helper only reads the documents (plus a settling recompute), so this
script drives it through the full report shape: changed volume, rename
pairing, the objects filter, a placement move, identical models, and a saved
FCStd file reopened as the reference.
"""

import importlib.util
from pathlib import Path

import FreeCAD as App

spec = importlib.util.spec_from_file_location(
    "native_model_diff", str(Path(ADDON_PATH) / "rpc_server/model_diff.py"))
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


def make_box(doc, name, length, width=5.0, height=2.0):
    box = doc.addObject("Part::Box", name)
    box.Length = length
    box.Width = width
    box.Height = height
    return box


current = App.newDocument("native_model_diff_cur")
reference = App.newDocument("native_model_diff_ref")
try:
    make_box(current, "Box", 20.0)
    make_box(current, "New", 7.0)
    make_box(reference, "Box", 10.0)
    make_box(reference, "Original", 7.0)
    current.recompute()
    reference.recompute()

    # --- changed volume, rename pairing, and the report shape ---
    result = module.diff_models(current, reference)
    assert result["success"] is True, result
    assert result["identical"] is False, result
    assert result["document"] == "native_model_diff_cur", result
    assert result["reference"] == {"kind": "document",
                                   "name": "native_model_diff_ref"}, result

    summary = result["summary"]
    assert summary["compared"] == 1, summary
    assert summary["changed"] == 1, summary
    # "New" and "Original" are the same box under different names: the diff
    # reports them as a rename instead of an add plus a remove.
    assert summary["added"] == 0, summary
    assert summary["removed"] == 0, summary
    assert summary["renamed"] == 1, summary
    assert result["renamed"] == [{"from": "Original", "to": "New",
                                  "type_id": "Part::Box"}], result["renamed"]

    entry = next(o for o in result["objects"] if o["name"] == "Box")
    assert entry["changed"] is True, entry
    assert abs(entry["volume_before"] - 100.0) < 1e-6, entry
    assert abs(entry["volume_after"] - 200.0) < 1e-6, entry
    assert abs(entry["volume_delta"] - 100.0) < 1e-6, entry
    assert entry["valid_after"] is True, entry

    # --- the objects filter limits the comparison ---
    result = module.diff_models(current, reference, objects=["Box"])
    assert [o["name"] for o in result["objects"]] == ["Box"], result
    assert result["renamed"] == [], result
    assert result["added"] == [] and result["removed"] == [], result

    # --- unknown filter names are rejected ---
    try:
        module.diff_models(current, reference, objects=["Ghost"])
    except ValueError as exc:
        assert "Ghost" in str(exc), exc
    else:
        raise AssertionError("unknown objects should be rejected")

    plain = App.newDocument("native_model_diff_plain")
    try:
        make_box(plain, "Box", 10.0)
        plain.recompute()

        # --- a placement move is reported without touching the volume ---
        moved = App.newDocument("native_model_diff_moved")
        try:
            make_box(moved, "Box", 10.0)
            moved.recompute()
            moved.getObject("Box").Placement.Base.x = 5.0
            result = module.diff_models(moved, plain)
            assert result["summary"]["changed"] == 1, result
            entry = result["objects"][0]
            assert entry["placement_changed"] is True, entry
            assert entry["bbox_changed"] is True, entry
            assert abs(entry["volume_delta"]) < 1e-6, entry
            assert entry["changed"] is True, entry
        finally:
            App.closeDocument(moved.Name)

        # --- identical models report identical ---
        twin = App.newDocument("native_model_diff_twin")
        try:
            make_box(twin, "Box", 10.0)
            twin.recompute()
            result = module.diff_models(twin, plain)
            assert result["identical"] is True, result
            assert result["summary"]["changed"] == 0, result
        finally:
            App.closeDocument(twin.Name)
    finally:
        App.closeDocument(plain.Name)

    # --- a saved FCStd file works as the reference document ---
    fcstd = "/tmp/native_model_diff_ref.FCStd"
    try:
        reference.saveAs(fcstd)
        App.closeDocument(reference.Name)
        reopened = App.openDocument(fcstd)
        try:
            result = module.diff_models(current, reopened)
            assert result["reference"] == {"kind": "document",
                                           "name": "native_model_diff_ref"}, result
            assert result["summary"]["compared"] == 1, result
            entry = next(o for o in result["objects"] if o["name"] == "Box")
            assert abs(entry["volume_after"] - 200.0) < 1e-6, entry
            assert entry["changed"] is True, entry
        finally:
            App.closeDocument(reopened.Name)
    finally:
        Path(fcstd).unlink(missing_ok=True)
finally:
    for doc_name in list(App.listDocuments()):
        if doc_name.startswith("native_model_diff"):
            App.closeDocument(doc_name)

print("NATIVE_MODEL_DIFF_OK")