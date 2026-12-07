"""Unit tests for the addon TechDraw drawings module (FreeCAD stubbed)."""

import importlib.util
import os
from pathlib import Path
import sys
import types

import pytest


DRAWINGS_PATH = (
    Path(__file__).resolve().parents[1]
    / "addon" / "FreeCADMCP" / "rpc_server" / "drawings.py"
)


class FakeVector:
    def __init__(self, x=0.0, y=0.0, z=0.0):
        self.x, self.y, self.z = float(x), float(y), float(z)

    def __eq__(self, other):
        return (isinstance(other, FakeVector)
                and (self.x, self.y, self.z) == (other.x, other.y, other.z))

    def __repr__(self):
        return f"Vector ({self.x}, {self.y}, {self.z})"


def make_freecad_module(resource_dir: str | None = None) -> types.ModuleType:
    module = types.ModuleType("FreeCAD")
    module.Vector = FakeVector
    module.Console = types.SimpleNamespace(
        PrintMessage=lambda _message: None, PrintError=lambda _message: None
    )
    module.getResourceDir = lambda: resource_dir or "/nonexistent"
    return module


def load_drawings(monkeypatch: pytest.MonkeyPatch, freecad: types.ModuleType) -> types.ModuleType:
    monkeypatch.setitem(sys.modules, "FreeCAD", freecad)
    spec = importlib.util.spec_from_file_location("_drawings_test", DRAWINGS_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def template_tree(tmp_path: Path) -> Path:
    templates = tmp_path / "Mod" / "TechDraw" / "Templates"
    templates.mkdir(parents=True)
    for name in ("A3_Landscape_blank.svg", "A4_Portable.svg"):
        (templates / name).write_text("<svg/>")
    return tmp_path


def test_pick_template_defaults_to_first_installed(monkeypatch, template_tree) -> None:
    drawings = load_drawings(monkeypatch, make_freecad_module(str(template_tree)))
    name, path = drawings.pick_template_path(None)
    assert name == "A3_Landscape_blank.svg"
    assert path == str(template_tree / "Mod/TechDraw/Templates/A3_Landscape_blank.svg")


def test_pick_template_accepts_name_and_absolute_path(monkeypatch, template_tree) -> None:
    drawings = load_drawings(monkeypatch, make_freecad_module(str(template_tree)))
    assert drawings.pick_template_path("A4_Portable.svg")[0] == "A4_Portable.svg"
    custom = template_tree / "custom.svg"
    custom.write_text("<svg/>")
    name, path = drawings.pick_template_path(str(custom))
    assert name == "custom.svg" and path == str(custom)


def test_pick_template_rejects_unknown_with_hint(monkeypatch, template_tree) -> None:
    drawings = load_drawings(monkeypatch, make_freecad_module(str(template_tree)))
    with pytest.raises(ValueError, match="not one of the 2 installed"):
        drawings.pick_template_path("D0_Impossible.svg")


def test_pick_template_without_templates(monkeypatch) -> None:
    drawings = load_drawings(monkeypatch, make_freecad_module())
    with pytest.raises(ValueError, match="No TechDraw SVG templates"):
        drawings.pick_template_path(None)


def test_parse_vector_forms_and_rejections(monkeypatch, template_tree) -> None:
    drawings = load_drawings(monkeypatch, make_freecad_module(str(template_tree)))
    assert drawings.parse_vector({"x": 1, "z": 2}, "direction") == FakeVector(1, 0, 2)
    assert drawings.parse_vector([0, -1], "direction") == FakeVector(0, -1, 0)
    with pytest.raises(ValueError, match="x, y and z"):
        drawings.parse_vector({"x": 1, "w": 2}, "direction")
    with pytest.raises(ValueError, match="list of 2-3 numbers"):
        drawings.parse_vector("top", "direction")


class SourceObject:
    Name = "Box"
    TypeId = "Part::Feature"
    Shape = object()


def _fake_doc_with_shape() -> types.SimpleNamespace:
    return types.SimpleNamespace(
        getObject=lambda name: SourceObject() if name == "Box" else None,
    )


def test_normalize_view_spec_resolves_source_and_numbers(monkeypatch, template_tree) -> None:
    drawings = load_drawings(monkeypatch, make_freecad_module(str(template_tree)))
    doc = _fake_doc_with_shape()
    spec = drawings.normalize_view_spec(
        {"object_name": "Box", "direction": {"x": 0, "y": 0, "z": 1}, "scale": 2,
         "x": 10, "rotation": 90, "caption": "Top"},
        doc, 0,
    )
    assert spec["source"].Name == "Box"
    assert spec["direction"] == FakeVector(0, 0, 1)
    assert spec["scale"] == 2.0 and spec["x"] == 10.0 and spec["rotation"] == 90.0
    assert spec["caption"] == "Top"


@pytest.mark.parametrize("spec,error", [
    ({"direction": {"x": 0, "y": 0, "z": 1}}, "object_name"),
    ({"object_name": "Missing"}, "not in the document"),
    ({"object_name": "Box", "zoom": 2}, "unsupported keys"),
    ("Box", "must be an object"),
])
def test_normalize_view_spec_rejects_bad_specs(monkeypatch, template_tree, spec, error) -> None:
    drawings = load_drawings(monkeypatch, make_freecad_module(str(template_tree)))
    with pytest.raises(ValueError, match=error):
        drawings.normalize_view_spec(spec, _fake_doc_with_shape(), 0)


def test_normalize_view_spec_requires_a_shape(monkeypatch, template_tree) -> None:
    drawings = load_drawings(monkeypatch, make_freecad_module(str(template_tree)))
    doc = types.SimpleNamespace(
        getObject=lambda name: types.SimpleNamespace(Name="Page", TypeId="TechDraw::DrawPage")
    )
    with pytest.raises(ValueError, match="has no Shape"):
        drawings.normalize_view_spec({"object_name": "Page"}, doc, 0)


class FakeDoc:
    """Minimal document double recording transaction and object lifecycle."""

    def __init__(self, fail_on: str | None = None):
        self.Name = "Doc"
        self.FileName = ""
        self.UndoMode = 0
        self.objects: dict[str, types.SimpleNamespace] = {}
        self.opened: list[str] = []
        self.aborted = False
        self.committed = False
        self.recomputed = 0
        self.fail_on = fail_on
        def add_object(type_id, name):
            # Mimic FreeCAD name de-duplication so repeated "_View" names collide.
            candidate = name
            suffix = 1
            while candidate in self.objects:
                candidate = f"{name}{suffix:03d}"
                suffix += 1
            if self.fail_on and self.fail_on(type_id, candidate):
                raise RuntimeError(f"boom on {type_id}")
            obj = types.SimpleNamespace(Name=candidate, TypeId=type_id)
            obj.views = []
            obj.addView = lambda view: obj.views.append(view)
            self.objects[candidate] = obj
            return obj

        self.addObject = add_object

    def getObject(self, name):
        return self.objects.get(name)

    @property
    def Objects(self):
        return list(self.objects.values())

    def openTransaction(self, label):  # noqa: N802 - FreeCAD API name
        self.opened.append(label)

    def abortTransaction(self):  # noqa: N802 - FreeCAD API name
        self.aborted = True

    def commitTransaction(self):  # noqa: N802 - FreeCAD API name
        self.committed = True

    def removeObject(self, name):
        self.objects.pop(name, None)

    def recompute(self):
        self.recomputed += 1


class FakeTechDraw:
    def __init__(self) -> None:
        self.dxf_pages: list[tuple[str, str]] = []

    def writeDXFPage(self, page, path) -> None:  # noqa: N802 - FreeCAD API name
        self.dxf_pages.append((page.Name, path))
        with open(path, "w") as stream:
            stream.write("DXFCONTENT")


def test_create_page_builds_views_in_one_transaction(monkeypatch, template_tree) -> None:
    drawings = load_drawings(monkeypatch, make_freecad_module(str(template_tree)))
    monkeypatch.setitem(sys.modules, "TechDraw", FakeTechDraw())
    doc = FakeDoc()
    doc.objects["Box"] = SourceObject()
    result = drawings.create_page(doc, "Page", None, [
        {"object_name": "Box", "direction": {"x": 0, "y": 0, "z": 1}},
        {"object_name": "Box", "direction": {"x": 0, "y": -1, "z": 0}, "scale": 0.5},
    ])
    assert result["success"] is True
    assert result["template"] == "A3_Landscape_blank.svg"
    assert len(result["views"]) == 2
    assert doc.opened == ["Create drawing page Page"]
    assert doc.committed and not doc.aborted
    page = doc.objects[result["page_name"]]
    assert page.TypeId == "TechDraw::DrawPage"
    first, second = (doc.objects[name] for name in result["views"])
    assert first.TypeId == second.TypeId == "TechDraw::DrawViewPart"
    assert first.Source == [doc.objects["Box"]]
    assert first.Direction == FakeVector(0, 0, 1)
    assert second.Scale == 0.5 and second.ScaleType == "Custom"


def test_create_page_failure_aborts_and_cleans_up(monkeypatch, template_tree) -> None:
    drawings = load_drawings(monkeypatch, make_freecad_module(str(template_tree)))
    monkeypatch.setitem(sys.modules, "TechDraw", FakeTechDraw())
    doc = FakeDoc(fail_on=lambda type_id, name: type_id == "TechDraw::DrawViewPart")
    doc.objects["Box"] = SourceObject()
    with pytest.raises(ValueError, match="Failed to create drawing page"):
        drawings.create_page(doc, "Page", None, [{"object_name": "Box"}])
    assert doc.aborted and not doc.committed
    # The template created before the failing view must be removed too.
    assert "Page" not in doc.objects
    assert not [name for name in doc.objects if name.startswith("Page")]


def test_create_page_needs_at_least_one_view(monkeypatch, template_tree) -> None:
    drawings = load_drawings(monkeypatch, make_freecad_module(str(template_tree)))
    monkeypatch.setitem(sys.modules, "TechDraw", FakeTechDraw())
    with pytest.raises(ValueError, match="at least one entry"):
        drawings.create_page(_fake_doc_with_shape(), "Page", None, [])


def test_resolve_export_path_anchors_and_defaults(monkeypatch, template_tree, tmp_path) -> None:
    drawings = load_drawings(monkeypatch, make_freecad_module(str(template_tree)))
    doc = types.SimpleNamespace(FileName=str(tmp_path / "proj" / "model.FCStd"))
    assert drawings.resolve_export_path("out.dxf", doc, ".dxf") == str(tmp_path / "proj/out.dxf")
    assert drawings.resolve_export_path("/abs/out.dxf", doc, ".dxf") == "/abs/out.dxf"
    unsaved = types.SimpleNamespace(FileName="")
    with pytest.raises(ValueError, match="absolute path"):
        drawings.resolve_export_path("out.dxf", unsaved, ".dxf")
    temp = drawings.resolve_export_path(None, doc, ".dxf")
    assert os.path.isabs(temp) and temp.endswith(".dxf")


def test_export_page_dxf_writes_file(monkeypatch, template_tree, tmp_path) -> None:
    drawings = load_drawings(monkeypatch, make_freecad_module(str(template_tree)))
    techdraw = FakeTechDraw()
    monkeypatch.setitem(sys.modules, "TechDraw", techdraw)
    target = str(tmp_path / "page.dxf")
    result = drawings.export_page(types.SimpleNamespace(Name="Page"), "dxf", target, None)
    assert result["success"] is True and result["format"] == "dxf"
    assert result["path"] == target and result["size"] == len("DXFCONTENT")
    assert techdraw.dxf_pages == [("Page", target)]


def test_export_page_svg_needs_gui(monkeypatch, template_tree, tmp_path) -> None:
    drawings = load_drawings(monkeypatch, make_freecad_module(str(template_tree)))
    monkeypatch.setitem(sys.modules, "TechDrawGui", None)  # makes import raise ImportError
    with pytest.raises(ValueError, match="needs the FreeCAD GUI"):
        drawings.export_page(types.SimpleNamespace(Name="Page"), "svg", str(tmp_path / "p.svg"), None)


def test_export_page_rejects_unknown_format(monkeypatch, template_tree) -> None:
    drawings = load_drawings(monkeypatch, make_freecad_module(str(template_tree)))
    with pytest.raises(ValueError, match="Unsupported format"):
        drawings.export_page(types.SimpleNamespace(Name="Page"), "pdf-x", None, None)


# ---- protocol 9: dimensions and annotations ----

def stub_transaction(monkeypatch: pytest.MonkeyPatch) -> None:
    """Resolve ``from rpc_server.transaction import run_transaction`` inside the
    addon functions; unit tests only exercise validation, never the build body."""
    package = types.ModuleType("rpc_server")
    package.__path__ = []  # mark as a package so the submodule import resolves
    transaction = types.ModuleType("rpc_server.transaction")
    transaction.run_transaction = lambda doc, label, build: build()
    monkeypatch.setitem(sys.modules, "rpc_server", package)
    monkeypatch.setitem(sys.modules, "rpc_server.transaction", transaction)


def make_drawing_doc() -> types.SimpleNamespace:
    page = types.SimpleNamespace(Name="Page", TypeId="TechDraw::DrawPage")
    view = types.SimpleNamespace(Name="View", TypeId="TechDraw::DrawViewPart")
    objects = {"Page": page, "View": view}
    return types.SimpleNamespace(
        Name="Doc", Objects=[page, view], getObject=lambda name: objects.get(name),
    )


def test_annotation_lines_splits_and_strips(monkeypatch, template_tree) -> None:
    drawings = load_drawings(monkeypatch, make_freecad_module(str(template_tree)))
    assert drawings._annotation_lines("hello") == ["hello"]
    assert drawings._annotation_lines("a\nb\nc") == ["a", "b", "c"]
    assert drawings._annotation_lines(["a", "b"]) == ["a", "b"]
    assert drawings._annotation_lines(["a\nb", "c"]) == ["a", "b", "c"]
    assert drawings._annotation_lines("  a  \n\n b ") == ["a", "b"]


@pytest.mark.parametrize("bad", ["", "  \n ", [], [1, 2], 42, None])
def test_annotation_lines_rejects_empty_or_bad(monkeypatch, template_tree, bad) -> None:
    drawings = load_drawings(monkeypatch, make_freecad_module(str(template_tree)))
    with pytest.raises(ValueError):
        drawings._annotation_lines(bad)


def test_add_dimension_rejects_unknown_type(monkeypatch, template_tree) -> None:
    drawings = load_drawings(monkeypatch, make_freecad_module(str(template_tree)))
    stub_transaction(monkeypatch)
    with pytest.raises(ValueError, match="Unsupported dim_type"):
        drawings.add_dimension(make_drawing_doc(), "Page", "View", "Length",
                               ["Vertex0", "Vertex1"])


def test_add_dimension_rejects_wrong_reference_count(monkeypatch, template_tree) -> None:
    drawings = load_drawings(monkeypatch, make_freecad_module(str(template_tree)))
    stub_transaction(monkeypatch)
    doc = make_drawing_doc()
    with pytest.raises(ValueError, match="measures 1 reference"):
        drawings.add_dimension(doc, "Page", "View", "Radius", ["Vertex0", "Vertex1"])
    with pytest.raises(ValueError, match="measures 2 reference"):
        drawings.add_dimension(doc, "Page", "View", "Distance", ["Vertex0"])


@pytest.mark.parametrize("refs", [[], "Vertex0", ["Vertex0", ""]])
def test_add_dimension_rejects_bad_references(monkeypatch, template_tree, refs) -> None:
    drawings = load_drawings(monkeypatch, make_freecad_module(str(template_tree)))
    stub_transaction(monkeypatch)
    with pytest.raises(ValueError):
        drawings.add_dimension(make_drawing_doc(), "Page", "View", "Distance", refs)


def test_add_dimension_rejects_missing_or_wrong_objects(monkeypatch, template_tree) -> None:
    drawings = load_drawings(monkeypatch, make_freecad_module(str(template_tree)))
    stub_transaction(monkeypatch)
    doc = make_drawing_doc()
    with pytest.raises(ValueError, match="Page 'Nope' not found"):
        drawings.add_dimension(doc, "Nope", "View", "Distance", ["Vertex0", "Vertex1"])
    # "Page" is a DrawPage, not a DrawViewPart.
    with pytest.raises(ValueError, match="not a TechDraw::DrawViewPart"):
        drawings.add_dimension(doc, "Page", "Page", "Distance", ["Vertex0", "Vertex1"])


def test_add_annotation_rejects_bad_text_and_size(monkeypatch, template_tree) -> None:
    drawings = load_drawings(monkeypatch, make_freecad_module(str(template_tree)))
    stub_transaction(monkeypatch)
    doc = make_drawing_doc()
    with pytest.raises(ValueError, match="at least one non-empty"):
        drawings.add_annotation(doc, "Page", "")
    with pytest.raises(ValueError, match="positive"):
        drawings.add_annotation(doc, "Page", "note", text_size=0)
    with pytest.raises(ValueError, match="not a TechDraw::DrawPage"):
        drawings.add_annotation(doc, "View", "note")  # "View" is not a page