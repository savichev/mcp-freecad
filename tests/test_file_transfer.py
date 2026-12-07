"""Unit tests for the addon file transfer module (FreeCAD modules stubbed)."""

import importlib.util
from pathlib import Path
import sys
import types

import pytest


TRANSFER_PATH = (
    Path(__file__).resolve().parents[1]
    / "addon" / "FreeCADMCP" / "rpc_server" / "file_transfer.py"
)


def load_transfer(monkeypatch: pytest.MonkeyPatch, stubs: dict[str, types.ModuleType]) -> types.ModuleType:
    for name, module in stubs.items():
        monkeypatch.setitem(sys.modules, name, module)
    spec = importlib.util.spec_from_file_location("_file_transfer_test", TRANSFER_PATH)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def cad_stubs(monkeypatch: pytest.MonkeyPatch) -> dict:
    calls: dict = {"part_insert": [], "import_insert": [], "mesh_insert": [],
                   "part_export": [], "mesh_export": [], "mesh_from_shape": []}
    # The FreeCAD insert APIs take a document NAME; tests register the live
    # document objects here so the stubs can add imported objects to them.
    docs: dict[str, object] = {}

    def record(kind, path, doc_name):
        calls[kind].append((path, doc_name))
        target = docs.get(doc_name)
        if target is not None:
            # Imports must add document objects; import_into refuses empty results.
            target.Objects.append(types.SimpleNamespace(
                Name=f"imported_{kind}", TypeId="Part::Feature",
            ))

    def write_and_record(calls_key, objects, path):
        calls[calls_key].append((objects, path))
        with open(path, "w") as stream:
            stream.write("DATA")

    part = types.ModuleType("Part")
    part.insert = lambda path, doc_name: record("part_insert", path, doc_name)
    part.export = lambda objects, path: write_and_record("part_export", objects, path)
    import_mod = types.ModuleType("Import")
    import_mod.insert = lambda path, doc_name: record("import_insert", path, doc_name)
    mesh = types.ModuleType("Mesh")
    mesh.insert = lambda path, doc_name: record("mesh_insert", path, doc_name)
    mesh.export = lambda objects, path: write_and_record("mesh_export", objects, path)
    meshipart = types.ModuleType("MeshPart")

    def mesh_from_shape(Shape, LinearDeflection):
        calls["mesh_from_shape"].append((Shape, LinearDeflection))
        return types.SimpleNamespace(Name="mesh")

    meshipart.meshFromShape = mesh_from_shape
    return {"calls": calls, "docs": docs,
            "stubs": {"Part": part, "Import": import_mod,
                      "Mesh": mesh, "MeshPart": meshipart}}


@pytest.mark.parametrize("name,expected", [
    ("model.step", "cad"), ("model.stp", "cad"), ("model.iges", "cad"),
    ("model.igs", "cad"), ("model.brep", "cad"),
    ("model.dxf", "dxf"),
    ("model.stl", "mesh"), ("model.obj", "mesh"), ("model.3mf", "mesh"), ("model.ply", "mesh"),
])
def test_classify_import_by_extension(monkeypatch, cad_stubs, tmp_path, name, expected) -> None:
    transfer = load_transfer(monkeypatch, cad_stubs["stubs"])
    path = tmp_path / name
    path.write_text("x")
    assert transfer.classify_import(str(path)) == expected


def test_classify_import_rejects_unknown_and_missing(monkeypatch, cad_stubs, tmp_path) -> None:
    transfer = load_transfer(monkeypatch, cad_stubs["stubs"])
    unknown = tmp_path / "model.txt"
    unknown.write_text("x")
    with pytest.raises(ValueError, match="Unsupported import format"):
        transfer.classify_import(str(unknown))
    with pytest.raises(ValueError, match="File not found"):
        transfer.classify_import(str(tmp_path / "missing.step"))


def test_classify_import_is_case_insensitive(monkeypatch, cad_stubs, tmp_path) -> None:
    transfer = load_transfer(monkeypatch, cad_stubs["stubs"])
    path = tmp_path / "MODEL.STEP"
    path.write_text("x")
    assert transfer.classify_import(str(path)) == "cad"


def test_import_cad_and_mesh_dispatch(monkeypatch, cad_stubs, tmp_path) -> None:
    transfer = load_transfer(monkeypatch, cad_stubs["stubs"])
    brep = tmp_path / "part.brep"
    brep.write_text("x")
    step = tmp_path / "asm.step"
    step.write_text("x")
    stl = tmp_path / "mesh.stl"
    stl.write_text("x")

    doc = types.SimpleNamespace(Name="Doc", Objects=[], recompute=lambda: None)
    cad_stubs["docs"]["Doc"] = doc
    transfer.import_into(doc, str(brep))
    transfer.import_into(doc, str(step))
    transfer.import_into(doc, str(stl))
    calls = cad_stubs["calls"]
    assert calls["part_insert"] == [(str(brep), "Doc")]
    assert calls["import_insert"] == [(str(step), "Doc")]
    assert calls["mesh_insert"] == [(str(stl), "Doc")]


def test_import_dxf_dispatch(monkeypatch, cad_stubs, tmp_path) -> None:
    transfer = load_transfer(monkeypatch, cad_stubs["stubs"])
    dxf = tmp_path / "drawing.dxf"
    dxf.write_text("x")
    recorded: list = []
    doc = types.SimpleNamespace(Name="Doc", Objects=[], recompute=lambda: None)

    def dxf_insert(path, doc_name):
        recorded.append((path, doc_name))
        # A DXF import adds Draft geometry plus its layers; import_into refuses
        # an empty result, so the stub must add objects.
        doc.Objects.append(types.SimpleNamespace(Name="Shape", TypeId="Part::Feature"))
        doc.Objects.append(types.SimpleNamespace(Name="Layer", TypeId="App::FeaturePython"))

    monkeypatch.setitem(sys.modules, "importDXF",
                        types.SimpleNamespace(insert=dxf_insert))
    added = transfer.import_into(doc, str(dxf))
    assert recorded == [(str(dxf), "Doc")]
    names = [a["name"] for a in added]
    assert "Shape" in names and "Layer" in names


def test_import_reports_added_objects_and_rejects_empty(monkeypatch, cad_stubs, tmp_path) -> None:
    transfer = load_transfer(monkeypatch, cad_stubs["stubs"])

    class Document:
        Name = "Doc"

        def __init__(self):
            self.Objects = []

        def recompute(self):
            pass

    doc = Document()
    step = tmp_path / "asm.step"
    step.write_text("x")
    added = types.SimpleNamespace(Name="Imported", TypeId="Part::Feature")

    def insert(path, name):
        doc.Objects.append(added)

    monkeypatch.setitem(sys.modules, "Import", types.SimpleNamespace(insert=insert))
    result = transfer.import_into(doc, str(step))
    assert result == [{"name": "Imported", "type_id": "Part::Feature"}]

    def empty_insert(path, name):
        pass

    monkeypatch.setitem(sys.modules, "Import", types.SimpleNamespace(insert=empty_insert))
    with pytest.raises(ValueError, match="added no objects"):
        transfer.import_into(doc, str(step))


def test_export_format_override_and_inference(monkeypatch, cad_stubs, tmp_path) -> None:
    transfer = load_transfer(monkeypatch, cad_stubs["stubs"])
    assert transfer._resolve_export(str(tmp_path / "a.stl"), None)[1] == ".stl"
    assert transfer._resolve_export(str(tmp_path / "a.stl"), "obj") == (str(tmp_path / "a.obj"), ".obj")
    with pytest.raises(ValueError, match="Unsupported format"):
        transfer._resolve_export(str(tmp_path / "a.stl"), "pdf")
    with pytest.raises(ValueError, match="Cannot infer"):
        transfer._resolve_export(str(tmp_path / "a.txt"), None)
    with pytest.raises(ValueError, match="must not be empty"):
        transfer._resolve_export("", None)


class ShapeObject:
    def __init__(self, name):
        self.Name = name
        self.TypeId = "Part::Feature"
        self.Shape = types.SimpleNamespace(Volume=1.0)


class MeshObject:
    def __init__(self, name):
        self.Name = name
        self.TypeId = "Mesh::Feature"
        self.Mesh = types.SimpleNamespace(Faces=[])


class ExportDoc:
    Name = "Doc"

    def __init__(self, objects):
        self._objects = {obj.Name: obj for obj in objects}
        self.added: list[str] = []
        self.removed: list[str] = []

    def getObject(self, name):
        return self._objects.get(name)

    def addObject(self, type_id, name):
        obj = MeshObject(name)
        self._objects[name] = obj
        self.added.append(name)
        return obj

    def removeObject(self, name):
        self._objects.pop(name, None)
        self.removed.append(name)

    def recompute(self):
        pass


def test_export_shapes_to_cad_format(monkeypatch, cad_stubs, tmp_path) -> None:
    transfer = load_transfer(monkeypatch, cad_stubs["stubs"])
    target = tmp_path / "out.step"
    box = ShapeObject("Box")
    doc = ExportDoc([box])
    result = transfer.export_from(doc, ["Box"], str(target), None)
    assert result["success"] is True
    assert result["format"] == "step" and result["path"] == str(target)
    exported, path = cad_stubs["calls"]["part_export"][0]
    assert exported == [box] and path == str(target)


def test_export_mesh_converts_shapes_and_cleans_temporaries(monkeypatch, cad_stubs, tmp_path) -> None:
    transfer = load_transfer(monkeypatch, cad_stubs["stubs"])
    target = tmp_path / "out.stl"
    box = ShapeObject("Box")
    doc = ExportDoc([box])

    def export(objects, path):
        # The temporary mesh objects must exist during the export call.
        assert all(obj.Name in doc._objects for obj in objects)
        with open(path, "w") as stream:
            stream.write("SOLID")

    monkeypatch.setitem(sys.modules, "Mesh", types.SimpleNamespace(export=export))
    result = transfer.export_from(doc, ["Box"], str(target), None)
    assert result["format"] == "stl" and result["size"] == 5
    shapes = cad_stubs["calls"]["mesh_from_shape"]
    assert len(shapes) == 1 and shapes[0][1] == transfer._DEFAULT_MESH_LINEAR_DEFLECTION
    # Temporaries are removed after the export.
    assert doc.added and doc.removed == doc.added


def test_export_mesh_accepts_mesh_objects_directly(monkeypatch, cad_stubs, tmp_path) -> None:
    transfer = load_transfer(monkeypatch, cad_stubs["stubs"])
    target = tmp_path / "out.obj"
    mesh_obj = MeshObject("Mesh")
    doc = ExportDoc([mesh_obj])

    def export(objects, path):
        assert objects == [mesh_obj]
        with open(path, "w") as stream:
            stream.write("o mesh")

    monkeypatch.setitem(sys.modules, "Mesh", types.SimpleNamespace(export=export))
    result = transfer.export_from(doc, ["Mesh"], str(target), None)
    assert result["format"] == "obj"
    assert not cad_stubs["calls"]["mesh_from_shape"]


def test_export_rejects_missing_objects_and_empty_selection(monkeypatch, cad_stubs, tmp_path) -> None:
    transfer = load_transfer(monkeypatch, cad_stubs["stubs"])
    doc = ExportDoc([ShapeObject("Box")])
    with pytest.raises(ValueError, match="not found"):
        transfer.export_from(doc, ["Ghost"], str(tmp_path / "o.step"), None)
    with pytest.raises(ValueError, match="at least one object"):
        transfer.export_from(doc, [], str(tmp_path / "o.step"), None)


def test_export_cad_format_rejects_mesh_only_selection(monkeypatch, cad_stubs, tmp_path) -> None:
    transfer = load_transfer(monkeypatch, cad_stubs["stubs"])
    doc = ExportDoc([MeshObject("Mesh")])
    with pytest.raises(ValueError, match="needs Part shapes"):
        transfer.export_from(doc, ["Mesh"], str(tmp_path / "o.step"), None)