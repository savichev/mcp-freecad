"""Native auto-dimensioning verification against real FreeCAD."""
import json
import os
from pathlib import Path

import pytest

from freecad_mcp.headless import run_headless

COMMAND = json.loads(os.environ.get("FREECAD_TEST_COMMAND", "null"))


@pytest.mark.skipif(COMMAND is None, reason="set FREECAD_TEST_COMMAND to a JSON argv")
def test_native_auto_dimension() -> None:
    root = Path(__file__).resolve().parents[1]
    scenario = root / "tests/native/auto_dimension_scenario.py"
    code = (f"import runpy; runpy.run_path({str(scenario)!r}, init_globals="
            f"{{'ADDON_PATH': {str(root / 'addon/FreeCADMCP')!r}}})")
    result = run_headless(code, 60, COMMAND)
    assert result["success"], result
    if "NATIVE_DXF_TEMPLATES_MISSING" in result["output"]:
        pytest.skip("TechDraw templates are not installed")
    assert "NATIVE_AUTO_DIMENSION_OK" in result["output"]