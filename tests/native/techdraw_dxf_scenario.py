"""Headless TechDraw DXF export — the visual feedback channel for headless stations.

Headless FreeCAD has no GL context, so 3D screenshots are impossible there;
the supported visual outputs are TechDraw DXF pages and mesh exports. This
scenario pins the DXF channel: a page with one view must export a non-empty
DXF file in a headless freecadcmd process.
"""

import glob
import os
import tempfile

import FreeCAD as App
import Part
import TechDraw

template_dir = os.path.join(App.getResourceDir(), "Mod", "TechDraw", "Templates")
templates = sorted(glob.glob(os.path.join(template_dir, "*.svg")))
if not templates:
    print("NATIVE_DXF_TEMPLATES_MISSING", flush=True)
else:
    doc = App.newDocument("dxf_probe")
    box = doc.addObject("Part::Feature", "Box")
    box.Shape = Part.makeBox(40, 20, 10)
    doc.recompute()

    page = doc.addObject("TechDraw::DrawPage", "Page")
    tmpl = doc.addObject("TechDraw::DrawSVGTemplate", "Template")
    tmpl.Template = templates[0]
    page.Template = tmpl
    view = doc.addObject("TechDraw::DrawViewPart", "View")
    page.addView(view)
    view.Source = [box]
    view.Direction = App.Vector(0, 0, 1)
    view.Scale = 1.0
    doc.recompute()

    with tempfile.TemporaryDirectory() as folder:
        path = os.path.join(folder, "page.dxf")
        TechDraw.writeDXFPage(page, path)
        size = os.path.getsize(path)
        assert size > 100, f"DXF export produced only {size} bytes"
        with open(path, "rb") as stream:
            content = stream.read()
        assert b"SECTION" in content or b"ENTITIES" in content, \
            "DXF file lacks SECTION/ENTITIES structure"
    print("NATIVE_DXF_OK", flush=True)