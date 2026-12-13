from __future__ import annotations

import ctypes
import json
import shutil
import subprocess
import sys
import time
import tracemalloc
from ctypes import wintypes
from pathlib import Path

BASE_DIR = Path(
    r"C:\Users\ktjn\.gemini\antigravity-cli\brain\9e944e3a-69a4-4d54-8dd2-a421e7290713\scratch\inventory-eval"
)
BENCH_DIR = BASE_DIR / "tmp" / "bench"
RESULTS_PATH = BASE_DIR / "results" / "07_benchmarks.json"
MODELABLE_EXE = r"C:\git\modelable\cli\.venv\Scripts\modelable.exe"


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

    pmc = PROCESS_MEMORY_COUNTERS()
    pmc.cb = ctypes.sizeof(PROCESS_MEMORY_COUNTERS)
    hproc = ctypes.windll.kernel32.GetCurrentProcess()
    ctypes.windll.psapi.GetProcessMemoryInfo(hproc, ctypes.byref(pmc), pmc.cb)
    return round(pmc.PeakWorkingSetSize / (1024 * 1024), 2)


def generate_scenario(name: str, domains: int, models_per_domain: int, versions_per_model: int, projections: int) -> Path:
    ws_dir = BENCH_DIR / name
    if ws_dir.exists():
        shutil.rmtree(ws_dir)
    ws_dir.mkdir(parents=True)

    proj_per_dom = projections // domains
    proj_rem = projections % domains

    for d_idx in range(domains):
        d_name = f"dom_{d_idx:03d}"
        lines = [
            f'domain {d_name} {{\n  owner: "team-{d_idx % 10}"',
            f"  semantic State @ 1 (additive): enum(active, inactive)",
        ]
        for m_idx in range(models_per_domain):
            m_name = f"Entity{m_idx:02d}"
            lines.append(
                f"  entity {m_name} @ 1 (additive) {{\n"
                f"    @key id: uuid\n"
                f"    sku: string\n"
                f"    qty: decimal(14, 4)\n"
                f"    status: State @ 1\n"
                f"  }}"
            )
            for v in range(2, versions_per_model + 1):
                lines.append(
                    f"  entity {m_name} @ {v} (additive) evolves @ {v - 1} {{\n"
                    f"    add ext_{v}?: string\n"
                    f"  }}"
                )
        n_proj = proj_per_dom + (1 if d_idx < proj_rem else 0)
        for p_idx in range(n_proj):
            target_d = f"dom_{(d_idx + 1) % domains:03d}"
            lines.append(
                f"  projection View{p_idx:03d} @ 1\n"
                f"    from {target_d}.Entity00 @ 1 as src\n"
                f"  {{\n"
                f"    id <- src.id\n"
                f"    sku <- src.sku\n"
                f"  }}"
            )
        lines.append("}")
        (ws_dir / f"{d_name}.mdl").write_text("\n".join(lines) + "\n", encoding="utf-8")
    return ws_dir


def worker_run(ws_dir: Path, run_codegen: bool, progress_path: Path) -> dict[str, object]:
    from modelable.compat.checker import analyze_impact, check_model_version_compatibility
    from modelable.compiler.workspace import discover_mdl_files, load_workspace
    from modelable.emitters.json_schema import emit_json_schema
    from modelable.emitters.protobuf import emit_protobuf
    from modelable.emitters.rust import emit_rust
    from modelable.emitters.sql import emit_sql
    from modelable.emitters.typescript import emit_typescript
    from modelable.facets import normalize_workspace_facets
    from modelable.language.workspace import LanguageDocument, LanguageWorkspace
    from modelable.parser.ir import VersionMin
    from modelable.parser.parse import parse_text_to_ir_with_tree
    from modelable.planner.lineage import build_projection_lineage
    from modelable.planner.plans import build_plan_documents
    from modelable.planner.protocol import PLAN_V1_SCHEMA
    from modelable.registry.resolver import find_dependents, resolve_model_ref

    tracemalloc.start()
    metrics: dict[str, object] = {}

    def _save() -> None:
        _cur, peak_py = tracemalloc.get_traced_memory()
        metrics["peak_python_heap_mb"] = round(peak_py / (1024 * 1024), 2)
        metrics["peak_rss_mb"] = _peak_rss_mb()
        progress_path.write_text(json.dumps(metrics, indent=2), encoding="utf-8")

    files = discover_mdl_files(ws_dir)
    sources = [(p, p.read_text(encoding="utf-8")) for p in files]
    metrics["file_count"] = len(files)
    metrics["total_mdl_bytes"] = sum(len(s.encode("utf-8")) for _, s in sources)
    _save()

    # 1. Pure parsing time
    t0 = time.perf_counter()
    for path, text in sources:
        parse_text_to_ir_with_tree(text, path=str(path))
    metrics["parse_s"] = round(time.perf_counter() - t0, 4)
    _save()

    # 2. Full load + validate
    t0 = time.perf_counter()
    ws = load_workspace(ws_dir)
    metrics["load_validate_s"] = round(time.perf_counter() - t0, 4)
    metrics["errors_count"] = len(ws.errors)
    _save()

    # 3. Dependency resolution (resolve every unique model)
    t0 = time.perf_counter()
    resolved_count = 0
    for d in ws.mdl.domains:
        for mname in d.models:
            resolve_model_ref(ws.mdl, f"{d.name}.{mname}", VersionMin(min_inclusive=1))
            resolved_count += 1
    metrics["resolve_all_models_s"] = round(time.perf_counter() - t0, 4)
    metrics["resolved_model_count"] = resolved_count
    _save()

    # 4. Compatibility diff across consecutive versions
    t0 = time.perf_counter()
    diff_count = 0
    for d in ws.mdl.domains:
        for mname, mvs in d.models.items():
            for idx in range(len(mvs) - 1):
                check_model_version_compatibility(ws.mdl, d.name, mname, mvs[idx].version, mvs[idx + 1].version)
                diff_count += 1
    metrics["compat_all_pairs_s"] = round(time.perf_counter() - t0, 4)
    metrics["compat_pairs_count"] = diff_count
    _save()

    # 5. Lineage computation across all projections
    t0 = time.perf_counter()
    lin_count = 0
    for d in ws.mdl.domains:
        for pname, pvs in d.projections.items():
            for pv in pvs:
                build_projection_lineage(d.name, pname, pv, ws.mdl)
                lin_count += 1
    metrics["lineage_all_s"] = round(time.perf_counter() - t0, 4)
    metrics["lineage_count"] = lin_count
    _save()

    # 6. Single-model change impact
    t0 = time.perf_counter()
    d0 = ws.mdl.domains[0].name
    if len(ws.mdl.domains[0].models["Entity00"]) >= 2:
        rep = check_model_version_compatibility(ws.mdl, d0, "Entity00", 1, 2)
        deps = find_dependents(ws.mdl, d0, "Entity00", 1)
        for dep in deps:
            analyze_impact(ws.mdl, rep, dep)
    metrics["single_model_impact_s"] = round(time.perf_counter() - t0, 4)
    _save()

    # 7. Facets normalization once
    t0 = time.perf_counter()
    normalize_workspace_facets(ws)
    metrics["normalize_facets_once_s"] = round(time.perf_counter() - t0, 4)
    _save()

    # 8. LSP / LanguageWorkspace 1-char edit latency
    lws = LanguageWorkspace()
    docs_v1 = tuple(LanguageDocument.from_text(p.as_uri(), text, 1) for p, text in sources)
    t0 = time.perf_counter()
    lws.synchronize(1, docs_v1)
    metrics["lsp_initial_sync_s"] = round(time.perf_counter() - t0, 4)
    _save()

    first_doc = docs_v1[0]
    edited_doc = LanguageDocument.from_text(first_doc.uri, first_doc.text.replace("sku: string", "sku: string ", 1), 2)
    docs_v2 = (edited_doc, *docs_v1[1:])
    t0 = time.perf_counter()
    lws.synchronize(2, docs_v2)
    metrics["lsp_single_edit_sync_s"] = round(time.perf_counter() - t0, 4)
    _save()

    # 9. Plan documents + Codegen (on small & medium)
    if run_codegen:
        out_tmp = ws_dir / "_out"
        for name, fn in [
            ("build_plan_documents", lambda: build_plan_documents(ws, schema=PLAN_V1_SCHEMA)),
            ("emit_json_schema", lambda: emit_json_schema(ws, out_tmp / "js")),
            ("emit_typescript", lambda: emit_typescript(ws, out_tmp / "ts")),
            ("emit_rust", lambda: emit_rust(ws, out_tmp / "rs")),
            ("emit_protobuf", lambda: emit_protobuf(ws, out_tmp / "pb")),
            ("emit_sql_postgres", lambda: emit_sql(ws, out_tmp / "sql", "postgres")),
        ]:
            t0 = time.perf_counter()
            fn()
            metrics[f"{name}_s"] = round(time.perf_counter() - t0, 4)
            _save()

    tracemalloc.stop()
    return metrics


def run_scenario_isolated(name: str, domains: int, models_per_domain: int, versions_per_model: int, projections: int, timeout_s: int = 120) -> dict[str, object]:
    t_gen0 = time.perf_counter()
    ws_dir = generate_scenario(name, domains, models_per_domain, versions_per_model, projections)
    gen_s = round(time.perf_counter() - t_gen0, 3)

    progress_path = BENCH_DIR / f"{name}_progress.json"
    if progress_path.exists():
        progress_path.unlink()

    run_codegen = (domains * models_per_domain * versions_per_model) <= 200
    proc = subprocess.Popen(
        [sys.executable, __file__, "--worker", str(ws_dir), "1" if run_codegen else "0", str(progress_path)],
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    timed_out = False
    t0 = time.perf_counter()
    try:
        stdout, stderr = proc.communicate(timeout=timeout_s)
        rc = proc.returncode
    except subprocess.TimeoutExpired:
        timed_out = True
        subprocess.run(["taskkill", "/T", "/F", "/PID", str(proc.pid)], capture_output=True)
        stdout, stderr = proc.communicate()
        rc = -9
    wall_s = round(time.perf_counter() - t0, 3)

    cli_validate = None
    if not timed_out and (domains * models_per_domain * versions_per_model) <= 2500:
        t_cli = time.perf_counter()
        p_cli = subprocess.Popen([MODELABLE_EXE, "validate", str(ws_dir)], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        try:
            c_out, _c_err = p_cli.communicate(timeout=60)
            cli_validate = {"rc": p_cli.returncode, "wall_s": round(time.perf_counter() - t_cli, 3), "stdout": c_out.strip()[:300]}
        except subprocess.TimeoutExpired:
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(p_cli.pid)], capture_output=True)
            p_cli.communicate()
            cli_validate = {"rc": -9, "timed_out": True, "wall_s": round(time.perf_counter() - t_cli, 3)}

    parsed_worker = None
    if progress_path.exists():
        try:
            parsed_worker = json.loads(progress_path.read_text(encoding="utf-8"))
        except Exception:
            pass
    if parsed_worker is None and stdout.strip():
        try:
            parsed_worker = json.loads(stdout.strip().splitlines()[-1])
        except Exception:
            parsed_worker = {"raw_stdout": stdout[-1000:]}

    return {
        "scenario": name,
        "definition": {
            "domains": domains,
            "models_per_domain": models_per_domain,
            "versions_per_model": versions_per_model,
            "model_declarations": domains * models_per_domain * versions_per_model,
            "projections": projections,
        },
        "generate_s": gen_s,
        "worker_timed_out": timed_out,
        "worker_rc": rc,
        "worker_wall_s": wall_s,
        "worker_metrics": parsed_worker,
        "worker_stderr": stderr.strip()[-1000:] if stderr else "",
        "cli_validate": cli_validate,
    }


def main() -> None:
    if len(sys.argv) >= 5 and sys.argv[1] == "--worker":
        ws_dir = Path(sys.argv[2])
        run_codegen = sys.argv[3] == "1"
        progress_path = Path(sys.argv[4])
        print(json.dumps(worker_run(ws_dir, run_codegen, progress_path)), flush=True)
        return

    if BENCH_DIR.exists():
        shutil.rmtree(BENCH_DIR)
    BENCH_DIR.mkdir(parents=True)
    RESULTS_PATH.parent.mkdir(parents=True, exist_ok=True)

    scenarios = [
        ("small", 5, 10, 2, 20, 90),
        ("medium", 20, 10, 5, 100, 120),
        ("probe_2500", 25, 10, 10, 200, 120),
        ("large", 100, 10, 10, 500, 150),
        ("stress", 500, 5, 20, 1000, 150),
    ]
    all_results = []
    for name, doms, mpd, vpm, projs, tout in scenarios:
        print(f"Running benchmark scenario: {name} ({doms} domains, {doms*mpd*vpm} model decls, {projs} projections)...", flush=True)
        r = run_scenario_isolated(name, doms, mpd, vpm, projs, timeout_s=tout)
        all_results.append(r)
        print(f"  -> rc={r['worker_rc']} timeout={r['worker_timed_out']} wall={r['worker_wall_s']}s", flush=True)
        RESULTS_PATH.write_text(json.dumps({"scenarios": all_results}, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()
