"""Assembly joint helpers: joint creation, grounding, solving and listing.

Joints are the FreeCAD 1.1 Assembly workbench objects (``JointObject.py``):
an ``App::FeaturePython`` carrying a ``Joint`` proxy with two references
(object + element + vertex) and a joint type. Grounding fixes one component;
solving runs the assembly's C++ solver, which moves the ungrounded parts so
the joints are satisfied. The JointObject module imports Qt/pivy at import
time, so everything here needs the GUI context; the RPC layer dispatches the
calls to the GUI thread.
"""

import traceback
from typing import Any

_JOINT_TYPES = (
    "Fixed", "Revolute", "Cylindrical", "Slider", "Ball", "Distance",
    "Parallel", "Perpendicular", "Angle", "RackPinion", "Screw", "Gears", "Belt",
)


def _require_joint_object() -> Any:
    """Import JointObject, with a friendly error outside the GUI context."""
    try:
        import JointObject
        return JointObject
    except Exception as e:
        raise RuntimeError(
            "Assembly joints require the FreeCAD GUI (the JointObject module "
            f"is unavailable here): {type(e).__name__}: {e}"
        ) from e


def _resolve_assembly(doc: Any, assembly_name: str | None) -> Any:
    """Resolve the target assembly: by name, or the document's only one."""
    if assembly_name is not None:
        assembly = doc.getObject(assembly_name)
        if assembly is None:
            raise ValueError(f"Assembly '{assembly_name}' not found in document '{doc.Name}'")
        if not assembly.isDerivedFrom("Assembly::AssemblyObject"):
            raise ValueError(
                f"'{assembly_name}' is not an assembly (TypeId={assembly.TypeId})"
            )
        return assembly
    assemblies = [o for o in doc.Objects if o.isDerivedFrom("Assembly::AssemblyObject")]
    if not assemblies:
        raise ValueError(f"Document '{doc.Name}' has no assembly; create one first")
    if len(assemblies) > 1:
        names = ", ".join(o.Name for o in assemblies)
        raise ValueError(
            f"Document '{doc.Name}' has several assemblies ({names}); set assembly_name"
        )
    return assemblies[0]


def _find_joint_group(assembly: Any) -> Any:
    for member in assembly.Group:
        if member.isDerivedFrom("Assembly::JointGroup"):
            return member
    return None


def _get_joint_group(assembly: Any) -> Any:
    group = _find_joint_group(assembly)
    if group is not None:
        return group
    return assembly.newObject("Assembly::JointGroup", "Joints")


def _parse_reference(doc: Any, reference: Any, field: str) -> tuple[Any, str, str]:
    """Validate {object, element, vertex} into (object, element, vertex)."""
    if not isinstance(reference, dict):
        raise ValueError(
            f"{field} must be an object with 'object', 'element' and 'vertex' keys"
        )
    unknown = set(reference) - {"object", "element", "vertex"}
    if unknown:
        raise ValueError(
            f"{field} may only contain 'object', 'element' and 'vertex', got {sorted(unknown)}"
        )
    obj_name = reference.get("object")
    element = reference.get("element")
    vertex = reference.get("vertex")
    if not isinstance(obj_name, str) or not obj_name:
        raise ValueError(f"{field}.object must be a non-empty string")
    if not isinstance(element, str) or not element:
        raise ValueError(f"{field}.element must be a non-empty string")
    if not isinstance(vertex, str) or not vertex:
        raise ValueError(f"{field}.vertex must be a non-empty string")
    obj = doc.getObject(obj_name)
    if obj is None:
        raise ValueError(f"{field}.object '{obj_name}' not found in document '{doc.Name}'")
    return obj, element, vertex


def _reference_in_assembly(assembly: Any, obj: Any, field: str) -> None:
    """Require the reference object to live inside the assembly."""
    current = obj
    seen: set[int] = set()
    while current is not None:
        if current is assembly:
            return
        if id(current) in seen:
            break
        seen.add(id(current))
        parents = getattr(current, "InList", [])
        current = parents[0] if parents else None
    raise ValueError(f"{field}.object '{obj.Name}' is not inside assembly '{assembly.Name}'")


def _format_reference(ref: Any) -> dict[str, Any] | None:
    """(object, [subnames]) -> {object, element, vertex} for the listing."""
    if not isinstance(ref, tuple) or len(ref) < 2:
        return None
    obj, subs = ref[0], ref[1]
    if obj is None or not isinstance(subs, (list, tuple)) or not subs:
        return None
    entry: dict[str, Any] = {"object": getattr(obj, "Name", str(obj))}
    entry["element"] = subs[0]
    if len(subs) > 1:
        entry["vertex"] = subs[1]
    return entry


def create_joint(
    doc_name: str,
    name: str,
    joint_type: str,
    reference1: Any,
    reference2: Any,
    assembly_name: str | None = None,
) -> dict:
    """Create a joint between two references inside an assembly.

    ``joint_type`` is one of the FreeCAD assembly joint types (Fixed,
    Revolute, ...). Each reference is ``{"object", "element", "vertex"}``:
    the element and vertex names locate the joint coordinate system on the
    object (e.g. Face1 at Vertex1). Creating a joint pre-solves the parts so
    the coordinate systems meet; run :func:`solve_assembly` for the full
    constraint solve.
    """
    import FreeCAD
    from rpc_server.transaction import run_transaction

    stage = "initialization"
    joint_obj = None
    try:
        stage = "document lookup"
        try:
            doc = FreeCAD.getDocument(doc_name)
        except Exception:
            return {"success": False, "mutation_outcome": "not_started",
                    "error": f"Document '{doc_name}' not found."}

        if not isinstance(name, str) or not name:
            return {"success": False, "mutation_outcome": "not_started",
                    "error": "name must be a non-empty string"}
        if joint_type not in _JOINT_TYPES:
            return {"success": False, "mutation_outcome": "not_started",
                    "error": f"joint_type must be one of {list(_JOINT_TYPES)}, got {joint_type!r}"}

        stage = "module import"
        joint_object = _require_joint_object()

        stage = "assembly lookup"
        assembly = _resolve_assembly(doc, assembly_name)

        stage = "reference validation"
        obj1, element1, vertex1 = _parse_reference(doc, reference1, "reference1")
        obj2, element2, vertex2 = _parse_reference(doc, reference2, "reference2")
        _reference_in_assembly(assembly, obj1, "reference1")
        _reference_in_assembly(assembly, obj2, "reference2")

        def build() -> dict[str, Any]:
            group = _get_joint_group(assembly)
            joint = doc.addObject("App::FeaturePython", name)
            group.addObject(joint)
            joint_object.Joint(joint, joint_object.JointTypes.index(joint_type))
            ref1 = (assembly, [f"{obj1.Name}.{element1}", f"{obj1.Name}.{vertex1}"])
            ref2 = (assembly, [f"{obj2.Name}.{element2}", f"{obj2.Name}.{vertex2}"])
            joint.Proxy.setJointConnectors(joint, [ref1, ref2])
            return {"success": True, "mutation_outcome": "completed",
                    "joint_name": joint.Name, "joint_type": joint_type,
                    "assembly": assembly.Name,
                    "reference1": {"object": obj1.Name, "element": element1, "vertex": vertex1},
                    "reference2": {"object": obj2.Name, "element": element2, "vertex": vertex2}}

        stage = "joint creation"
        result = run_transaction(doc, f"Create joint {name}", build)
        joint_obj = doc.getObject(result["joint_name"])
        FreeCAD.Console.PrintMessage(
            f"Joint '{result['joint_name']}' ({joint_type}) created in "
            f"'{assembly.Name}' via RPC.\n"
        )
        return result
    except Exception as e:
        if joint_obj is not None:
            try:
                FreeCAD.getDocument(doc_name).removeObject(joint_obj.Name)
            except Exception:
                pass
        return {"success": False, "mutation_outcome": "partial_or_unknown",
                "error": f"Joint creation failed during {stage}: {type(e).__name__}: {e}",
                "traceback": traceback.format_exc()}


def ground_component(
    doc_name: str,
    object_name: str,
    assembly_name: str | None = None,
) -> dict:
    """Fix one component of an assembly in place (the solver keeps it put)."""
    import FreeCAD
    from rpc_server.transaction import run_transaction

    stage = "initialization"
    ground_obj = None
    try:
        stage = "document lookup"
        try:
            doc = FreeCAD.getDocument(doc_name)
        except Exception:
            return {"success": False, "mutation_outcome": "not_started",
                    "error": f"Document '{doc_name}' not found."}

        stage = "module import"
        joint_object = _require_joint_object()

        stage = "assembly lookup"
        assembly = _resolve_assembly(doc, assembly_name)

        stage = "target lookup"
        target = doc.getObject(object_name)
        if target is None:
            return {"success": False, "mutation_outcome": "not_started",
                    "error": f"Object '{object_name}' not found."}
        _reference_in_assembly(assembly, target, "object")

        stage = "duplicate check"
        group = _find_joint_group(assembly)
        if group is not None:
            for member in group.Group:
                proxy = getattr(member, "Proxy", None)
                if type(proxy).__name__ == "GroundedJoint" and \
                        getattr(proxy, "ObjectToGround", None) is target:
                    return {"success": False, "mutation_outcome": "not_started",
                            "error": f"'{object_name}' is already grounded by '{member.Name}'"}

        def build() -> dict[str, Any]:
            group = _get_joint_group(assembly)
            ground = doc.addObject("App::FeaturePython", f"{object_name}_Grounded")
            group.addObject(ground)
            joint_object.GroundedJoint(ground, target)
            return {"success": True, "mutation_outcome": "completed",
                    "ground_object": ground.Name, "grounded_object": target.Name,
                    "assembly": assembly.Name}

        stage = "grounding"
        result = run_transaction(doc, f"Ground {object_name}", build)
        ground_obj = doc.getObject(result["ground_object"])
        FreeCAD.Console.PrintMessage(
            f"'{result['grounded_object']}' grounded via '{result['ground_object']}' "
            f"in '{assembly.Name}' (RPC).\n"
        )
        return result
    except Exception as e:
        if ground_obj is not None:
            try:
                FreeCAD.getDocument(doc_name).removeObject(ground_obj.Name)
            except Exception:
                pass
        return {"success": False, "mutation_outcome": "partial_or_unknown",
                "error": f"Grounding failed during {stage}: {type(e).__name__}: {e}",
                "traceback": traceback.format_exc()}


def solve_assembly(doc_name: str, assembly_name: str | None = None) -> dict:
    """Run the assembly solver; the ungrounded parts move to satisfy the joints."""
    import FreeCAD

    try:
        try:
            doc = FreeCAD.getDocument(doc_name)
        except Exception:
            return {"success": False, "mutation_outcome": "not_started",
                    "error": f"Document '{doc_name}' not found."}
        assembly = _resolve_assembly(doc, assembly_name)
        status = assembly.solve()
        doc.recompute()
        if isinstance(status, int) and status != 0:
            return {"success": False, "mutation_outcome": "completed",
                    "error": f"Assembly solve returned status {status}",
                    "assembly": assembly.Name}
        FreeCAD.Console.PrintMessage(
            f"Assembly '{assembly.Name}' solved via RPC (status {status}).\n"
        )
        return {"success": True, "mutation_outcome": "completed",
                "assembly": assembly.Name, "solve_status": status}
    except Exception as e:
        return {"success": False, "mutation_outcome": "partial_or_unknown",
                "error": f"Assembly solve failed: {type(e).__name__}: {e}",
                "traceback": traceback.format_exc()}


def list_joints(doc_name: str, assembly_name: str | None = None) -> dict:
    """Read-only inventory of the assembly's joints and grounded components.

    Works from the objects' proxies alone (no JointObject import), so saved
    assemblies can be listed even outside the GUI context.
    """
    import FreeCAD

    try:
        try:
            doc = FreeCAD.getDocument(doc_name)
        except Exception:
            return {"success": False, "mutation_outcome": "not_started",
                    "error": f"Document '{doc_name}' not found."}

        if assembly_name is not None:
            assembly = doc.getObject(assembly_name)
            if assembly is None or not assembly.isDerivedFrom("Assembly::AssemblyObject"):
                return {"success": False, "mutation_outcome": "not_started",
                        "error": f"Assembly '{assembly_name}' not found."}
            assemblies = [assembly]
        else:
            assemblies = [o for o in doc.Objects if o.isDerivedFrom("Assembly::AssemblyObject")]

        entries: list[dict[str, Any]] = []
        for assembly in assemblies:
            joints: list[dict[str, Any]] = []
            grounded: list[dict[str, Any]] = []
            group = _find_joint_group(assembly)
            for member in (group.Group if group is not None else []):
                proxy = getattr(member, "Proxy", None)
                if proxy is None:
                    continue
                if type(proxy).__name__ == "GroundedJoint":
                    # ObjectToGround and JointType live on the object, not the proxy.
                    target = getattr(member, "ObjectToGround", None)
                    grounded.append({
                        "ground_object": member.Name,
                        "object": getattr(target, "Name", None) if target is not None else None,
                    })
                elif hasattr(member, "JointType"):
                    entry: dict[str, Any] = {
                        "joint": member.Name,
                        "joint_type": member.JointType,
                    }
                    for prop in ("Reference1", "Reference2"):
                        formatted = _format_reference(getattr(member, prop, None))
                        if formatted is not None:
                            entry[prop.lower()] = formatted
                    joints.append(entry)
            entries.append({"assembly": assembly.Name, "joints": joints, "grounded": grounded})
        return {"success": True, "mutation_outcome": "completed", "assemblies": entries}
    except Exception as e:
        return {"success": False, "mutation_outcome": "partial_or_unknown",
                "error": f"Listing joints failed: {type(e).__name__}: {e}",
                "traceback": traceback.format_exc()}