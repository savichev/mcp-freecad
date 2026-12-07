"""Transaction helpers for RPC creation and modification handlers.

``object_factory`` and ``drawings.create_page`` carry their own inline copies
of the undo-mode + rollback dance; new handlers use this helper instead of
duplicating it. On failure the transaction is aborted and any objects the
build added are removed, so a failed call never leaves partial geometry in
the document.
"""

from __future__ import annotations

from typing import Any, Callable


def run_transaction(doc: Any, label: str, build: Callable[[], dict[str, Any]]) -> dict[str, Any]:
    """Run ``build`` in a document transaction; roll back and clean up on error.

    ``build`` must return the success dictionary. The document is recomputed
    and the transaction committed only when ``build`` returns without raising.
    """
    existing = {obj.Name for obj in doc.Objects}
    undo_mode = doc.UndoMode
    try:
        if not undo_mode:
            doc.UndoMode = 1
        doc.openTransaction(label)
        try:
            result = build()
            doc.recompute()
            doc.commitTransaction()
        except BaseException:
            _rollback(doc, existing)
            raise
        return result
    finally:
        if not undo_mode:
            try:
                doc.UndoMode = undo_mode
            except Exception:
                pass


def run_modification(doc: Any, label: str, apply: Callable[[], None]) -> None:
    """Run a property-level ``apply`` in a transaction; abort on error.

    Used for edits that change existing objects rather than creating new ones
    (e.g. placement). With undo enabled the abort restores the previous state;
    with undo disabled a single property assignment that fails midway is the
    caller's problem to notice, mirroring ``edit_object_gui``'s caveats.
    """
    undo_mode = doc.UndoMode
    try:
        if not undo_mode:
            doc.UndoMode = 1
        doc.openTransaction(label)
        try:
            apply()
            doc.recompute()
            doc.commitTransaction()
        except BaseException:
            try:
                doc.abortTransaction()
            except Exception:
                pass
            try:
                doc.recompute()
            except Exception:
                pass
            raise
    finally:
        if not undo_mode:
            try:
                doc.UndoMode = undo_mode
            except Exception:
                pass


def _rollback(doc: Any, existing: set[str]) -> None:
    """Abort the open transaction and remove any objects added since ``existing``.

    With undo enabled ``abortTransaction`` already removes the created objects;
    the removal pass is then a no-op. With undo disabled abort does nothing, so
    the pass does the cleanup by name.
    """
    try:
        doc.abortTransaction()
    except Exception:
        pass
    for name in reversed([obj.Name for obj in doc.Objects]):
        if name not in existing:
            try:
                doc.removeObject(name)
            except Exception:
                pass
    try:
        doc.recompute()
    except Exception:
        pass