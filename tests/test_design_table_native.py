"""Native design-table verification against a real FreeCAD document."""
import json
import os
from pathlib import Path

import pytest

from freecad_mcp.headless import run_headless

COMMAND = json.loads(os.environ.get("FREECAD_TEST_COMMAND", "null"))


@pytest.mark.skipif(COMMAND is None, reason="set FREECAD_TEST_COMMAND to a JSON argv")
def test_native_design_table() -> None:
    root = Path(__file__).resolve().parents[1]
    scenario = root / "tests/native/design_table_scenario.py"
    code = (f"import runpy; runpy.run_path({str(scenario)!r}, init_globals="
            f"{{'ADDON_PATH': {str(root / 'addon/FreeCADMCP')!r}}})")
    result = run_headless(code, 60, COMMAND)
    assert result["success"], result
    assert "NATIVE_DESIGN_TABLE_OK" in result["output"]