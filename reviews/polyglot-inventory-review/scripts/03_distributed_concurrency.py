from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
from pathlib import Path

from modelable.compiler.workspace import load_workspace
from modelable.package_artifact import pack_package_artifact, unpack_package_artifact, verify_package_artifact
from modelable.package_manifest import load_package_manifest, resolve_package_manifests
from modelable.registry.oci import OCIRegistry
from modelable.registry.snapshot import resolve_workspace_snapshot, verify_snapshot

BASE_DIR = Path(
    r"C:\Users\ktjn\.gemini\antigravity-cli\brain\9e944e3a-69a4-4d54-8dd2-a421e7290713\scratch\inventory-eval"
)
TMP_DIST = BASE_DIR / "tmp" / "dist"
RESULTS_PATH = BASE_DIR / "results" / "03_distributed_concurrency.json"
MODELABLE_EXE = r"C:\git\modelable\cli\.venv\Scripts\modelable.exe"


def _rmtree(path: Path) -> None:
    if not path.exists():
        return

    def _onexc(func, p, exc_info):
        os.chmod(p, stat.S_IWRITE)
        func(p)

    shutil.rmtree(path, onexc=_onexc)


def _run(cmd: list[str], cwd: Path | None = None) -> dict[str, object]:
    proc = subprocess.run(cmd, cwd=str(cwd) if cwd else None, capture_output=True, text=True, timeout=60)
    return {"rc": proc.returncode, "stdout": proc.stdout.strip(), "stderr": proc.stderr.strip()}


def _mdl_cmd(args: list[str], cwd: Path | None = None) -> dict[str, object]:
    return _run([MODELABLE_EXE, *args], cwd=cwd)


def test_parallel_git_lock_collisions() -> dict[str, object]:
    repo = TMP_DIST / "git_lock_collision"
    _rmtree(repo)
    repo.mkdir(parents=True)
    _run(["git", "init", "-b", "main"], cwd=repo)
    _run(["git", "config", "user.email", "eval@inventory.local"], cwd=repo)
    _run(["git", "config", "user.name", "Eval"], cwd=repo)

    base_mdl = """
domain inventory {
  owner: "inv-core"
  semantic TenantId @ 1 (additive): string { registry: true }
  semantic StockState @ 1 (additive): enum(available, reserved)
  entity Stock @ 1 (additive) {
    @key id: uuid
    tenant: TenantId
    state: StockState @ 1
  }
}
"""
    (repo / "inventory.mdl").write_text(base_mdl.strip() + "\n", encoding="utf-8")
    compile_main = _mdl_cmd(["compile", str(repo), "--target", "protobuf", "--out", str(repo / "out")], cwd=repo)
    if (repo / "out").exists():
        shutil.rmtree(repo / "out")
    _run(["git", "add", "."], cwd=repo)
    _run(["git", "commit", "-m", "base"], cwd=repo)

    # Branch A: team-a adds semantic WarehouseCode { registry: true } and enum member `quarantined`
    _run(["git", "checkout", "-b", "team-a"], cwd=repo)
    (repo / "team_a.mdl").write_text(
        'domain team_a {\n  owner: "team-a"\n  semantic WarehouseCode @ 1 (additive): string { registry: true }\n  entity A @ 1 (additive) {\n    @key id: uuid\n    wh: WarehouseCode\n  }\n}\n',
        encoding="utf-8",
    )
    (repo / "inventory.mdl").write_text(
        base_mdl.replace(
            "semantic StockState @ 1 (additive): enum(available, reserved)",
            "semantic StockState @ 1 (additive): enum(available, reserved)\n  semantic StockState @ 2 (additive): enum(available, reserved, quarantined)",
        ).strip()
        + "\n",
        encoding="utf-8",
    )
    _mdl_cmd(["compile", str(repo), "--target", "protobuf", "--out", str(repo / "out")], cwd=repo)
    shutil.rmtree(repo / "out")
    reg_a = (repo / "registry-ids.lock").read_text(encoding="utf-8")
    enum_a = (repo / "enum-numbers.lock").read_text(encoding="utf-8") if (repo / "enum-numbers.lock").exists() else ""
    _run(["git", "add", "."], cwd=repo)
    _run(["git", "commit", "-m", "team-a adds id and enum"], cwd=repo)

    # Branch B from main: team-b adds semantic LotCode { registry: true } and enum member `damaged`
    _run(["git", "checkout", "main"], cwd=repo)
    _run(["git", "checkout", "-b", "team-b"], cwd=repo)
    (repo / "team_b.mdl").write_text(
        'domain team_b {\n  owner: "team-b"\n  semantic LotCode @ 1 (additive): string { registry: true }\n  entity B @ 1 (additive) {\n    @key id: uuid\n    lot: LotCode\n  }\n}\n',
        encoding="utf-8",
    )
    (repo / "inventory.mdl").write_text(
        base_mdl.replace(
            "semantic StockState @ 1 (additive): enum(available, reserved)",
            "semantic StockState @ 1 (additive): enum(available, reserved)\n  semantic StockState @ 2 (additive): enum(available, reserved, damaged)",
        ).strip()
        + "\n",
        encoding="utf-8",
    )
    _mdl_cmd(["compile", str(repo), "--target", "protobuf", "--out", str(repo / "out")], cwd=repo)
    shutil.rmtree(repo / "out")
    reg_b = (repo / "registry-ids.lock").read_text(encoding="utf-8")
    enum_b = (repo / "enum-numbers.lock").read_text(encoding="utf-8") if (repo / "enum-numbers.lock").exists() else ""
    _run(["git", "add", "."], cwd=repo)
    _run(["git", "commit", "-m", "team-b adds id and enum"], cwd=repo)

    merge_res = _run(["git", "merge", "--no-edit", "team-a"], cwd=repo)
    return {
        "compile_main_rc": compile_main["rc"],
        "registry_ids_branch_a": reg_a,
        "registry_ids_branch_b": reg_b,
        "enum_numbers_branch_a": enum_a,
        "enum_numbers_branch_b": enum_b,
        "git_merge_result": merge_res,
    }


def test_diamond_and_semver_bugs() -> dict[str, object]:
    pkg_dir = TMP_DIST / "diamond_pkgs"
    _rmtree(pkg_dir)
    pkg_dir.mkdir(parents=True)

    manifests = {
        "app": '[package]\nname = "app"\nversion = "1.0.0"\n[exports]\ndeclarations = ["app.App@1"]\n[dependencies]\npkg-a = "^1.0.0"\npkg-b = "^1.0.0"\n',
        "pkg_a": '[package]\nname = "pkg-a"\nversion = "1.0.0"\n[exports]\ndeclarations = ["a.A@1"]\n[dependencies]\npkg-c = "^1.0.0"\n',
        "pkg_b": '[package]\nname = "pkg-b"\nversion = "1.0.0"\n[exports]\ndeclarations = ["b.B@1"]\n[dependencies]\npkg-c = ">=1.0.0,<1.4.0"\n',
        "pkg_c_130": '[package]\nname = "pkg-c"\nversion = "1.3.0"\n[exports]\ndeclarations = ["c.C@1"]\n[dependencies]\n',
        "pkg_c_150": '[package]\nname = "pkg-c"\nversion = "1.5.0"\n[exports]\ndeclarations = ["c.C@1"]\n[dependencies]\n',
        "zero_major": '[package]\nname = "zero-major"\nversion = "1.0.0"\n[exports]\ndeclarations = ["z.Z@1"]\n[dependencies]\nhelper = "^0.2.3"\n',
        "helper_090": '[package]\nname = "helper"\nversion = "0.9.0"\n[exports]\ndeclarations = ["h.H@1"]\n[dependencies]\n',
        "pre_100": '[package]\nname = "pre"\nversion = "1.0.0"\n[exports]\ndeclarations = ["p.P@1"]\n[dependencies]\n',
        "pre_alpha": '[package]\nname = "pre"\nversion = "1.0.0-alpha"\n[exports]\ndeclarations = ["p.P@1"]\n[dependencies]\n',
        "pre_consumer": '[package]\nname = "pre-consumer"\nversion = "1.0.0"\n[exports]\ndeclarations = ["pc.PC@1"]\n[dependencies]\npre = ">=1.0.0-alpha"\n',
    }
    parsed = {}
    for k, text in manifests.items():
        p = pkg_dir / f"{k}.toml"
        p.write_text(text, encoding="utf-8")
        parsed[k] = load_package_manifest(p)

    diamond_resolved = resolve_package_manifests(
        [parsed["app"], parsed["pkg_a"], parsed["pkg_b"], parsed["pkg_c_130"], parsed["pkg_c_150"]],
    )
    zero_resolved = resolve_package_manifests([parsed["zero_major"], parsed["helper_090"]])
    pre_resolved = resolve_package_manifests([parsed["pre_consumer"], parsed["pre_100"], parsed["pre_alpha"]])

    return {
        "diamond_selected": [f"{m.identity.name}@{m.identity.version}" for m in diamond_resolved.manifests],
        "diamond_dependencies": diamond_resolved.dependencies,
        "zero_major_caret_selected": [f"{m.identity.name}@{m.identity.version}" for m in zero_resolved.manifests],
        "prerelease_selected": [f"{m.identity.name}@{m.identity.version}" for m in pre_resolved.manifests],
    }


def test_version_range_breaking_and_cycles() -> dict[str, object]:
    out: dict[str, object] = {}

    # 1. Breaking barrier & @latest
    vr_dir = TMP_DIST / "version_range_barrier"
    _rmtree(vr_dir)
    vr_dir.mkdir(parents=True)
    (vr_dir / "models.mdl").write_text(
        """
domain catalog {
  owner: "cat"
  entity Product @ 1 (additive) {
    @key id: uuid
    sku: string
  }
  entity Product @ 2 (additive) evolves @ 1 {
    add name?: string
  }
  entity Product @ 3 (breaking) evolves @ 2 {
    remove sku
    add code: string
  }
}
domain orders {
  owner: "ord"
  entity OrderLine @ 1 (additive) {
    @key id: uuid
    productMin: ref<catalog.Product @ >=1>
    productLatest: ref<catalog.Product>
  }
}
""".strip()
        + "\n",
        encoding="utf-8",
    )
    ws_vr = load_workspace(vr_dir)
    out["version_range_workspace_errors"] = [str(e) for e in ws_vr.errors]
    out["version_range_workspace_warnings"] = [str(w) for w in ws_vr.warnings]

    # 2. Cyclic projection-of-projection RecursionError
    cyc_dir = TMP_DIST / "cyclic_proj"
    _rmtree(cyc_dir)
    cyc_dir.mkdir(parents=True)
    (cyc_dir / "cycle.mdl").write_text(
        """
domain d {
  owner: "t"
  projection A @ 1 from d.B @ 1 as b {
    x <- b.x
  }
  projection B @ 1 from d.A @ 1 as a {
    x <- a.x
  }
}
""".strip()
        + "\n",
        encoding="utf-8",
    )
    try:
        ws_cyc = load_workspace(cyc_dir)
        out["cyclic_projection"] = {"crashed": False, "errors": [str(e) for e in ws_cyc.errors]}
    except Exception as exc:
        out["cyclic_projection"] = {"crashed": True, "exc_type": type(exc).__name__, "exc": str(exc)}

    # 3. Snapshot path portability + package pack/verify/unpack + OCI stub
    snap_dir = TMP_DIST / "snap_portable"
    moved_dir = TMP_DIST / "snap_moved"
    for d in (snap_dir, moved_dir):
        _rmtree(d)
    snap_dir.mkdir(parents=True)
    (snap_dir / "inv.mdl").write_text(
        'domain inv {\n  owner: "inv"\n  entity Item @ 1 (additive) {\n    @key id: uuid\n    sku: string\n  }\n}\n',
        encoding="utf-8",
    )
    manifest_file = snap_dir / "modelable.package.toml"
    manifest_file.write_text(
        '[package]\nname = "inv.contracts"\nversion = "1.0.0"\n[exports]\ndeclarations = ["inv.Item@1"]\n[dependencies]\n',
        encoding="utf-8",
    )
    resolve_res = _mdl_cmd(
        ["registry", "resolve", str(snap_dir), "--out", str(snap_dir / ".modelable"), "--package-manifest", str(manifest_file)]
    )
    verify_orig = verify_snapshot(snap_dir / ".modelable")
    shutil.move(str(snap_dir), str(moved_dir))
    verify_moved = verify_snapshot(moved_dir / ".modelable")
    out["snapshot_resolve"] = resolve_res
    out["snapshot_verify_original_errors"] = verify_orig
    out["snapshot_verify_after_move_errors"] = verify_moved

    # Package pack/verify/unpack
    pkg_zip = TMP_DIST / "inv.pkg.zip"
    unpacked_dir = TMP_DIST / "inv_unpacked"
    if pkg_zip.exists():
        pkg_zip.unlink()
    _rmtree(unpacked_dir)
    try:
        packed = pack_package_artifact(moved_dir / "modelable.package.toml", moved_dir / ".modelable", pkg_zip)
        verified = verify_package_artifact(pkg_zip)
        unpacked = unpack_package_artifact(pkg_zip, unpacked_dir)
        out["package_artifact"] = {
            "packed": str(packed),
            "verified": str(verified),
            "unpacked": str(unpacked),
        }
    except Exception as exc:
        out["package_artifact"] = {"exc_type": type(exc).__name__, "exc": str(exc)}

    # OCI stub
    oci = OCIRegistry("oci://ghcr.io/acme/inv")
    try:
        oci.push(pkg_zip)
        out["oci_push"] = {"error": None}
    except Exception as exc:
        out["oci_push"] = {"exc_type": type(exc).__name__, "exc": str(exc)}

    return out


def main() -> None:
    _rmtree(TMP_DIST)
    TMP_DIST.mkdir(parents=True, exist_ok=True)
    RESULTS_PATH.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "parallel_git_lock_collisions": test_parallel_git_lock_collisions(),
        "diamond_and_semver": test_diamond_and_semver_bugs(),
        "version_range_cycles_and_snapshots": test_version_range_breaking_and_cycles(),
    }
    RESULTS_PATH.write_text(json.dumps(payload, indent=2, default=str), encoding="utf-8")
    print(json.dumps(payload, indent=2, default=str))


if __name__ == "__main__":
    main()
