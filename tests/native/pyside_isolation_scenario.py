"""The screenshot code path must use FreeCAD's own Qt binding only.

On Qt5-based FreeCAD builds, importing PySide6 (for example a pip-installed
copy in user site-packages) loads shiboken6 into the process and segfaults
FreeCAD silently. Exercise the screenshot helpers' Qt imports through the
``PySide`` compatibility shim and assert that at most one Qt binding family
(PySide2/shiboken2 or PySide6/shiboken6) is loaded afterwards, so a foreign
binding can never coexist with the one FreeCAD runs on.
"""

import sys
import tempfile
from pathlib import Path

sys.path.insert(0, ADDON_PATH)

from rpc_server.view_manager import _fit_capture_image, _image_is_flat_color

# Both helpers above resolve Qt through FreeCAD's ``PySide`` shim; exercise
# the shim directly as well so a regression that bypasses it shows up.
from PySide import QtGui

with tempfile.TemporaryDirectory() as folder:
    source = QtGui.QImage(160, 90, QtGui.QImage.Format_ARGB32)
    source.fill(QtGui.QColor("red"))
    fitted = _fit_capture_image(source, 80, 45)
    assert (fitted.width(), fitted.height()) == (80, 45)
    missing = str(Path(folder) / "does-not-exist.png")
    assert _image_is_flat_color(missing) is True

loaded_families = set()
if "PySide2" in sys.modules or "shiboken2" in sys.modules:
    loaded_families.add("PySide2/shiboken2")
if "PySide6" in sys.modules or "shiboken6" in sys.modules:
    loaded_families.add("PySide6/shiboken6")
assert len(loaded_families) <= 1, f"mixed Qt bindings loaded: {sorted(loaded_families)}"
assert "PySide" in sys.modules, "the screenshot path did not go through the PySide shim"
print("native binding family:", sorted(loaded_families) or "none", flush=True)
print("NATIVE_PYSIDE_ISOLATION_OK", flush=True)