"""Native undo/redo checks against real FreeCAD (headless).

FreeCAD only records undo history inside an explicit transaction, and a
headless document starts with UndoMode off, so every change below is wrapped
in a transaction the way the GUI-side tools do it.
"""

import importlib.util
from pathlib import Path

import FreeCAD as App

spec = importlib.util.spec_from_file_location(
    "native_undo_history", str(Path(ADDON_PATH) / "rpc_server/undo_history.py"))
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


def change(doc, name, build, label):
    """Apply ``build`` inside a committed transaction, as the GUI tools do."""
    doc.openTransaction(label)
    try:
        build()
        doc.recompute()
        doc.commitTransaction()
    except BaseException:
        doc.abortTransaction()
        raise


doc = App.newDocument("native_undo_history")
try:
    doc.UndoMode = 1

    # --- a fresh document records nothing yet ---
    state = module.get_undo_state(doc)
    assert state["success"] is True, state
    assert state["document"] == doc.Name
    assert state["undo_count"] == 0, state
    assert state["undo_recorded"] is True, state
    assert state["pending_transaction"] is False, state

    box = doc.addObject("Part::Box", "Box")
    box.Length = 10
    doc.recompute()
    # Outside a transaction FreeCAD records nothing, so the history stays empty.
    assert module.get_undo_state(doc)["undo_count"] == 0

    change(doc, "Box", lambda: setattr(box, "Length", 20), "resize box")
    state = module.get_undo_state(doc)
    assert state["undo_count"] == 1, state
    assert state["undo_labels"] == ["resize box"], state

    # --- undo reverts it and fills the redo stack ---
    result = module.undo(doc)
    assert result["success"] is True, result
    assert result["steps_applied"] == 1, result
    assert result["applied_labels"] == ["resize box"], result
    after = module.get_undo_state(doc)
    assert after["undo_count"] == 0 and after["redo_count"] == 1, after
    assert box.Length.Value == 10, box.Length

    # --- redo puts the change back ---
    result = module.redo(doc)
    assert result["success"] is True, result
    assert box.Length.Value == 20, box.Length
    after = module.get_undo_state(doc)
    assert after["undo_count"] == 1 and after["redo_count"] == 0, after

    # --- several transactions, then a multi-step undo ---
    for index in range(3):
        change(doc, f"Plate{index}",
               lambda index=index: doc.addObject("Part::Box", f"Plate{index}"),
               f"add plate {index}")
    state = module.get_undo_state(doc)
    assert state["undo_count"] == 4, state
    result = module.undo(doc, steps=3)
    assert result["success"] is True, result
    assert result["steps_applied"] == 3, result
    assert len(result["applied_labels"]) == 3, result
    after = module.get_undo_state(doc)
    assert after["undo_count"] == 1, after
    assert after["redo_count"] == 3, after
    assert doc.getObject("Plate2") is None, "the undone objects are gone"

    # --- an empty history is reported, not silently accepted ---
    # FreeCAD's own undo() is a no-op on an empty stack, so the inventory
    # check is what turns that into an honest answer.
    assert module.undo(doc)["success"] is True
    result = module.undo(doc)
    assert result["success"] is False, result
    assert result["code"] == "UNDO_UNAVAILABLE", result
    assert "empty" in result["error"], result

    # --- out-of-range steps are refused ---
    change(doc, "Box", lambda: setattr(box, "Length", 42), "widen box")
    for steps in (0, -1, module.MAX_STEPS + 1):
        result = module.undo(doc, steps)
        assert result["success"] is False, (steps, result)
        assert "steps must be" in result["error"], result
    assert module.get_undo_state(doc)["undo_count"] == 1

    # --- an open transaction blocks the undo instead of crossing it ---
    # FreeCAD does not refuse undo() across an open transaction; it silently
    # records a half-applied step, which is why the helper refuses first.
    doc.openTransaction("native test")
    try:
        box.Length = 99
        doc.recompute()
        before = module.get_undo_state(doc)
        assert before["pending_transaction"] is True, before
        result = module.undo(doc)
        assert result["success"] is False, result
        assert "open transaction" in result["error"], result
        # The refusal changed nothing: the pending edit and the history are
        # exactly as the caller left them.
        assert box.Length.Value == 99, box.Length
        after = module.get_undo_state(doc)
        assert after["undo_count"] == before["undo_count"], after
        assert after["pending_transaction"] is True, after
    finally:
        doc.abortTransaction()
    doc.recompute()
    assert box.Length.Value == 42, box.Length

    # --- a document that records nothing has nothing to revert ---
    quiet = App.newDocument("native_undo_quiet")
    try:
        quiet.UndoMode = 0
        change(quiet, "Box", lambda: quiet.addObject("Part::Box", "Box"), "add box")
        state = module.get_undo_state(quiet)
        assert state["undo_recorded"] is False, state
        result = module.undo(quiet)
        assert result["success"] is False, result
        assert "UndoMode" in result["error"], result
    finally:
        App.closeDocument(quiet.Name)
finally:
    App.closeDocument(doc.Name)

print("NATIVE_UNDO_HISTORY_OK")