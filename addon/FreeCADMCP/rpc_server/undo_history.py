"""Undo/redo of committed document changes, driven through the RPC interface.

This covers changes that are already in the undo history. Work that is still
inside an open document transaction is not touched here; ``ScriptTransaction``
owns that case (see ``script_transaction.py``).

FreeCAD records an undo entry per transaction, so a single ``undo()`` can revert
several objects at once. The reported label is FreeCAD's own, not one we set.
"""

from __future__ import annotations

from typing import Any

# A caller asks for "the last change"; the GUI-thread ceiling keeps a runaway
# loop away from the RPC timeout budget.
MAX_STEPS = 50


def _names(doc: Any, attribute: str) -> list[str]:
    try:
        return [str(name) for name in getattr(doc, attribute)]
    except Exception:
        return []


def _state(doc: Any) -> dict[str, Any]:
    return {
        "undo_mode": int(getattr(doc, "UndoMode", 0) or 0),
        "undo_count": len(_names(doc, "UndoNames")),
        "redo_count": len(_names(doc, "RedoNames")),
        "pending_transaction": bool(getattr(doc, "HasPendingTransaction", False)),
    }


def get_undo_state(doc: Any) -> dict[str, Any]:
    """Report the document's undo capacity and the most recent entries."""
    state = _state(doc)
    undo = _names(doc, "UndoNames")
    redo = _names(doc, "RedoNames")
    state.update({
        "success": True,
        "document": doc.Name,
        "undo_labels": undo[-MAX_STEPS:][::-1],
        "redo_labels": redo[-MAX_STEPS:][::-1],
    })
    # Undo is only recorded while the document records changes; say so instead
    # of letting an empty history look like "nothing happened yet".
    state["undo_recorded"] = bool(state["undo_mode"])
    return state


def _recompute(doc: Any) -> None:
    try:
        doc.recompute()
    except Exception:
        # The undo already happened; a failed recompute must not read as a
        # failed undo.
        pass


def undo(doc: Any, steps: int = 1) -> dict[str, Any]:
    """Undo the last ``steps`` recorded changes."""
    return _step(doc, "undo", steps)


def redo(doc: Any, steps: int = 1) -> dict[str, Any]:
    """Redo the last ``steps`` undone changes."""
    return _step(doc, "redo", steps)


def _step(doc: Any, direction: str, steps: int) -> dict[str, Any]:
    if not isinstance(steps, int) or isinstance(steps, bool):
        return _failure(doc, f"{direction}: steps must be an integer")
    if steps < 1 or steps > MAX_STEPS:
        return _failure(doc, f"{direction}: steps must be between 1 and {MAX_STEPS}")
    if getattr(doc, "HasPendingTransaction", False):
        return _failure(
            doc,
            "the document has an open transaction; finish or abort it first "
            "(an undo cannot cross an open transaction)",
        )
    undo_mode = int(getattr(doc, "UndoMode", 0) or 0)
    if not undo_mode:
        return _failure(
            doc,
            "the document does not record undo history (UndoMode is off); "
            "earlier changes cannot be reverted",
        )
    names_attribute = "UndoNames" if direction == "undo" else "RedoNames"
    available = len(_names(doc, names_attribute))
    if available == 0:
        return _failure(doc, f"nothing to {direction}: the {direction} history is empty")

    before = _state(doc)
    applied = 0
    labels: list[str] = []
    for _ in range(min(steps, available)):
        try:
            getattr(doc, direction)()
        except Exception as exc:
            return {
                "success": False,
                "code": "UNDO_FAILED",
                "document": doc.Name,
                "direction": direction,
                "steps_requested": steps,
                "steps_applied": applied,
                "applied_labels": labels,
                "state_before": before,
                "state_after": _state(doc),
                "error": f"{direction} stopped after {applied} step(s): "
                         f"{type(exc).__name__}: {exc}",
            }
        applied += 1
        # The label leaves the stack once the step is applied, so read the
        # newest remaining entry of the opposite stack.
        opposite = "RedoNames" if direction == "undo" else "UndoNames"
        moved = _names(doc, opposite)
        labels.append(moved[-1] if moved else "(unnamed)")

    _recompute(doc)
    return {
        "success": True,
        "document": doc.Name,
        "direction": direction,
        "steps_requested": steps,
        "steps_applied": applied,
        "applied_labels": labels,
        "state_before": before,
        "state_after": _state(doc),
    }


def _failure(doc: Any, message: str) -> dict[str, Any]:
    return {
        "success": False,
        "code": "UNDO_UNAVAILABLE",
        "document": doc.Name,
        "error": message,
        "state": _state(doc),
    }