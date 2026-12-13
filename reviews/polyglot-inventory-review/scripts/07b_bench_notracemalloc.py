from __future__ import annotations

import ctypes
import json
import subprocess
import sys
import time
from ctypes import wintypes
from pathlib import Path

BASE_DIR = Path(
    r"C:\Users\ktjn\.gemini\antigravity-cli\brain\9e944e3a-69a4-4d54-8dd2-a421e7290713\scratch\inventory-eval"
)
BENCH_DIR = BASE_DIR / "tmp" / "bench"
RESULTS_PATH = BASE_DIR / "results" / "07b_benchmarks_clean.json"


def _peak_rss_mb() -> float:
    class PROCESS_MEMORY_COUNTERS(ctypes.Structure):
        _fields_ = [
            ("cb", wintypes.DWORD),
            ("PageFaultCount", wintypes.DWORD),
            ("PeakWorkingSetSize", ctypes.c_size_t),
            ("WorkingSetSize", ctypes.c_size_t),
            ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPagedPoolUsage", ctypes.c_size_t),
            ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
            ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
            ("PagefileUsage", ctypes.c_size_t),
            ("PeakPagefileUsage", ctypes.c_size_t),
        ]

    psapi = ctypes.WinDLL("psapi")
    kernel32 = ctypes.WinDLL("kernel32")
    psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.POINTER(PROCESS_MEMORY_COUNTERS), wintypes.DWORD]
    psapi.GetProcessMemoryInfo.restype = wintypes.BOOL
    kernel32.GetCurrentProcess.restype = wintypes.HANDLE

    pmc = PROCESS_MEMORY_COUNTERS()
    pmc.cb = ctypes.sizeof(PROCESS_MEMORY_COUNTERS)
    if psapi.GetProcessMemoryInfo(kernel32.GetCurrentProcess(), ctypes.byref(pmc), pmc.cb):
        return round(pmc.PeakWorkingSetSize / (1024 * 1024), 2)
    return -1.0


def worker(ws_dir: Path, progress_path: Path) -> None:
    from modelable.compat.checker import analyze_impact, check_model_version_compatibility
    from modelable.compiler.workspace import discover_mdl_files, load_workspace
    from modelable.facets import normalize_workspace_facets
    from modelable.language.workspace import LanguageDocument, LanguageWorkspace
    from modelable.parser.ir import VersionMin
    from modelable.parser.parse import parse_text_to_ir_with_tree
    from modelable.planner.lineage import build_projection_lineage
    from modelable.registry.resolver import find_dependents, resolve_model_ref

    m: dict[str, object] = {}

    def _save() -> None:
        m["peak_rss_mb"] = _peak_rss_mb()
        progress_path.write_text(json.dumps(m, indent=2), encoding="utf-8")

    files = discover_mdl_files(ws_dir)
    sources = [(p, p.read_text(encoding="utf-8")) for p in files]
    m["file_count"] = len(files)
    m["total_mdl_bytes"] = sum(len(s.encode("utf-8")) for _, s in sources)
    _save()

    t0 = time.perf_counter()
    for p, txt in sources:
        parse_text_to_ir_with_tree(txt, path=str(p))
    m["parse_s"] = round(time.perf_counter() - t0, 4)
    _save()

    t0 = time.perf_counter()
    ws = load_workspace(ws_dir)
    m["load_validate_s"] = round(time.perf_counter() - t0, 4)
    m["errors_count"] = len(ws.errors)
    _save()

    t0 = time.perf_counter()
    rcnt = 0
    for d in ws.mdl.domains:
        for mname in d.models:
            resolve_model_ref(ws.mdl, f"{d.name}.{mname}", VersionMin(min_inclusive=1))
            rcnt += 1
    m["resolve_all_models_s"] = round(time.perf_counter() - t0, 4)
    m["resolved_model_count"] = rcnt
    _save()

    t0 = time.perf_counter()
    dcnt = 0
    for d in ws.mdl.domains:
        for mname, mvs in d.models.items():
            for i in range(len(mvs) - 1):
                check_model_version_compatibility(ws.mdl, d.name, mname, mvs[i].version, mvs[i + 1].version)
                dcnt += 1
    m["compat_all_pairs_s"] = round(time.perf_counter() - t0, 4)
    m["compat_pairs_count"] = dcnt
    _save()

    t0 = time.perf_counter()
    lcnt = 0
    for d in ws.mdl.domains:
        for pname, pvs in d.projections.items():
            for pv in pvs:
                build_projection_lineage(d.name, pname, pv, ws.mdl)
                lcnt += 1
    m["lineage_all_s"] = round(time.perf_counter() - t0, 4)
    m["lineage_count"] = lcnt
    _save()

    t0 = time.perf_counter()
    d0 = ws.mdl.domains[0].name
    if len(ws.mdl.domains[0].models["Entity00"]) >= 2:
        rep = check_model_version_compatibility(ws.mdl, d0, "Entity00", 1, 2)
        for dep in find_dependents(ws.mdl, d0, "Entity00", 1):
            analyze_impact(ws.mdl, rep, dep)
    m["single_model_impact_s"] = round(time.perf_counter() - t0, 4)
    _save()

    t0 = time.perf_counter()
    normalize_workspace_facets(ws)
    m["normalize_facets_once_s"] = round(time.perf_counter() - t0, 4)
    _save()

    # LSP single-edit latency (initialize once, then apply 1-char edit)
    lws = LanguageWorkspace()
    docs1 = tuple(LanguageDocument.from_text(p.as_uri(), txt, 1) for p, txt in sources)
    t0 = time.perf_counter()
    lws.synchronize(1, docs1)
    m["lsp_initial_sync_s"] = round(time.perf_counter() - t0, 4)
    _save()

    d_edit = LanguageDocument.from_text(docs1[0].uri, docs1[0].text.replace("sku: string", "sku: string ", 1), 2)
    t0 = time.perf_counter()
    lws.synchronize(2, (d_edit, *docs1[1:]))
    m["lsp_single_edit_sync_s"] = round(time.perf_counter() - t0, 4)
    _save()


def main() -> None:
    if len(sys.argv) >= 4 and sys.argv[1] == "--worker":
        worker(Path(sys.argv[2]), Path(sys.argv[3]))
        return

    # Generate stress if missing so all 5 scenarios are measured cleanly without tracemalloc
    stress_dir = BENCH_DIR / "stress"
    if not stress_dir.exists():
        from importlib.util import module_from_spec, spec_from_file_location
        spec = spec_from_file_location("b07", str(BASE_DIR / "scripts" / "07_benchmarks.py"))
        mod = module_from_spec(spec)
        assert spec and spec.loader
        spec.loader.exec_module(mod)
        mod.generate_scenario("stress", 500, 5, 20, 1000)

    scenarios = [
        ("small", 60),
        ("medium", 90),
        ("probe_2500", 120),
        ("large", 90),
        ("stress", 90),
    ]
    out = []
    for name, tout in scenarios:
        ws_dir = BENCH_DIR / name
        if not ws_dir.exists():
            continue
        prog = BENCH_DIR / f"{name}_clean_progress.json"
        if prog.exists():
            prog.unlink()
        proc = subprocess.Popen(
            [sys.executable, __file__, "--worker", str(ws_dir), str(prog)],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        t0 = time.perf_counter()
        timed_out = False
        try:
            _so, se = proc.communicate(timeout=tout)
            rc = proc.returncode
        except subprocess.TimeoutExpired:
            timed_out = True
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], capture_output=True)
            _so, se = proc.communicate()
            rc = -9
        wall_s = round(time.perf_counter() - t0, 3)
        metrics = json.loads(prog.read_text(encoding="utf-8")) if prog.exists() else None
        out.append({"scenario": name, "rc": rc, "timed_out": timed_out, "wall_s": wall_s, "metrics": metrics, "stderr": (se or "")[-500:]})
        RESULTS_PATH.write_text(json.dumps({"scenarios": out}, indent=2), encoding="utf-8")
        print(f"[clean] {name:12s} rc={rc} timeout={timed_out} wall={wall_s}s metrics={metrics}", flush=True)


if __name__ == "__main__":
    main()
