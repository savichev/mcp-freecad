"""Unit tests for the protocol-29 auto-mate inference.

The module imports FreeCAD lazily inside auto_mate() and only touches real
geometry through obj.Shape, so the classification, inference, reference
parsing and flow logic are testable with small fakes; the end-to-end
behaviour against real FreeCAD (including the solver) is covered by the
native scenario.
"""

import sys
import types
from pathlib import Path

import pytest

ADDON_DIR = Path(__file__).resolve().parents[1] / "addon" / "FreeCADMCP"
if str(ADDON_DIR) not in sys.path:
    sys.path.insert(0, str(ADDON_DIR))

from rpc_server import auto_mate as auto_mate_module  # noqa: E402
from rpc_server.auto_mate import (  # noqa: E402
    _classify_element,
    _derive_vertex,
    _infer_joint_type,
    _parse_element_name,
    _parse_mate_reference,
    _validate_vertex,
    auto_mate,
)


class FakeVector:
    """Minimal stand-in for App.Vector (only .dot is used)."""

    def __init__(self, x: float, y: float, z: float):
        self.x, self.y, self.z = x, y, z

    def dot(self, other: "FakeVector") -> float:
        return self.x * other.x + self.y * other.y + self.z * other.z


def _face(type_id: str, axis=None):
    return types.SimpleNamespace(Surface=types.SimpleNamespace(TypeId=type_id, Axis=axis))


def _edge(type_id: str, axis=None, direction=None):
    surface = {"Axis": axis}
    if direction is not None:
        surface["Direction"] = direction
    return types.SimpleNamespace(Curve=types.SimpleNamespace(TypeId=type_id, **surface))


class FakeShape:
    def __init__(self, elements: dict[str, object]):
        self._elements = elements

    def getElement(self, name: str):
        return self._elements.get(name)


def _obj(name: str, elements: dict[str, object], in_list=None):
    return types.SimpleNamespace(
        Name=name, Shape=FakeShape(elements), InList=list(in_list or []),
        isDerivedFrom=lambda _type_id: False,
    )


class TestParseElementName:
    def test_faces_edges_vertices(self):
        assert _parse_element_name("Face3") == ("Face", 3)
        assert _parse_element_name("Edge12") == ("Edge", 12)
        assert _parse_element_name("Vertex1") == ("Vertex", 1)

    def test_tnp_suffix_is_tolerated(self):
        # FreeCAD 1.x element names can carry a topological-naming suffix.
        assert _parse_element_name("Face3;9f2a") == ("Face", 3)

    @pytest.mark.parametrize("bad", ["Face", "3Face", "", "Face3x4"])
    def test_malformed_names_raise(self, bad):
        with pytest.raises(ValueError, match="malformed"):
            _parse_element_name(bad)


class TestClassifyElement:
    def test_face_kinds(self):
        cases = {
            "Part::GeomPlane": "plane",
            "Part::GeomCylinder": "cylinder",
            "Part::GeomSphere": "sphere",
            "Part::GeomCone": "cone",
            "Part::GeomToroid": "torus",
            "Part::GeomBSplineSurface": "other",
        }
        for type_id, kind in cases.items():
            obj = _obj("O", {"Face1": _face(type_id, FakeVector(0, 0, 1))})
            info = _classify_element(obj, "Face1")
            assert info["kind"] == kind, type_id

    def test_face_axis_is_exposed(self):
        obj = _obj("O", {"Face1": _face("Part::GeomCylinder", FakeVector(0, 0, 1))})
        assert _classify_element(obj, "Face1")["axis"].dot(FakeVector(0, 0, 1)) == 1

    def test_b_spline_face_has_no_axis(self):
        obj = _obj("O", {"Face1": _face("Part::GeomBSplineSurface")})
        assert _classify_element(obj, "Face1")["axis"] is None

    def test_edge_kinds(self):
        obj = _obj("O", {
            "Edge1": _edge("Part::GeomCircle", axis=FakeVector(0, 0, 1)),
            "Edge2": _edge("Part::GeomLine", direction=FakeVector(1, 0, 0)),
            "Edge3": _edge("Part::GeomBSplineCurve"),
        })
        assert _classify_element(obj, "Edge1")["kind"] == "circle"
        assert _classify_element(obj, "Edge2")["kind"] == "line"
        assert _classify_element(obj, "Edge3")["kind"] == "other"

    def test_line_axis_falls_back_to_direction(self):
        obj = _obj("O", {"Edge1": _edge("Part::GeomLine",
                                        direction=FakeVector(0, 1, 0))})
        info = _classify_element(obj, "Edge1")
        assert info["axis"].dot(FakeVector(0, 1, 0)) == 1

    def test_vertex_element(self):
        obj = _obj("O", {"Vertex1": types.SimpleNamespace()})
        assert _classify_element(obj, "Vertex1") == {"kind": "vertex", "axis": None}

    def test_unsupported_element_type(self):
        obj = _obj("O", {"Wire1": types.SimpleNamespace()})
        with pytest.raises(ValueError, match="must be a Face, Edge or Vertex"):
            _classify_element(obj, "Wire1")

    def test_missing_element(self):
        obj = _obj("O", {})
        with pytest.raises(ValueError, match="not found on 'O'"):
            _classify_element(obj, "Face9")

    def test_index_error_counts_as_missing_element(self):
        # Real FreeCAD shapes raise IndexError for out-of-bound names.
        class RaisingShape:
            def getElement(self, name):
                raise IndexError(f"Shape index out of bound for {name}")

        obj = types.SimpleNamespace(Name="O", Shape=RaisingShape(), InList=[])
        with pytest.raises(ValueError, match="not found on 'O'"):
            _classify_element(obj, "Face99")

    def test_object_without_geometry(self):
        obj = types.SimpleNamespace(Name="O", InList=[])
        with pytest.raises(ValueError, match="no readable geometry"):
            _classify_element(obj, "Face1")


class TestInferJointType:
    def _info(self, kind: str, axis=None):
        return {"kind": kind, "axis": axis}

    @pytest.mark.parametrize("kind1,kind2,expected", [
        ("cylinder", "cylinder", "Revolute"),
        ("circle", "circle", "Revolute"),
        ("plane", "plane", "Fixed"),
        ("cylinder", "plane", "Fixed"),
        ("plane", "cylinder", "Fixed"),
        ("sphere", "sphere", "Ball"),
        ("vertex", "vertex", "Fixed"),
    ])
    def test_rules(self, kind1, kind2, expected):
        axis = FakeVector(0, 0, 1)
        assert _infer_joint_type(self._info(kind1, axis), self._info(kind2, axis),
                                 "Face1", "Face2") == expected

    def test_rules_are_symmetric(self):
        a, b = self._info("cylinder"), self._info("plane")
        assert _infer_joint_type(a, b, "F1", "F2") == _infer_joint_type(b, a, "F2", "F1")

    def test_non_parallel_cylinders_refuse_revolute(self):
        with pytest.raises(ValueError, match="not parallel"):
            _infer_joint_type(self._info("cylinder", FakeVector(0, 0, 1)),
                              self._info("cylinder", FakeVector(1, 0, 0)),
                              "Face1", "Face2")
        message = ""
        try:
            _infer_joint_type(self._info("cylinder", FakeVector(0, 0, 1)),
                              self._info("cylinder", FakeVector(1, 0, 0)),
                              "Face1", "Face2")
        except ValueError as exc:
            message = str(exc)
        assert "pass joint_type explicitly" in message

    def test_slight_misalignment_and_opposite_axes_still_parallel(self):
        # |dot| >= 0.9 counts as parallel; antiparallel axes are fine because
        # the pre-solve matches the coordinate systems in the closest direction.
        assert _infer_joint_type(
            self._info("cylinder", FakeVector(0, 0, 1)),
            self._info("cylinder", FakeVector(0.0, 0.1, 0.995)),
            "Face1", "Face2") == "Revolute"
        assert _infer_joint_type(
            self._info("cylinder", FakeVector(0, 0, 1)),
            self._info("cylinder", FakeVector(0, 0, -1)),
            "Face1", "Face2") == "Revolute"

    def test_missing_axis_skips_the_parallel_check(self):
        assert _infer_joint_type(self._info("cylinder"), self._info("cylinder"),
                                 "Face1", "Face2") == "Revolute"

    def test_unsupported_pair_suggests_explicit_type(self):
        with pytest.raises(ValueError, match="cannot infer a joint type"):
            _infer_joint_type(self._info("cone"), self._info("cylinder"),
                              "Face1", "Face2")


class TestDeriveVertex:
    def test_vertex_equals_element(self):
        assert _derive_vertex("Face7") == "Face7"
        assert _derive_vertex("Edge2") == "Edge2"
        assert _derive_vertex("Vertex1") == "Vertex1"


class TestParseMateReference:
    def _doc(self, obj):
        return types.SimpleNamespace(
            Name="Doc", getObject=lambda name: obj if name == obj.Name else None)

    def test_with_vertex(self):
        obj = _obj("Plate", {})
        result = _parse_mate_reference(self._doc(obj),
                                       {"object": "Plate", "element": "Face1",
                                        "vertex": "Vertex2"}, "reference1")
        assert result == (obj, "Face1", "Vertex2")

    def test_vertex_is_optional(self):
        obj = _obj("Plate", {})
        result = _parse_mate_reference(self._doc(obj),
                                       {"object": "Plate", "element": "Face1"},
                                       "reference1")
        assert result == (obj, "Face1", None)

    def test_non_dict_rejected(self):
        with pytest.raises(ValueError, match="must be an object"):
            _parse_mate_reference(self._doc(_obj("P", {})), "Plate.Face1", "reference1")

    def test_unknown_key_rejected(self):
        with pytest.raises(ValueError, match="may only contain"):
            _parse_mate_reference(self._doc(_obj("P", {})),
                                  {"object": "P", "element": "Face1", "oops": 1},
                                  "reference1")

    @pytest.mark.parametrize("reference", [
        {"object": "", "element": "Face1"},
        {"object": None, "element": "Face1"},
        {"object": "P", "element": ""},
        {"object": "P"},
        {"element": "Face1"},
    ])
    def test_missing_fields_rejected(self, reference):
        with pytest.raises(ValueError):
            _parse_mate_reference(self._doc(_obj("P", {})), reference, "reference1")

    def test_empty_vertex_rejected(self):
        with pytest.raises(ValueError, match="vertex"):
            _parse_mate_reference(self._doc(_obj("P", {})),
                                  {"object": "P", "element": "Face1", "vertex": ""},
                                  "reference1")

    def test_unknown_object_rejected(self):
        with pytest.raises(ValueError, match="not found in document"):
            _parse_mate_reference(self._doc(_obj("P", {})),
                                  {"object": "Ghost", "element": "Face1"},
                                  "reference1")


class TestValidateVertex:
    def test_canonical_element_name_is_accepted(self):
        # vertex == element: no existence check needed (findPlacement knows
        # the canonical origin of the element itself).
        obj = _obj("O", {})
        _validate_vertex(obj, "Face7", "Face7", "reference1")

    def test_existing_vertex(self):
        obj = _obj("O", {"Vertex1": types.SimpleNamespace()})
        _validate_vertex(obj, "Vertex1", "Face7", "reference1")

    def test_missing_vertex_rejected(self):
        obj = _obj("O", {})
        with pytest.raises(ValueError, match="not found on 'O'"):
            _validate_vertex(obj, "Vertex9", "Face7", "reference1")

    def test_index_error_counts_as_missing_vertex(self):
        class RaisingShape:
            def getElement(self, name):
                raise IndexError(f"Shape index out of bound for {name}")

        obj = types.SimpleNamespace(Name="O", Shape=RaisingShape(), InList=[])
        with pytest.raises(ValueError, match="not found on 'O'"):
            _validate_vertex(obj, "Vertex9", "Face7", "reference1")

    def test_non_vertex_subnames_skip_the_check(self):
        # Edge/Face sub-names may be face-local (the GUI produces them); only
        # Vertex names resolve unambiguously at object level.
        obj = _obj("O", {})
        _validate_vertex(obj, "Edge2", "Face7", "reference1")
        _validate_vertex(obj, "Face7", "Face7", "reference1")

    def test_malformed_vertex_rejected(self):
        obj = _obj("O", {})
        with pytest.raises(ValueError, match="malformed"):
            _validate_vertex(obj, "nope", "Face7", "reference1")


# --- flow tests -----------------------------------------------------------

Z = FakeVector(0, 0, 1)


def _fake_assembly():
    return types.SimpleNamespace(
        Name="Asm",
        isDerivedFrom=lambda type_id: type_id == "Assembly::AssemblyObject",
        Group=[],
    )


def _install_environment(monkeypatch, *, joint_result=None, solve_result=None):
    """Stub FreeCAD, create_joint and solve_assembly; return a recorder."""
    asm = _fake_assembly()
    plate = _obj("Plate", {"Face7": _face("Part::GeomCylinder", Z)}, in_list=[asm])
    shaft = _obj("Shaft", {"Face1": _face("Part::GeomCylinder", Z)}, in_list=[asm])
    loose = _obj("Loose", {"Face1": _face("Part::GeomCylinder", Z)}, in_list=[])
    doc = types.SimpleNamespace(
        Name="Doc",
        Objects=[asm, plate, shaft, loose],
        getObject=lambda name: {"Asm": asm, "Plate": plate, "Shaft": shaft,
                                "Loose": loose}.get(name),
    )

    def get_document(name):
        if name != "Doc":
            raise NameError(name)
        return doc

    freecad = types.SimpleNamespace(
        getDocument=get_document,
        Console=types.SimpleNamespace(PrintMessage=lambda _message: None),
    )
    monkeypatch.setitem(sys.modules, "FreeCAD", freecad)

    recorder = {"create_joint": [], "solve_assembly": []}

    def fake_create_joint(doc_name, name, jtype, ref1, ref2, assembly_name):
        recorder["create_joint"].append(
            (doc_name, name, jtype, ref1, ref2, assembly_name))
        if joint_result is not None:
            return joint_result
        return {"success": True, "mutation_outcome": "completed",
                "joint_name": name, "joint_type": jtype,
                "assembly": "Asm", "reference1": ref1, "reference2": ref2}

    def fake_solve(doc_name, assembly_name):
        recorder["solve_assembly"].append((doc_name, assembly_name))
        if solve_result is not None:
            return solve_result
        return {"success": True, "mutation_outcome": "completed",
                "assembly": "Asm", "solve_status": 0}

    monkeypatch.setattr(auto_mate_module, "create_joint", fake_create_joint)
    monkeypatch.setattr(auto_mate_module, "solve_assembly", fake_solve)
    return recorder


REF1 = {"object": "Plate", "element": "Face7"}
REF2 = {"object": "Shaft", "element": "Face1"}


class TestAutoMateFlow:
    def test_infers_revolute_and_solves(self, monkeypatch):
        recorder = _install_environment(monkeypatch)
        result = auto_mate("Doc", REF1, REF2)

        assert result["success"] is True
        assert result["mutation_outcome"] == "completed"
        assert result["joint_type"] == "Revolute"
        assert result["joint_type_inferred"] is True
        assert result["element_kinds"] == {"reference1": "cylinder",
                                           "reference2": "cylinder"}
        assert result["solve_status"] == 0
        assert result["joint_name"] == "AutoMate_Plate_Shaft"

        doc_name, name, jtype, ref1, ref2, assembly_name = \
            recorder["create_joint"][0]
        assert (doc_name, name, jtype, assembly_name) == (
            "Doc", "AutoMate_Plate_Shaft", "Revolute", None)
        # The auto-derived vertex is the element itself (canonical origin).
        assert ref1 == {"object": "Plate", "element": "Face7", "vertex": "Face7"}
        assert ref2 == {"object": "Shaft", "element": "Face1", "vertex": "Face1"}
        assert recorder["solve_assembly"] == [("Doc", None)]

    def test_explicit_joint_type_skips_inference(self, monkeypatch):
        recorder = _install_environment(monkeypatch)
        result = auto_mate("Doc", REF1, REF2, joint_type="Distance", name="M")

        assert result["joint_type_inferred"] is False
        assert recorder["create_joint"][0][2] == "Distance"
        assert recorder["create_joint"][0][1] == "M"

    def test_unknown_joint_type_rejected_before_any_work(self, monkeypatch):
        recorder = _install_environment(monkeypatch)
        result = auto_mate("Doc", REF1, REF2, joint_type="Weld")

        assert result["success"] is False
        assert result["mutation_outcome"] == "not_started"
        assert "joint_type must be one of" in result["error"]
        assert recorder["create_joint"] == []

    def test_vertex_override_is_used_and_validated(self, monkeypatch):
        recorder = _install_environment(monkeypatch)
        ref1 = {"object": "Plate", "element": "Face7", "vertex": "Vertex9"}
        result = auto_mate("Doc", ref1, REF2)

        assert result["success"] is False
        assert "Vertex9" in result["error"]
        assert recorder["create_joint"] == []

    def test_create_joint_failure_propagates_with_context(self, monkeypatch):
        recorder = _install_environment(
            monkeypatch,
            joint_result={"success": False, "mutation_outcome": "partial_or_unknown",
                          "error": "Joint creation failed during joint creation"},
        )
        result = auto_mate("Doc", REF1, REF2)

        assert result["success"] is False
        assert result["mutation_outcome"] == "partial_or_unknown"
        assert "Joint creation failed" in result["error"]
        assert result["joint_type"] == "Revolute"
        assert result["joint_type_inferred"] is True
        assert recorder["solve_assembly"] == []

    def test_solve_failure_reports_created_joint(self, monkeypatch):
        _install_environment(
            monkeypatch,
            solve_result={"success": False, "mutation_outcome": "completed",
                          "error": "Assembly solve returned status 1"},
        )
        result = auto_mate("Doc", REF1, REF2)

        assert result["success"] is False
        # The joint exists even though the solve failed.
        assert result["mutation_outcome"] == "completed"
        assert "was created" in result["error"]
        assert "Assembly solve returned status 1" in result["error"]
        assert result["joint_name"] == "AutoMate_Plate_Shaft"

    def test_same_object_rejected(self, monkeypatch):
        recorder = _install_environment(monkeypatch)
        result = auto_mate("Doc", REF1, {"object": "Plate", "element": "Face7"})

        assert result["success"] is False
        assert "same object" in result["error"]
        assert recorder["create_joint"] == []

    def test_missing_document(self, monkeypatch):
        _install_environment(monkeypatch)
        result = auto_mate("Ghost", REF1, REF2)

        assert result["success"] is False
        assert result["mutation_outcome"] == "not_started"
        assert "Document 'Ghost' not found." in result["error"]

    def test_missing_assembly_reports_stage(self, monkeypatch):
        _install_environment(monkeypatch)
        # An empty document list makes _resolve_assembly raise.
        import rpc_server.auto_mate as module

        original = module._resolve_assembly
        module._resolve_assembly = lambda doc, name: (_ for _ in ()).throw(
            ValueError("Document 'Doc' has no assembly; create one first"))
        try:
            result = auto_mate("Doc", REF1, REF2)
        finally:
            module._resolve_assembly = original

        assert result["success"] is False
        assert "assembly lookup" in result["error"]
        assert "has no assembly" in result["error"]

    def test_object_outside_assembly_rejected(self, monkeypatch):
        recorder = _install_environment(monkeypatch)
        # "Loose" exists in the document but is not inside the assembly.
        result = auto_mate("Doc", REF1, {"object": "Loose", "element": "Face1"})
        assert result["success"] is False
        assert "not inside assembly 'Asm'" in result["error"]
        assert recorder["create_joint"] == []

    def test_unknown_object_rejected(self, monkeypatch):
        _install_environment(monkeypatch)
        result = auto_mate("Doc", REF1, {"object": "Ghost", "element": "Face1"})
        assert result["success"] is False
        assert "not found in document" in result["error"]