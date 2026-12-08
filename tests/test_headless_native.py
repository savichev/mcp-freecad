"""Opt-in native FreeCAD checks, also run by the Windows CI job."""

import asyncio
import json
import os
from pathlib import Path
import sys

import anyio
import pytest
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

from freecad_mcp.headless import run_headless

COMMAND = json.loads(os.environ.get("FREECAD_TEST_COMMAND", "null"))
pytestmark = pytest.mark.skipif(COMMAND is None, reason="set FREECAD_TEST_COMMAND to a JSON argv")


def test_native_headless_through_an_open_stdio_session() -> None:
    async def exercise() -> None:
        # A real MCP pipe remains open while FreeCADCmd runs, as in #179.
        script = (
            "from freecad_mcp import server; "
            f"server.state.freecadcmd = {COMMAND!r}; server.mcp.run()"
        )
        params = StdioServerParameters(command=sys.executable, args=["-c", script], env=dict(os.environ))
        with anyio.fail_after(90):
            async with stdio_client(params) as (read, write):
                async with ClientSession(read, write) as session:
                    await session.initialize()
                    reply = await session.call_tool("execute_code_headless", {
                        "code": "import FreeCAD, Part; print('VOLUME', Part.makeCylinder(5, 10).Volume)",
                        "timeout": 30,
                    })
                    assert not reply.isError, reply
                    assert "785.398" in str(reply), reply
    asyncio.run(exercise())


def test_native_headless_preserves_partial_output() -> None:
    reply = run_headless("print('BEFORE_FAILURE'); raise ValueError('native test')", 30, COMMAND)
    assert not reply["success"], reply
    assert "BEFORE_FAILURE" in reply["output"] and "ValueError" in reply["output"]


def test_native_fem_repeated_solve_and_atomic_creation() -> None:
    ccx = os.environ.get("FREECAD_TEST_CCX")
    if not ccx:
        pytest.skip("set FREECAD_TEST_CCX to the CalculiX executable")
    root = Path(__file__).resolve().parents[1]
    scenario = root / "tests/native/fem_scenario.py"
    code = (
        f"import runpy; runpy.run_path({str(scenario)!r}, init_globals="
        f"{{'ADDON_PATH': {str(root / 'addon/FreeCADMCP')!r}, 'CCX_PATH': {ccx!r}}})"
    )
    reply = run_headless(code, 120, COMMAND)
    assert reply["success"], reply
    assert "NATIVE_FEM_OK" in reply["output"], reply


def test_native_property_contracts() -> None:
    root = Path(__file__).resolve().parents[1]
    scenario = root / "tests/native/property_scenario.py"
    code = (
        f"import runpy; runpy.run_path({str(scenario)!r}, init_globals="
        f"{{'ADDON_PATH': {str(root / 'addon/FreeCADMCP')!r}}})"
    )
    reply = run_headless(code, 60, COMMAND)
    assert reply["success"], reply
    assert "NATIVE_PROPERTY_CONTRACTS_OK" in reply["output"], reply


def test_native_capture_dimensions_and_padding() -> None:
    root = Path(__file__).resolve().parents[1]
    scenario = root / "tests/native/capture_scenario.py"
    code = (
        f"import runpy; runpy.run_path({str(scenario)!r}, init_globals="
        f"{{'ADDON_PATH': {str(root / 'addon/FreeCADMCP')!r}}})"
    )
    reply = run_headless(code, 30, COMMAND)
    assert reply["success"], reply
    if "NATIVE_CAPTURE_SHIM_UNAVAILABLE" in reply["output"]:
        pytest.skip("Screenshot checks require FreeCAD's PySide compatibility shim")
    assert "NATIVE_CAPTURE_SIZE_OK" in reply["output"]


def test_native_screenshot_qt_binding_isolation() -> None:
    root = Path(__file__).resolve().parents[1]
    scenario = root / "tests/native/pyside_isolation_scenario.py"
    code = (
        f"import runpy; runpy.run_path({str(scenario)!r}, init_globals="
        f"{{'ADDON_PATH': {str(root / 'addon/FreeCADMCP')!r}}})"
    )
    reply = run_headless(code, 60, COMMAND)
    assert reply["success"], reply
    assert "NATIVE_PYSIDE_ISOLATION_OK" in reply["output"], reply


def test_native_techdraw_dxf_export() -> None:
    root = Path(__file__).resolve().parents[1]
    scenario = root / "tests/native/techdraw_dxf_scenario.py"
    reply = run_headless(
        f"import runpy; runpy.run_path({str(scenario)!r})", 60, COMMAND)
    assert reply["success"], reply
    if "NATIVE_DXF_TEMPLATES_MISSING" in reply["output"]:
        pytest.skip("TechDraw templates are not installed")
    assert "NATIVE_DXF_OK" in reply["output"], reply


def _run_addon_scenario(scenario_name: str, timeout: int) -> dict:
    root = Path(__file__).resolve().parents[1]
    scenario = root / "tests" / "native" / scenario_name
    code = (
        f"import runpy; runpy.run_path({str(scenario)!r}, init_globals="
        f"{{'ADDON_PATH': {str(root / 'addon/FreeCADMCP')!r}}})"
    )
    return run_headless(code, timeout, COMMAND)


def test_native_mass_properties() -> None:
    reply = _run_addon_scenario("measurements_scenario.py", 60)
    assert reply["success"], reply
    assert "NATIVE_MEASUREMENTS_OK" in reply["output"], reply


def test_native_file_transfer_and_document_lifecycle() -> None:
    reply = _run_addon_scenario("file_transfer_scenario.py", 120)
    assert reply["success"], reply
    assert "NATIVE_FILE_TRANSFER_OK" in reply["output"], reply


def test_native_sheets_and_expressions() -> None:
    reply = _run_addon_scenario("sheets_scenario.py", 60)
    assert reply["success"], reply
    assert "NATIVE_SHEETS_OK" in reply["output"], reply


def test_native_drawing_page_creation_and_dxf_export() -> None:
    reply = _run_addon_scenario("drawings_scenario.py", 60)
    assert reply["success"], reply
    if "NATIVE_DXF_TEMPLATES_MISSING" in reply["output"]:
        pytest.skip("TechDraw templates are not installed")
    assert "NATIVE_DRAWINGS_OK" in reply["output"], reply


def test_native_search_and_arrays() -> None:
    reply = _run_addon_scenario("search_array_scenario.py", 60)
    assert reply["success"], reply
    assert "NATIVE_SEARCH_ARRAY_OK" in reply["output"], reply


def test_native_sketches() -> None:
    reply = _run_addon_scenario("sketches_scenario.py", 60)
    assert reply["success"], reply
    assert "NATIVE_SKETCHES_OK" in reply["output"], reply


def test_native_drawing_dimensions_and_annotations() -> None:
    reply = _run_addon_scenario("dimensions_scenario.py", 60)
    assert reply["success"], reply
    if "NATIVE_DXF_TEMPLATES_MISSING" in reply["output"]:
        pytest.skip("TechDraw templates are not installed")
    assert "NATIVE_DIMENSIONS_OK" in reply["output"], reply


def test_native_assemblies() -> None:
    reply = _run_addon_scenario("assemblies_scenario.py", 60)
    assert reply["success"], reply
    assert "NATIVE_ASSEMBLIES_OK" in reply["output"], reply


def test_native_solids() -> None:
    reply = _run_addon_scenario("solids_scenario.py", 60)
    assert reply["success"], reply
    assert "NATIVE_SOLIDS_OK" in reply["output"], reply


def test_native_drawing_section_and_bom() -> None:
    reply = _run_addon_scenario("drawings_section_bom_scenario.py", 60)
    assert reply["success"], reply
    if "NATIVE_SECTION_BOM_TEMPLATES_MISSING" in reply["output"]:
        pytest.skip("TechDraw templates are not installed")
    assert "NATIVE_SECTION_BOM_OK" in reply["output"], reply


def test_native_part_design_and_measurements() -> None:
    reply = _run_addon_scenario("part_design_measurements_scenario.py", 60)
    assert reply["success"], reply
    assert "NATIVE_P11_OK" in reply["output"], reply


def test_native_dxf_import() -> None:
    reply = _run_addon_scenario("dxf_import_scenario.py", 60)
    assert reply["success"], reply
    assert "NATIVE_DXF_IMPORT_OK" in reply["output"], reply


def test_native_patterns() -> None:
    reply = _run_addon_scenario("patterns_scenario.py", 60)
    assert reply["success"], reply
    assert "NATIVE_PATTERNS_OK" in reply["output"], reply


def test_native_fem_mesh() -> None:
    reply = _run_addon_scenario("fem_mesh_scenario.py", 120)
    assert reply["success"], reply
    assert "NATIVE_FEM_MESH_OK" in reply["output"], reply


def test_native_dxf_solid() -> None:
    reply = _run_addon_scenario("dxf_solid_scenario.py", 90)
    assert reply["success"], reply
    assert "NATIVE_DXF_SOLID_OK" in reply["output"], reply


def test_native_drawing_package() -> None:
    reply = _run_addon_scenario("drawing_package_scenario.py", 120)
    assert reply["success"], reply
    assert "NATIVE_DRAWING_PACKAGE_OK" in reply["output"], reply


def test_native_cam_profile() -> None:
    reply = _run_addon_scenario("cam_profile_scenario.py", 120)
    assert reply["success"], reply
    assert "NATIVE_CAM_PROFILE_OK" in reply["output"], reply


def test_native_fem_results_analysis() -> None:
    ccx = os.environ.get("FREECAD_TEST_CCX")
    if not ccx:
        pytest.skip("set FREECAD_TEST_CCX to the CalculiX executable")
    root = Path(__file__).resolve().parents[1]
    scenario = root / "tests/native/fem_results_scenario.py"
    code = (
        f"import runpy; runpy.run_path({str(scenario)!r}, init_globals="
        f"{{'ADDON_PATH': {str(root / 'addon/FreeCADMCP')!r}, 'CCX_PATH': {ccx!r}}})"
    )
    reply = run_headless(code, 180, COMMAND)
    assert reply["success"], reply
    assert "NATIVE_FEM_RESULTS_OK" in reply["output"], reply


def test_native_export_dxf() -> None:
    reply = _run_addon_scenario("export_dxf_scenario.py", 90)
    assert reply["success"], reply
    assert "NATIVE_EXPORT_DXF_OK" in reply["output"], reply


def test_native_check_interference() -> None:
    reply = _run_addon_scenario("check_interference_scenario.py", 90)
    assert reply["success"], reply
    assert "NATIVE_CHECK_INTERFERENCE_OK" in reply["output"], reply


def test_native_export_bom() -> None:
    reply = _run_addon_scenario("export_bom_scenario.py", 90)
    assert reply["success"], reply
    assert "NATIVE_EXPORT_BOM_OK" in reply["output"], reply


def test_native_inspect_model() -> None:
    reply = _run_addon_scenario("inspect_model_scenario.py", 90)
    assert reply["success"], reply
    assert "NATIVE_INSPECT_MODEL_OK" in reply["output"], reply
