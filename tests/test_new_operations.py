"""Server-side operation tests for the protocol-7 tools (fake connections)."""

from typing import Any

import pytest

from freecad_mcp.operations.core import (
    close_document_operation,
    create_drawing_page_operation,
    export_drawing_operation,
    export_objects_operation,
    get_mass_properties_operation,
    get_spreadsheet_operation,
    import_file_operation,
    save_document_as_operation,
    save_document_operation,
    set_expression_operation,
    set_spreadsheet_operation,
)
from freecad_mcp.responses import ErrorResponse


class FakeConnection:
    """Records calls and replays canned RPC replies."""

    def __init__(self, replies: dict[str, Any]):
        self.replies = replies
        self.calls: list[tuple[str, tuple]] = []

    def __getattr__(self, method: str):
        replies = self.__dict__["replies"]

        def call(*args: Any) -> Any:
            self.calls.append((method, args))
            if method not in replies:
                raise AssertionError(f"unexpected RPC call: {method}")
            reply = replies[method]
            if isinstance(reply, Exception):
                raise reply
            return reply

        return call


def only_text(reply: list) -> str:
    return reply[0].text


def test_save_document_success_and_failure() -> None:
    ok = FakeConnection({"save_document": {"success": True, "document_name": "Doc",
                                           "file_name": "/tmp/a.FCStd"}})
    assert only_text(save_document_operation(ok, "Doc")) == \
        "Document 'Doc' saved to '/tmp/a.FCStd'."

    bad = FakeConnection({"save_document": {"success": False, "error": "no file",
                                            "mutation_outcome": "not_started"}})
    result = save_document_operation(bad, "Doc")
    assert isinstance(result, ErrorResponse)
    assert "no file" in result[0].text


def test_save_document_as_reports_the_new_file() -> None:
    conn = FakeConnection({"save_document_as": {"success": True, "document_name": "Doc",
                                                "file_name": "/tmp/b.FCStd"}})
    assert "saved as '/tmp/b.FCStd'" in only_text(save_document_as_operation(conn, "Doc", "/tmp/b.FCStd"))


def test_close_document_confirmation() -> None:
    conn = FakeConnection({"close_document": {"success": True, "closed_document": "Doc",
                                              "mutation_outcome": "completed"}})
    assert only_text(close_document_operation(conn, "Doc")) == "Document 'Doc' closed."


def test_mass_properties_json_and_empty_message() -> None:
    measured = {"objects": {"Box": {"Volume": 8000.0}}, "measured": ["Box"]}
    conn = FakeConnection({"get_mass_properties": {"success": True, "document": "Doc", **measured}})
    import json
    reply = get_mass_properties_operation(conn, "Doc")
    payload = json.loads(only_text(reply))
    assert payload["objects"]["Box"]["Volume"] == 8000.0
    assert payload["interference"] == []

    empty = FakeConnection({"get_mass_properties": {"success": True, "measured": [],
                                                    "message": "No objects with a Shape were found."}})
    assert "No objects with a Shape" in only_text(get_mass_properties_operation(empty, "Doc"))

    broken = FakeConnection({"get_mass_properties": {"success": False, "error": "boom"}})
    assert isinstance(get_mass_properties_operation(broken, "Doc"), ErrorResponse)


def test_mass_properties_passes_arguments_through() -> None:
    conn = FakeConnection({"get_mass_properties": {"success": True, "measured": [],
                                                   "message": "empty"}})
    get_mass_properties_operation(conn, "Doc", ["Box"], True)
    assert conn.calls == [("get_mass_properties", ("Doc", ["Box"], True))]


def test_create_drawing_page_summary() -> None:
    conn = FakeConnection({"create_drawing_page": {
        "success": True, "page_name": "Page", "template": "A3.svg",
        "views": ["Page_View"], "mutation_outcome": "completed"}})
    text = only_text(create_drawing_page_operation(conn, "Doc", "Page", "A3.svg",
                                                   [{"object_name": "Box"}]))
    assert "Drawing page 'Page' created" in text
    assert "template 'A3.svg'" in text and "Page_View" in text


def test_export_drawing_reports_path_and_size() -> None:
    conn = FakeConnection({"export_drawing": {"success": True, "format": "dxf",
                                              "path": "/tmp/p.dxf", "size": 4096,
                                              "page_name": "Page"}})
    text = only_text(export_drawing_operation(conn, "Doc", "Page", "dxf", "/tmp/p.dxf"))
    assert "'/tmp/p.dxf'" in text and "4096 bytes" in text
    assert "FreeCAD machine" in text


def test_import_file_lists_objects() -> None:
    conn = FakeConnection({"import_file": {"success": True, "document": "Doc",
                                           "path": "/tmp/in.step",
                                           "objects": [{"name": "Box", "type_id": "Part::Feature"}],
                                           "object_count": 1}})
    text = only_text(import_file_operation(conn, "Doc", "/tmp/in.step"))
    assert "Imported '/tmp/in.step'" in text and "Box" in text


def test_export_objects_summary() -> None:
    conn = FakeConnection({"export_objects": {"success": True, "path": "/tmp/out.stl",
                                              "size": 123, "format": "stl",
                                              "objects": ["Box"]}})
    text = only_text(export_objects_operation(conn, "Doc", ["Box"], "/tmp/out.stl", None))
    assert "STL" in text and "'/tmp/out.stl'" in text and "123 bytes" in text


def test_get_spreadsheet_json_and_empty_hint() -> None:
    conn = FakeConnection({"get_spreadsheet": {"success": True, "sheet": "Sheet",
                                               "cells": {"A1": {"value": 1}}}})
    import json
    payload = json.loads(only_text(get_spreadsheet_operation(conn, "Doc", "Sheet")))
    assert payload["cells"]["A1"]["value"] == 1

    empty = FakeConnection({"get_spreadsheet": {"success": True, "sheet": "Sheet", "cells": {}}})
    assert "no content" in only_text(get_spreadsheet_operation(empty, "Doc", "Sheet"))


def test_set_spreadsheet_echoes_updated_values() -> None:
    conn = FakeConnection({"set_spreadsheet": {"success": True, "sheet": "Sheet",
                                               "updated": {"A1": 1, "B1": "=A1"}}})
    text = only_text(set_spreadsheet_operation(conn, "Doc", "Sheet", {"A1": 1}))
    assert "updated" in text and "A1=1" in text


def test_set_expression_confirms_binding_and_clearing() -> None:
    conn = FakeConnection({"set_expression": {"success": True, "object": "Box",
                                              "property": "Radius", "expression": "2",
                                              "cleared": False, "value": "2.0 mm"}})
    text = only_text(set_expression_operation(conn, "Doc", "Box", "Radius", "2"))
    assert "bound to 'Box.Radius'" in text and "2.0 mm" in text

    cleared = FakeConnection({"set_expression": {"success": True, "object": "Box",
                                                 "property": "Radius", "expression": "",
                                                 "cleared": True}})
    assert "cleared" in only_text(set_expression_operation(cleared, "Doc", "Box", "Radius", ""))


@pytest.mark.parametrize("operation,method,args", [
    (save_document_operation, "save_document", ("Doc",)),
    (save_document_as_operation, "save_document_as", ("Doc", "/tmp/a.FCStd")),
    (close_document_operation, "close_document", ("Doc",)),
    (import_file_operation, "import_file", ("Doc", "/tmp/in.step")),
])
def test_rpc_exceptions_become_error_responses(operation, method, args) -> None:
    conn = FakeConnection({method: ConnectionRefusedError("addon gone")})
    result = operation(conn, *args)
    assert isinstance(result, ErrorResponse)
    assert "addon gone" in result[0].text