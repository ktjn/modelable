from __future__ import annotations

import json
import shutil
import subprocess
import time
from pathlib import Path

from modelable.compiler.workspace import load_workspace
from modelable.emitters.targets import list_implemented_codegen_targets
from modelable.facets import normalize_workspace_facets
from modelable.planner.lineage import build_projection_lineage
from modelable.planner.plans import build_plan
from modelable.planner.protocol import PLAN_V1_SCHEMA

BASE_DIR = Path(
    r"C:\Users\ktjn\.gemini\antigravity-cli\brain\9e944e3a-69a4-4d54-8dd2-a421e7290713\scratch\inventory-eval"
)
FULL_DIR = BASE_DIR / "workspace" / "full"
PROBE_DIR = BASE_DIR / "workspace" / "polyglot-probe"
GEN_FULL = BASE_DIR / "generated" / "full"
GEN_PROBE = BASE_DIR / "generated" / "polyglot-probe"
RESULTS_PATH = BASE_DIR / "results" / "01_compile_matrix.json"
MODELABLE_EXE = r"C:\git\modelable\cli\.venv\Scripts\modelable.exe"


def count_workspace_metrics(ws_dir: Path) -> dict[str, object]:
    t0 = time.perf_counter()
    ws = load_workspace(ws_dir)
    load_s = time.perf_counter() - t0
    mdl = ws.mdl
    unique_models = 0
    model_versions = 0
    kind_counts: dict[str, int] = {}
    projections = 0
    projection_versions = 0
    semantic_types = 0
    enum_projections = 0
    apis = 0
    indexes = 0
    for d in mdl.domains:
        unique_models += len(d.models)
        for _name, versions in d.models.items():
            model_versions += len(versions)
            for v in versions:
                k = v.model_kind.value
                kind_counts[k] = kind_counts.get(k, 0) + 1
        projections += len(d.projections)
        for _pname, pversions in d.projections.items():
            projection_versions += len(pversions)
        semantic_types += len(d.semantic_types)
        enum_projections += len(d.enum_projections)
        apis += len(d.apis)
        indexes += len(d.index_decls)
    return {
        "load_workspace_s": round(load_s, 3),
        "domains": len(mdl.domains),
        "unique_models": unique_models,
        "model_versions": model_versions,
        "model_kind_versions": kind_counts,
        "unique_projections": projections,
        "projection_versions": projection_versions,
        "semantic_types": semantic_types,
        "enum_projections": enum_projections,
        "apis": apis,
        "indexes": indexes,
        "errors": [str(e) for e in ws.errors],
        "warnings": [str(w) for w in ws.warnings],
    }


def profile_full_bottleneck() -> dict[str, object]:
    ws = load_workspace(FULL_DIR)
    t0 = time.perf_counter()
    facets = normalize_workspace_facets(ws)
    facet_once_s = time.perf_counter() - t0

    t1 = time.perf_counter()
    sample_plans: list[float] = []
    count = 0
    for d in ws.mdl.domains:
        for pname, pversions in d.projections.items():
            for pv in pversions:
                if count >= 5:
                    break
                tp0 = time.perf_counter()
                lin = build_projection_lineage(d.name, pname, pv, ws.mdl)
                build_plan(d.name, pname, pv, lin, ws.mdl, schema=PLAN_V1_SCHEMA, workspace=ws)
                sample_plans.append(round(time.perf_counter() - tp0, 3))
                count += 1
            if count >= 5:
                break
        if count >= 5:
            break
    five_plans_s = time.perf_counter() - t1

    t2 = time.perf_counter()
    lin_count = 0
    for d in ws.mdl.domains:
        for pname, pversions in d.projections.items():
            for pv in pversions:
                build_projection_lineage(d.name, pname, pv, ws.mdl)
                lin_count += 1
    all_lineage_s = time.perf_counter() - t2

    return {
        "normalize_workspace_facets_once_s": round(facet_once_s, 3),
        "normalized_facet_count": len(facets),
        "sample_5_projection_build_plan_s": sample_plans,
        "total_5_plans_s": round(five_plans_s, 3),
        "all_projections_lineage_count": lin_count,
        "all_projections_lineage_s": round(all_lineage_s, 3),
    }


def _kill_tree(pid: int) -> None:
    subprocess.run(["taskkill", "/T", "/F", "/PID", str(pid)], capture_output=True)


def compile_all(ws_dir: Path, out_base: Path, timeout_s: int) -> list[dict[str, object]]:
    if out_base.exists():
        shutil.rmtree(out_base)
    out_base.mkdir(parents=True, exist_ok=True)
    targets = [t.name for t in list_implemented_codegen_targets()]
    results: list[dict[str, object]] = []
    for target in targets:
        target_out = out_base / target
        cmd = [
            MODELABLE_EXE,
            "compile",
            str(ws_dir),
            "--target",
            target,
            "--out",
            str(target_out),
        ]
        if target in ("sql-postgres", "sql-clickhouse"):
            overlay_name = "postgres.toml" if target == "sql-postgres" else "clickhouse.toml"
            overlay_path = ws_dir / "overlays" / overlay_name
            if overlay_path.exists():
                cmd.extend(["--overlay", str(overlay_path)])
        t0 = time.perf_counter()
        timed_out = False
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        try:
            stdout, stderr = proc.communicate(timeout=timeout_s)
            rc = proc.returncode
        except subprocess.TimeoutExpired:
            timed_out = True
            _kill_tree(proc.pid)
            stdout, stderr = proc.communicate()
            rc = -9
        dt = time.perf_counter() - t0
        for lf in ws_dir.glob("*.lock.lock"):
            lf.unlink(missing_ok=True)
        emitted_files = (
            [str(p.relative_to(target_out)) for p in sorted(target_out.rglob("*")) if p.is_file()]
            if target_out.exists()
            else []
        )
        results.append(
            {
                "target": target,
                "returncode": rc,
                "timed_out": timed_out,
                "elapsed_s": round(dt, 3),
                "emitted_file_count": len(emitted_files),
                "stdout": (stdout or "")[:2000],
                "stderr": (stderr or "")[:2000],
            }
        )
        print(
            f"  [{ws_dir.name}] {target:16s} rc={rc} timeout={timed_out} files={len(emitted_files)} ({dt:.2f}s)",
            flush=True,
        )
    return results


def main() -> None:
    RESULTS_PATH.parent.mkdir(parents=True, exist_ok=True)
    full_metrics = count_workspace_metrics(FULL_DIR)
    probe_metrics = count_workspace_metrics(PROBE_DIR)
    full_profile = profile_full_bottleneck()
    print("FULL PROFILE:", json.dumps(full_profile, indent=2), flush=True)
    full_compile = compile_all(FULL_DIR, GEN_FULL, timeout_s=45)
    probe_compile = compile_all(PROBE_DIR, GEN_PROBE, timeout_s=60)
    payload = {
        "full_metrics": full_metrics,
        "probe_metrics": probe_metrics,
        "full_profile": full_profile,
        "full_compile": full_compile,
        "probe_compile": probe_compile,
    }
    RESULTS_PATH.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    print("Wrote", RESULTS_PATH)


if __name__ == "__main__":
    main()
