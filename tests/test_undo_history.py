"""Unit tests for the protocol-19 undo/redo helpers (FreeCAD stubbed)."""

import importlib.util
from pathlib import Path
import types
from typing import Any

import pytest

UNDO_PATH = (
    Path(__file__).resolve().parents[1]
    / "addon" / "FreeCADMCP" / "rpc_server" / "undo_history.py"
)
_spec = importlib.util.spec_from_file_location("_undo_history_test", UNDO_PATH)
assert _spec is not None and _spec.loader is not None
undo_history = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(undo_history)


class FakeDoc:
    """Undo model of a FreeCAD document: committed entries plus the two stacks."""

    def __init__(self, name: str = "Doc", undo_mode: int = 1,
                 undo: list[str] | None = None, redo: list[str] | None = None) -> None:
        self.Name = name
        self.UndoMode = undo_mode
        self.HasPendingTransaction = False
        self._undo = list(undo or [])
        self._redo = list(redo or [])
        self.recompute_count = 0

    @property
    def UndoNames(self) -> list[str]:
        return list(self._undo)

    @property
    def RedoNames(self) -> list[str]:
        return list(self._redo)

    def undo(self) -> None:
        if not self._undo:
            raise RuntimeError("undo: nothing to undo")
        self._redo.append(self._undo.pop())

    def redo(self) -> None:
        if not self._redo:
            raise RuntimeError("redo: nothing to redo")
        self._undo.append(self._redo.pop())

    def recompute(self) -> None:
        self.recompute_count += 1


def test_state_reports_capacity_and_newest_labels_first() -> None:
    doc = FakeDoc(undo=["a", "b", "c"], redo=["x"])
    state = undo_history.get_undo_state(doc)
    assert state["success"] is True
    assert state["undo_count"] == 3 and state["redo_count"] == 1
    assert state["undo_labels"] == ["c", "b", "a"]
    assert state["undo_recorded"] is True
    assert state["pending_transaction"] is False


def test_state_flags_a_document_that_records_nothing() -> None:
    state = undo_history.get_undo_state(FakeDoc(undo_mode=0))
    assert state["undo_recorded"] is False
    assert state["undo_count"] == 0


def test_undo_applies_one_step_and_recomputes() -> None:
    doc = FakeDoc(undo=["a", "b"])
    result = undo_history.undo(doc)
    assert result["success"] is True
    assert result["steps_applied"] == 1
    assert result["applied_labels"] == ["b"]
    assert doc.UndoNames == ["a"] and doc.RedoNames == ["b"]
    assert doc.recompute_count == 1
    assert result["state_before"]["undo_count"] == 2
    assert result["state_after"]["undo_count"] == 1


def test_undo_stops_at_the_available_history() -> None:
    doc = FakeDoc(undo=["a"])
    result = undo_history.undo(doc, steps=5)
    assert result["success"] is True
    assert result["steps_requested"] == 5
    assert result["steps_applied"] == 1


def test_undo_reports_an_empty_history_instead_of_a_silent_noop() -> None:
    result = undo_history.undo(FakeDoc())
    assert result["success"] is False
    assert result["code"] == "UNDO_UNAVAILABLE"
    assert "empty" in result["error"]


def test_undo_refuses_to_cross_an_open_transaction() -> None:
    doc = FakeDoc(undo=["a"])
    doc.HasPendingTransaction = True
    result = undo_history.undo(doc)
    assert result["success"] is False
    assert "open transaction" in result["error"]
    assert doc.UndoNames == ["a"], "an open transaction must not be touched"
    assert doc.recompute_count == 0


def test_undo_refuses_a_document_that_records_nothing() -> None:
    result = undo_history.undo(FakeDoc(undo_mode=0, undo=["a"]))
    assert result["success"] is False
    assert result["code"] == "UNDO_UNAVAILABLE"
    assert "UndoMode" in result["error"]


@pytest.mark.parametrize("steps", [0, -1, 51, True, "2", 1.5])
def test_undo_rejects_out_of_range_steps(steps: Any) -> None:
    result = undo_history.undo(FakeDoc(undo=["a"]), steps)
    assert result["success"] is False
    assert "steps must be" in result["error"]


def test_undo_reports_a_partial_failure_as_partial() -> None:
    doc = FakeDoc(undo=["a", "b"])

    def failing_undo() -> None:
        # The first step lands, the second one blows up mid-way.
        doc.undo()
        raise RuntimeError("coin3d exploded")

    doc.undo = failing_undo  # type: ignore[method-assign]
    result = undo_history.undo(doc, steps=2)
    assert result["success"] is False
    assert result["steps_applied"] == 0
    assert "stopped after 0 step" in result["error"]


def test_undo_survives_a_failing_recompute() -> None:
    doc = FakeDoc(undo=["a"])

    def failing_recompute() -> None:
        raise RuntimeError("recompute failed")

    doc.recompute = failing_recompute  # type: ignore[method-assign]
    result = undo_history.undo(doc)
    # The undo happened; a broken recompute must not read as a failed undo.
    assert result["success"] is True
    assert doc.UndoNames == []


def test_redo_reapplies_undone_steps() -> None:
    doc = FakeDoc(undo=["a"], redo=["b", "c"])
    result = undo_history.redo(doc, steps=2)
    assert result["success"] is True
    assert result["steps_applied"] == 2
    assert doc.UndoNames == ["a", "c", "b"]
    assert doc.RedoNames == []


def test_redo_reports_an_empty_history() -> None:
    result = undo_history.redo(FakeDoc())
    assert result["success"] is False
    assert "redo history is empty" in result["error"]


def test_helpers_never_raise_on_an_unreadable_document() -> None:
    class Broken:
        Name = "Broken"
        UndoMode = 1
        HasPendingTransaction = False

        @property
        def UndoNames(self) -> Any:
            raise RuntimeError("gone")

        def undo(self) -> None:
            raise RuntimeError("gone")

    # The inventory read fails, so the step is refused rather than crashing.
    result = undo_history.undo(Broken())  # type: ignore[arg-type]
    assert result["success"] is False
    assert undo_history.get_undo_state(Broken())["undo_count"] == 0  # type: ignore[arg-type]