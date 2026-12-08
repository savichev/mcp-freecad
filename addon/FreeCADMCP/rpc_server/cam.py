"""CAM profile operation -> G-code, generated headless through the Path kernel."""

import os
import traceback
from typing import Any

# Post processors resolve as "<name>_post.py" in the CAM post scripts paths.
_DEFAULT_POSTPROCESSOR = "fanuc"


def _write_gcode(sections: Any, target: str) -> int:
    """Join the exported (subpart, gcode) sections into one G-code file."""
    chunks = []
    for item in sections or []:
        try:
            _subpart, gcode = item
        except (TypeError, ValueError):
            continue
        if gcode:
            chunks.append(gcode)
    if not chunks:
        raise ValueError("the post processor produced no G-code")
    text = "\n".join(chunks)
    with open(target, "w", encoding="utf-8", newline="") as handle:
        handle.write(text)
    return os.path.getsize(target)


def cam_profile(
    doc_name: str,
    target_name: str,
    name: str = "CamProfile",
    tool_diameter: float = 6.0,
    final_depth: float | None = None,
    stepover: float | None = None,
    stepdown: float | None = None,
    postprocessor: str = _DEFAULT_POSTPROCESSOR,
    path: str | None = None,
) -> dict:
    """Create a CAM profile (perimeter) operation and post it to G-code.

    A Path job with a Profile operation is built on ``target_name`` (a solid
    with a Shape), computed with the CAM kernel and post processed through
    the named post processor (``<name>_post.py`` from the CAM post paths;
    "fanuc" by default). The G-code is written on the FreeCAD machine: an
    absolute or document-relative ``path``, or a temporary file when omitted
    (its path is reported back). ``final_depth`` is an absolute Z depth in
    the document coordinate system; omitted keeps the operation default
    (a through cut derived from the stock). ``stepover``/``stepdown`` are
    optional toolpath increments in millimetres.
    """
    import FreeCAD
    import Path
    import Path.Main.Job as PathJob
    import Path.Op.Profile as ProfileOp
    import Path.Post.Processor as Processor
    from rpc_server.drawings import resolve_export_path

    stage = "initialization"
    created: list[str] = []
    try:
        if not isinstance(target_name, str) or not target_name:
            return {"success": False, "mutation_outcome": "not_started",
                    "error": "target_name must be a non-empty string"}
        if not isinstance(name, str) or not name:
            return {"success": False, "mutation_outcome": "not_started",
                    "error": "name must be a non-empty string"}
        if isinstance(tool_diameter, bool) or not isinstance(tool_diameter, (int, float)):
            return {"success": False, "mutation_outcome": "not_started",
                    "error": f"tool_diameter must be a number, got {tool_diameter!r}"}
        if tool_diameter <= 0:
            return {"success": False, "mutation_outcome": "not_started",
                    "error": f"tool_diameter must be positive, got {tool_diameter}"}
        for field, value in (("final_depth", final_depth), ("stepover", stepover),
                             ("stepdown", stepdown)):
            if value is not None:
                if isinstance(value, bool) or not isinstance(value, (int, float)):
                    return {"success": False, "mutation_outcome": "not_started",
                            "error": f"{field} must be a number or null, got {value!r}"}
        if not isinstance(postprocessor, str) or not postprocessor:
            return {"success": False, "mutation_outcome": "not_started",
                    "error": "postprocessor must be a non-empty string"}

        stage = "document lookup"
        try:
            doc = FreeCAD.getDocument(doc_name)
        except Exception:
            return {"success": False, "mutation_outcome": "not_started",
                    "error": f"Document '{doc_name}' not found."}

        stage = "target lookup"
        target = doc.getObject(target_name)
        if target is None:
            return {"success": False, "mutation_outcome": "not_started",
                    "error": f"Target object '{target_name}' not found."}
        shape = getattr(target, "Shape", None)
        if shape is None or shape.isNull() or not getattr(shape, "Solids", None):
            return {"success": False, "mutation_outcome": "not_started",
                    "error": f"Object '{target_name}' has no solid shape to profile."}

        stage = "export path"
        target_path = resolve_export_path(path, doc, ".nc")

        # Build directly on the target document. The Path kernel's Create
        # helpers go through FreeCAD.ActiveDocument; switching the GUI's
        # active document mid-dispatch can deadlock the event loop, so the
        # objects are constructed here exactly as Create does it.
        stage = "job creation"
        job = doc.addObject("Path::FeaturePython", f"{name}_Job")
        job.addExtension("App::GroupExtensionPython")
        job.Proxy = PathJob.ObjectJob(job, [target])
        created.append(job.Name)
        # RPC post-processing has no user to answer GUI dialogs: script post
        # processors (fanuc, dynapath, estlcam) open a modal G-code editor in
        # the GUI unless --no-show-editor is passed via the job's arguments.
        existing_args = str(getattr(job, "PostProcessorArgs", "") or "")
        if "--no-show-editor" not in existing_args:
            job.PostProcessorArgs = f"{existing_args} --no-show-editor".strip()
        operation = doc.addObject("Path::FeaturePython", f"{name}_Op")
        operation.Proxy = ProfileOp.ObjectProfile(operation, operation.Name, job)
        created.append(operation.Name)
        operation.Base = target
        operation.OpToolDiameter = float(tool_diameter)
        if final_depth is not None:
            operation.FinalDepth = float(final_depth)
        if stepover is not None:
            operation.Stepover = float(stepover)
        if stepdown is not None:
            operation.Stepdown = float(stepdown)

        stage = "toolpath computation"
        doc.recompute()
        toolpath = getattr(operation, "Path", None)
        segments = int(getattr(toolpath, "Size", 0) or 0)
        if segments <= 0:
            return {"success": False, "mutation_outcome": "partial_or_unknown",
                    "error": "The CAM kernel produced an empty toolpath; "
                             "check the target shape and the cutting parameters."}

        stage = "post processing"
        processor = Processor.PostProcessorFactory.get_post_processor(
            job, postprocessor,
        )
        if processor is None:
            return {"success": False, "mutation_outcome": "partial_or_unknown",
                    "error": f"Post processor '{postprocessor}' not found; "
                             "check the post processor name."}
        sections = processor.export()
        if not sections:
            return {"success": False, "mutation_outcome": "partial_or_unknown",
                    "error": "The post processor returned no G-code."}
        size = _write_gcode(sections, target_path)

        toolpath_length = getattr(toolpath, "Length", None)
        FreeCAD.Console.PrintMessage(
            f"CAM profile '{operation.Name}' posted to G-code ({size} bytes) "
            f"via RPC.\n"
        )
        return {"success": True, "mutation_outcome": "completed",
                "document": doc.Name, "job": job.Name, "operation": operation.Name,
                "target_object": target.Name, "tool_diameter_mm": float(tool_diameter),
                "postprocessor": postprocessor,
                "toolpath": {"segments": segments,
                             "length_mm": float(toolpath_length) if toolpath_length is not None else None},
                "gcode": {"path": target_path, "size": size}}
    except Exception as e:
        for obj_name in created:
            try:
                FreeCAD.getDocument(doc_name).removeObject(obj_name)
            except Exception:
                pass
        return {"success": False, "mutation_outcome": "partial_or_unknown",
                "error": f"CAM profile failed during {stage}: {type(e).__name__}: {e}",
                "traceback": traceback.format_exc()}