#!/usr/bin/env python3
"""FreeCAD machine benchmark: which CAD tasks does this machine handle?

Runs a set of reference operations at increasing scale and reports wall-time
plus a per-point verdict, so the machine's capacity profile is visible:

  * booleans     -- fuse/cut/common over N solids (Part::MultiFuse etc.)
  * part_design  -- K bodies with sketch+pad, and a pocket chain in one body
  * measurements -- mass reports + pairwise interference over N solids
  * techdraw     -- drawing page with K projected views + DXF export
  * meshing      -- surface meshing (OCCT) at decreasing deflection;
                    FEM volume meshing availability is probed, not timed.

The operations go through the same addon code paths the MCP tools use
(rpc_server.*), minus the RPC/GUI transport, so the numbers reflect what an
agent experiences through the server.

Usage (headless, via freecadcmd):

    freecadcmd-daily scripts/benchmark_freecad.py -- \\
        --json benchmark.json --report benchmark.md

freecadcmd forwards script arguments only after a ``--`` separator, and it runs
script files without setting ``__name__ == "__main__"``, hence the entry-point
handling at the bottom of this file. ``--quick`` trims the scales; ``--tasks``
selects a subset (booleans,part_design,measurements,techdraw,meshing).

The console summary and the Markdown report are in Russian (operator-facing
artefact); the JSON uses English keys for machine processing.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import shutil
import signal
import socket
import statistics
import sys
import tempfile
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
ADDON_PATH = REPO_ROOT / "addon" / "FreeCADMCP"
if str(ADDON_PATH) not in sys.path:
    sys.path.insert(0, str(ADDON_PATH))

try:
    import FreeCAD as App
except ImportError:  # pragma: no cover - only outside FreeCAD
    sys.exit(
        "This benchmark must run inside FreeCAD:\n"
        "  freecadcmd-daily scripts/benchmark_freecad.py -- --json out.json"
    )

ALL_TASKS = ("booleans", "part_design", "measurements", "techdraw", "meshing")

# Full scale ladders; --quick trims them to a fast smoke run.
SCALES = {
    "full": {
        "booleans_n": [2, 5, 10, 20, 50],
        "pd_bodies_k": [1, 2, 5, 10, 20],
        "pd_chain_k": [1, 2, 5, 10, 20],
        "measurements_n": [5, 10, 20, 40],
        "techdraw_k": [1, 5, 10, 20],
        "meshing_d": [1.0, 0.5, 0.25, 0.1, 0.05],
    },
    "quick": {
        "booleans_n": [2, 5, 10],
        "pd_bodies_k": [1, 5],
        "pd_chain_k": [1, 5],
        "measurements_n": [5, 10],
        "techdraw_k": [1, 5],
        "meshing_d": [0.5, 0.1],
    },
}

# Verdict bands (seconds) and their Russian labels.
VERDICT_BANDS = ((0.5, "быстро"), (5.0, "нормально"), (30.0, "медленно"))
VERDICT_SLOW = "тяжело"
VERDICT_ERROR = "ошибка"
VERDICT_NA = "недоступно"


class BenchmarkTimeout(Exception):
    """Raised when a single scale point exceeds its time budget."""


def _set_alarm(seconds: float) -> None:
    def handler(signum, frame):  # noqa: ARG001 - signal handler signature
        raise BenchmarkTimeout()

    signal.signal(signal.SIGALRM, handler)
    signal.setitimer(signal.ITIMER_REAL, seconds)


def _clear_alarm() -> None:
    signal.setitimer(signal.ITIMER_REAL, 0)


def run_point(fn, timeout: float):
    """Run one benchmark point; return (seconds|None, note).

    Best-effort timeout: the alarm fires at Python bytecode boundaries, so a
    long C-level OCCT call may run past it before the exception lands.
    """
    _set_alarm(timeout)
    start = time.perf_counter()
    try:
        fn()
        return time.perf_counter() - start, ""
    except BenchmarkTimeout:
        return None, f"timeout > {timeout:g} c"
    except Exception as exc:
        return None, f"{type(exc).__name__}: {exc}"
    finally:
        _clear_alarm()


def timed_repeat(fn, timeout: float, repeat: int):
    """Run a point ``repeat`` times; return (median_seconds|None, note)."""
    times: list[float] = []
    note = ""
    for _ in range(max(1, repeat)):
        seconds, point_note = run_point(fn, timeout)
        note = point_note or note
        if seconds is not None:
            times.append(seconds)
    if not times:
        return None, note
    return statistics.median(times), note


def verdict_of(seconds):
    if seconds is None:
        return VERDICT_ERROR
    for limit, label in VERDICT_BANDS:
        if seconds < limit:
            return label
    return VERDICT_SLOW


def record(results: dict, task: str, label: str, scale: str,
           seconds, note: str = "") -> None:
    results.setdefault(task, {}).setdefault(label, []).append({
        "scale": scale,
        "seconds": round(seconds, 4) if seconds is not None else None,
        "verdict": verdict_of(seconds),
        "note": note,
    })


def with_growth(points: list[dict]) -> None:
    """Annotate consecutive points with the time ratio between them."""
    for prev, cur in zip(points, points[1:]):
        a, b = prev.get("seconds"), cur.get("seconds")
        if a and b and a > 0:
            cur["growth"] = round(b / a, 2)


# --------------------------------------------------------------------------
# Machine info
# --------------------------------------------------------------------------

def _cpu_model() -> str:
    try:
        with open("/proc/cpuinfo", encoding="utf-8", errors="replace") as handle:
            for line in handle:
                if line.lower().startswith("model name"):
                    return line.split(":", 1)[1].strip()
    except OSError:
        pass
    return platform.processor() or "unknown"


def _core_count() -> int:
    try:
        return len(os.sched_getaffinity(0))
    except (AttributeError, OSError):
        return os.cpu_count() or 0


def _ram_total_gb() -> float:
    try:
        with open("/proc/meminfo", encoding="utf-8", errors="replace") as handle:
            for line in handle:
                if line.startswith("MemTotal:"):
                    kilobytes = int(line.split()[1])
                    return round(kilobytes / 1024 / 1024, 1)
    except (OSError, ValueError):
        pass
    return 0.0


def mesher_availability() -> dict:
    """Which meshers/solvers exist on this machine (binaries + modules)."""
    info = {
        "gmsh_binary": shutil.which("gmsh") is not None,
        "netgen_binary": shutil.which("netgen") is not None,
        "ccx_binary": shutil.which("ccx") is not None,
    }
    for module in ("netgen", "gmsh"):
        try:
            __import__(module)
            info[f"{module}_module"] = True
        except Exception:
            info[f"{module}_module"] = False
    info["volume_meshing_usable"] = bool(
        info["gmsh_binary"] or info["netgen_binary"]
        or info["netgen_module"] or info["gmsh_module"]
    )
    return info


def machine_info(mesher: dict, quick: bool, repeat: int, timeout: float) -> dict:
    return {
        "generated_at": time.strftime("%Y-%m-%d %H:%M:%S %z"),
        "host": socket.gethostname(),
        "os": f"{platform.system()} {platform.release()} ({platform.machine()})",
        "cpu": _cpu_model(),
        "cores": _core_count(),
        "ram_total_gb": _ram_total_gb(),
        "freecad": ".".join(App.Version()[:3]),
        "python": platform.python_version(),
        "quick": quick,
        "repeat": repeat,
        "point_timeout_s": timeout,
        "meshers": mesher,
    }


# --------------------------------------------------------------------------
# Benchmark tasks (each goes through rpc_server.* like the MCP tools do)
# --------------------------------------------------------------------------

def bench_booleans(results: dict, scales: list[int], timeout: float, repeat: int) -> None:
    from rpc_server.solids import boolean_operation

    for operation in ("fuse", "cut", "common"):
        for count in scales:
            def run(count=count, operation=operation):
                doc = App.newDocument(f"bench_bool_{operation}_{count}")
                try:
                    names = []
                    for index in range(count):
                        box = doc.addObject("Part::Box", f"B{index}")
                        box.Length = box.Width = box.Height = 10.0
                        box.Placement.Base = App.Vector(
                            (index % 8) * 6.0, (index // 8) * 6.0, 0.0)
                        names.append(box.Name)
                    doc.recompute()
                    boolean_operation(doc, operation, names)
                finally:
                    App.closeDocument(doc.Name)

            seconds, note = timed_repeat(run, timeout, repeat)
            record(results, "booleans", operation, f"N={count}", seconds, note)


def bench_part_design(results: dict, bodies_k: list[int], chain_k: list[int],
                      timeout: float, repeat: int) -> None:
    from rpc_server.part_design import create_body, create_pad, create_pocket
    from rpc_server.sketches import create_sketch

    for count in bodies_k:
        def run(count=count):
            doc = App.newDocument(f"bench_pd_bodies_{count}")
            try:
                for index in range(count):
                    body = f"Body{index}"
                    create_body(doc, body)
                    create_sketch(doc, f"S{index}",
                                  geometry=[{"type": "circle",
                                             "center": [0, 0], "radius": 5.0}],
                                  body_name=body)
                    create_pad(doc, body, f"S{index}", 10.0)
            finally:
                App.closeDocument(doc.Name)

        seconds, note = timed_repeat(run, timeout, repeat)
        record(results, "part_design", "bodies", f"K={count}", seconds, note)

    for count in chain_k:
        def run(count=count):
            doc = App.newDocument(f"bench_pd_chain_{count}")
            try:
                create_body(doc, "Body")
                create_sketch(doc, "Base",
                              geometry=[{"type": "circle",
                                         "center": [0, 0], "radius": 20.0}],
                              body_name="Body")
                create_pad(doc, "Body", "Base", 10.0)
                for index in range(count):
                    offset = -16.0 + 32.0 * (index / max(count - 1, 1))
                    create_sketch(doc, f"H{index}",
                                  geometry=[{"type": "circle",
                                             "center": [offset, 0], "radius": 1.5}],
                                  body_name="Body")
                    create_pocket(doc, "Body", f"H{index}", 5.0, reversed_=True)
            finally:
                App.closeDocument(doc.Name)

        seconds, note = timed_repeat(run, timeout, repeat)
        record(results, "part_design", "pockets", f"K={count}", seconds, note)


def bench_measurements(results: dict, scales: list[int], timeout: float, repeat: int) -> None:
    from rpc_server.measurements import (
        interference_pairs, measure_angle, measure_distance, shape_report,
    )

    for count in scales:
        def run(count=count):
            doc = App.newDocument(f"bench_meas_{count}")
            try:
                names = []
                for index in range(count):
                    box = doc.addObject("Part::Box", f"B{index}")
                    box.Length = box.Width = box.Height = 10.0
                    box.Placement.Base = App.Vector(index * 20.0, 0, 0)
                    names.append(box.Name)
                doc.recompute()
                entries = [(name, doc.getObject(name).Shape) for name in names]
                for _name, shape in entries:
                    shape_report(shape)
                interference_pairs(entries)
                measure_distance(doc, "B0", f"B{count - 1}")
                measure_angle(doc, "B0", f"B{count - 1}")
            finally:
                App.closeDocument(doc.Name)

        seconds, note = timed_repeat(run, timeout, repeat)
        record(results, "measurements", "mass+interference", f"N={count}", seconds, note)


def bench_techdraw(results: dict, scales: list[int], timeout: float, repeat: int) -> None:
    from rpc_server.drawings import create_page, export_page

    for count in scales:
        def run(count=count):
            doc = App.newDocument(f"bench_td_{count}")
            try:
                views = []
                for index in range(count):
                    box = doc.addObject("Part::Box", f"B{index}")
                    box.Length = box.Width = box.Height = 10.0
                    box.Placement.Base = App.Vector(index * 15.0, 0, 0)
                    views.append({
                        "object_name": box.Name,
                        "direction": {"x": 0, "y": 0, "z": 1},
                        "x_direction": {"x": 1, "y": 0, "z": 0},
                    })
                doc.recompute()
                page_result = create_page(doc, "Page", None, views)
                page = doc.getObject(page_result["page_name"])
                with tempfile.TemporaryDirectory() as folder:
                    export_page(page, "dxf", os.path.join(folder, "bench.dxf"), doc)
            finally:
                App.closeDocument(doc.Name)

        seconds, note = timed_repeat(run, timeout, repeat)
        record(results, "techdraw", "page+views+dxf", f"K={count}", seconds, note)


def bench_meshing(results: dict, deflections: list[float], timeout: float, repeat: int) -> None:
    import MeshPart

    doc = App.newDocument("bench_mesh")
    sphere = doc.addObject("Part::Sphere", "Sph")
    sphere.Radius = 10.0
    doc.recompute()
    try:
        for deflection in deflections:
            counts: list[tuple[int, int]] = []

            def run(deflection=deflection, counts=counts):
                mesh = MeshPart.meshFromShape(
                    Shape=sphere.Shape, LinearDeflection=deflection,
                    AngularDeflection=0.5, Relative=False)
                counts.append((mesh.CountPoints, mesh.CountFacets))

            seconds, note = timed_repeat(run, timeout, repeat)
            record(results, "meshing", "surface", f"d={deflection}", seconds, note)
            if counts:
                points, facets = counts[-1]
                results["meshing"]["surface"][-1]["note"] = (
                    f"{points} nodes, {facets} facets" +
                    (f"; {note}" if note else ""))
    finally:
        App.closeDocument(doc.Name)


def record_fem_meshing(results: dict, mesher: dict) -> None:
    """Report FEM volume-meshing availability (not timed)."""
    if mesher["volume_meshing_usable"]:
        record(results, "fem_meshing", "volume", "-", None,
               "мешер доступен — таймировать FEM-мешинг в v1 не реализовано")
        results["fem_meshing"]["volume"][-1]["verdict"] = "готово к запуску"
        return
    missing = []
    if not mesher["gmsh_binary"] and not mesher["gmsh_module"]:
        missing.append("gmsh")
    if not mesher["netgen_binary"] and not mesher["netgen_module"]:
        missing.append("netgen")
    note = (f"headless-мешера объёмных сеток нет ({', '.join(missing)} отсутствуют)"
            f"; CalculiX (ccx) {'установлен' if mesher['ccx_binary'] else 'отсутствует'}")
    record(results, "fem_meshing", "volume", "-", None, note)
    results["fem_meshing"]["volume"][-1]["verdict"] = VERDICT_NA


# --------------------------------------------------------------------------
# Output: console (RU), Markdown report (RU), JSON (EN keys)
# --------------------------------------------------------------------------

TASK_TITLES = {
    "booleans": "Булевы операции (fuse/cut/common)",
    "part_design": "Part Design (корпуса и операции)",
    "measurements": "Измерения (масс-отчёты + пересечения)",
    "techdraw": "TechDraw (лист, виды, DXF-экспорт)",
    "meshing": "Поверхностный мешинг (OCCT)",
    "fem_meshing": "FEM-сетка (объёмный мешинг)",
}

LABEL_TITLES = {
    "fuse": "fuse (объединение)",
    "cut": "cut (вычитание)",
    "common": "common (пересечение)",
    "bodies": "корпуса (эскиз+pad)",
    "pockets": "цепочка карманов в одном корпусе",
    "mass+interference": "масс-отчёты + пересечения",
    "page+views+dxf": "лист + виды + DXF",
    "surface": "сетка сферы r=10",
    "volume": "объёмная сетка",
}


def _fmt_seconds(seconds) -> str:
    return f"{seconds:.3f}" if isinstance(seconds, (int, float)) else "—"


def _growth_cell(point: dict) -> str:
    growth = point.get("growth")
    return f"×{growth:.1f}" if isinstance(growth, (int, float)) else "—"


def console_summary(meta: dict, results: dict) -> None:
    print("=" * 72)
    print("ПРОФИЛЬ МАШИНЫ: FreeCAD-задачи (headless)")
    print("=" * 72)
    print(f"Хост: {meta['host']} | ОС: {meta['os']}")
    print(f"CPU: {meta['cpu']} | ядер: {meta['cores']} | RAM: {meta['ram_total_gb']} ГБ")
    print(f"FreeCAD: {meta['freecad']} | Python: {meta['python']}")
    meshers = meta["meshers"]
    print(f"Мешеры: gmsh={'да' if meshers['gmsh_binary'] else 'нет'}, "
          f"netgen={'да' if meshers['netgen_binary'] else 'нет'}, "
          f"ccx={'да' if meshers['ccx_binary'] else 'нет'}")
    print("-" * 72)
    for task in results:
        print(f"\n## {TASK_TITLES.get(task, task)}")
        for label, points in results[task].items():
            title = LABEL_TITLES.get(label, label)
            print(f"  {title}:")
            for point in points:
                note = f"  ({point['note']})" if point["note"] else ""
                print(f"    {point['scale']:<8} {_fmt_seconds(point['seconds']):>8} c"
                      f"  [{point['verdict']}] рост {_growth_cell(point)}{note}")
    print()


def _conclusions(results: dict) -> list[str]:
    """Auto-generated capacity statements per task/label."""
    lines: list[str] = []
    for task, labels in results.items():
        for label, points in labels.items():
            timed = [p for p in points if p["seconds"] is not None]
            title = LABEL_TITLES.get(label, label)
            if not timed:
                note = points[-1].get("note", "") if points else ""
                lines.append(f"- {title}: {points[-1]['verdict']}"
                             + (f" — {note}" if note else ""))
                continue
            comfortable = [p for p in timed if p["verdict"] in ("быстро", "нормально")]
            worst = max(timed, key=lambda p: p["seconds"])
            if comfortable:
                last = comfortable[-1]
                lines.append(f"- {title}: комфортно до {last['scale']} "
                             f"({_fmt_seconds(last['seconds'])} c)")
            if worst["verdict"] in ("медленно", "тяжело"):
                lines.append(f"  на {worst['scale']} — {_fmt_seconds(worst['seconds'])} c "
                             f"({worst['verdict']})")
    return lines


def markdown_report(meta: dict, results: dict) -> str:
    meshers = meta["meshers"]
    lines = [
        "# Профиль машины: FreeCAD-задачи",
        "",
        f"- Сгенерировано: {meta['generated_at']}",
        f"- Хост: {meta['host']}, ОС: {meta['os']}",
        f"- CPU: {meta['cpu']} ({meta['cores']} ядер), RAM: {meta['ram_total_gb']} ГБ",
        f"- FreeCAD {meta['freecad']}, Python {meta['python']}",
        f"- Мешеры: gmsh — {'да' if meshers['gmsh_binary'] or meshers['gmsh_module'] else 'нет'}, "
        f"netgen — {'да' if meshers['netgen_binary'] or meshers['netgen_module'] else 'нет'}, "
        f"ccx — {'да' if meshers['ccx_binary'] else 'нет'}",
        f"- Режим: {'быстрый (--quick)' if meta['quick'] else 'полный'}, "
        f"повторов на точку: {meta['repeat']}, таймаут точки: {meta['point_timeout_s']:g} c",
        "",
        "Операции идут через те же пути addon-кода (rpc_server.*), что и MCP-тулы,",
        "без RPC/GUI-транспорта. Вердикты: <0.5 c — быстро, <5 c — нормально,",
        "<30 c — медленно, ≥30 c — тяжело. «Рост» — отношение времени к предыдущей",
        "точке той же серии.",
        "",
        "## Сводный профиль",
        "",
        "| Задача | Серия | Масштаб | Время, c | Вердикт | Рост | Примечание |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    for task in results:
        for label, points in results[task].items():
            task_title = TASK_TITLES.get(task, task)
            label_title = LABEL_TITLES.get(label, label)
            for point in points:
                lines.append(
                    f"| {task_title} | {label_title} | {point['scale']} "
                    f"| {_fmt_seconds(point['seconds'])} | {point['verdict']} "
                    f"| {_growth_cell(point)} | {point['note'] or '—'} |")
    lines += ["", "## Выводы", ""]
    conclusions = _conclusions(results)
    lines += conclusions if conclusions else ["- (нет данных)"]
    lines += ["", "## Рекомендации", ""]
    lines += _recommendations(results, meshers)
    lines.append("")
    return "\n".join(lines)


def _recommendations(results: dict, meshers: dict) -> list[str]:
    recs: list[str] = []
    booleans = results.get("booleans", {})
    if booleans:
        recs.append("- Булевы операции — самый быстрый класс задач; держите N тел в "
                    "зонах «комфортно» из выводов, крупные fuse делите на каскады.")
    pd = results.get("part_design", {})
    if pd:
        recs.append("- Part Design: цепочки операций линейно удорожаются; для сложных "
                    "моделей батчьте независимые корпуса отдельными документами.")
    meas = results.get("measurements", {})
    if meas:
        recs.append("- Измерения с пересечениями — O(n²): выбирайте подмножество фигур "
                    "вместо всего документа при большом N.")
    td = results.get("techdraw", {})
    if td:
        recs.append("- TechDraw-листы с большим числом видов и DXF-экспорт — следите "
                    "за вердиктом на максимальном масштабе.")
    if not meshers["volume_meshing_usable"]:
        recs.append("- FEM-объёмный мешинг headless недоступен (нет gmsh/netgen). "
                    "Варианты: установить gmsh/netgen, либо мешать вне FreeCAD и "
                    "импортировать сетку; CalculiX (ccx) для решения уже есть.")
    else:
        recs.append("- FEM-объёмный мешинг доступен; таймировать его в этой версии "
                    "бенчмарка не реализовано.")
    return recs


# --------------------------------------------------------------------------
# Entry point
# --------------------------------------------------------------------------

def _cli_argv() -> list[str]:
    """Extract script arguments from a freecadcmd-style or plain argv."""
    argv = list(sys.argv[1:])
    if "--" in argv:
        return argv[argv.index("--") + 1:]
    script_name = Path(__file__).name
    return [arg for arg in argv
            if arg != sys.argv[0] and not arg.endswith(".py")
            and "freecadcmd" not in arg]


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="FreeCAD machine benchmark (run via freecadcmd, args after --).")
    parser.add_argument("--json", default=os.environ.get("FREECAD_BENCHMARK_JSON"),
                        help="write machine-readable results to this path")
    parser.add_argument("--report", default=os.environ.get("FREECAD_BENCHMARK_REPORT"),
                        help="write the Russian Markdown report to this path")
    parser.add_argument("--tasks", default=os.environ.get("FREECAD_BENCHMARK_TASKS"),
                        help=f"comma-separated subset of: {','.join(ALL_TASKS)}")
    parser.add_argument("--quick", action="store_true",
                        default=os.environ.get("FREECAD_BENCHMARK_QUICK") == "1",
                        help="trim the scale ladders to a fast smoke run")
    parser.add_argument("--repeat", type=int, default=1,
                        help="repetitions per point, median is reported (default 1)")
    parser.add_argument("--point-timeout", type=float, default=120.0,
                        help="per-point timeout in seconds (default 120)")
    return parser.parse_args(_cli_argv())


def main() -> int:
    args = parse_args()
    tasks = ALL_TASKS
    if args.tasks:
        selected = {item.strip() for item in args.tasks.split(",") if item.strip()}
        unknown = selected - set(ALL_TASKS)
        if unknown:
            print(f"Unknown tasks: {', '.join(sorted(unknown))}", file=sys.stderr)
            return 2
        tasks = tuple(task for task in ALL_TASKS if task in selected)

    scales = SCALES["quick" if args.quick else "full"]
    mesher = mesher_availability()
    meta = machine_info(mesher, args.quick, args.repeat, args.point_timeout)
    results: dict = {}

    print(f"FreeCAD {meta['freecad']} benchmark; tasks: {', '.join(tasks)}; "
          f"{'quick' if args.quick else 'full'} scales", flush=True)

    if "booleans" in tasks:
        print("[1/5] booleans ...", flush=True)
        bench_booleans(results, scales["booleans_n"], args.point_timeout, args.repeat)
    if "part_design" in tasks:
        print("[2/5] part_design ...", flush=True)
        bench_part_design(results, scales["pd_bodies_k"], scales["pd_chain_k"],
                          args.point_timeout, args.repeat)
    if "measurements" in tasks:
        print("[3/5] measurements ...", flush=True)
        bench_measurements(results, scales["measurements_n"],
                           args.point_timeout, args.repeat)
    if "techdraw" in tasks:
        print("[4/5] techdraw ...", flush=True)
        bench_techdraw(results, scales["techdraw_k"], args.point_timeout, args.repeat)
    if "meshing" in tasks:
        print("[5/5] meshing ...", flush=True)
        bench_meshing(results, scales["meshing_d"], args.point_timeout, args.repeat)
        record_fem_meshing(results, mesher)

    for labels in results.values():
        for points in labels.values():
            with_growth(points)

    console_summary(meta, results)

    if args.json:
        payload = {"meta": meta, "results": results}
        Path(args.json).write_text(
            json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8")
        print(f"JSON written to {args.json}")
    if args.report:
        Path(args.report).write_text(markdown_report(meta, results), encoding="utf-8")
        print(f"Report written to {args.report}")
    return 0


# freecadcmd runs script files with __name__ set to the file stem rather than
# "__main__" (verified on freecad-daily 1.1.0), so match both cases.
if __name__ in ("__main__", Path(__file__).stem):
    raise SystemExit(main())