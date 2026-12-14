from __future__ import annotations

from pathlib import Path

import pytest
from click.testing import CliRunner

from modelable.cli import cli
from modelable.compiler.workspace import load_workspace
from modelable.operations.compilation import CompilationError, CompilationRequest, CompilationService
from modelable.package_manifest import (
    PackageDependency,
    PackageIdentity,
    PackageManifest,
    PackageManifestError,
    package_version_satisfies,
    resolve_package_manifests,
)
from modelable.registry.enum_numbers import allocate_enum_numbers
from modelable.registry.factory import get_registry
from modelable.registry.ids import allocate_registry_ids


def _manifest(
    name: str,
    version: str,
    deps: dict[str, str] | None = None,
) -> PackageManifest:
    return PackageManifest(
        identity=PackageIdentity(name=name, version=version),
        description=None,
        exports=(f"{name}.*",),
        dependencies=tuple(PackageDependency(k, v) for k, v in (deps or {}).items()),
    )


def test_decentralized_hash_ids_and_enum_numbers_do_not_collide_across_parallel_branches(
    tmp_path: Path,
) -> None:
    branch_a = tmp_path / "branch_a"
    branch_b = tmp_path / "branch_b"
    branch_a.mkdir()
    branch_b.mkdir()

    (branch_a / "a.mdl").write_text(
        """
domain inventory {
  owner: "inv-team"
  semantic StockState @ 1 (additive): enum(available, reserved)
  semantic StockState @ 2 (additive): enum(available, reserved, quarantined)
}
domain team_a {
  owner: "team-a"
  semantic WarehouseCode : u32 { registry: true }
}
""",
        encoding="utf-8",
    )
    (branch_b / "b.mdl").write_text(
        """
domain inventory {
  owner: "inv-team"
  semantic StockState @ 1 (additive): enum(available, reserved)
  semantic StockState @ 2 (additive): enum(available, reserved, damaged)
}
domain team_b {
  owner: "team-b"
  semantic LotCode : u32 { registry: true }
}
""",
        encoding="utf-8",
    )

    ws_a = load_workspace(branch_a / "a.mdl")
    ws_b = load_workspace(branch_b / "b.mdl")

    ids_a = allocate_registry_ids(ws_a.mdl, {})
    ids_b = allocate_registry_ids(ws_b.mdl, {})
    assert ids_a["team_a.WarehouseCode"] != ids_b["team_b.LotCode"]
    # Calling again is deterministic.
    assert allocate_registry_ids(ws_a.mdl, {})["team_a.WarehouseCode"] == ids_a["team_a.WarehouseCode"]

    enums_a = allocate_enum_numbers(ws_a.mdl, {})["inventory.StockState"].member_numbers
    enums_b = allocate_enum_numbers(ws_b.mdl, {})["inventory.StockState"].member_numbers
    assert enums_a["quarantined"] != enums_b["damaged"]
    assert enums_a["available"] == enums_b["available"]
    assert enums_a["reserved"] == enums_b["reserved"]


def test_compile_does_not_write_shared_root_lockfiles_and_gitignores_modelable_cache(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    src = tmp_path / "workspace.mdl"
    src.write_text(
        """
domain inventory {
  owner: "inv-team"
  semantic ItemCode : u32 { registry: true }
  semantic State @ 1 (additive): enum(open, closed)
  entity Item @ 1 (additive) {
    @key id: uuid
    code: ItemCode
    state: State @ 1
  }
}
""",
        encoding="utf-8",
    )
    monkeypatch.chdir(tmp_path)
    runner = CliRunner()
    result = runner.invoke(
        cli,
        ["compile", str(src), "--target", "protobuf", "--out", str(tmp_path / "out")],
    )
    assert result.exit_code == 0, result.output
    assert not (tmp_path / "registry-ids.lock").exists()
    assert not (tmp_path / "enum-numbers.lock").exists()
    gitignore = tmp_path / ".modelable" / ".gitignore"
    assert gitignore.exists()
    assert "*" in gitignore.read_text(encoding="utf-8")


def test_semver_zero_major_prerelease_whitespace_and_diamond_solver() -> None:
    # Caret 0.y.z rules
    assert package_version_satisfies("0.2.9", "^0.2.3") is True
    assert package_version_satisfies("0.3.0", "^0.2.3") is False
    assert package_version_satisfies("0.9.0", "^0.2.3") is False
    assert package_version_satisfies("0.0.3", "^0.0.3") is True
    assert package_version_satisfies("0.0.4", "^0.0.3") is False

    # Prerelease precedence + whitespace in comma ranges
    assert package_version_satisfies("1.2.0", ">=1.0.0, <1.4.0") is True
    assert package_version_satisfies("1.4.0", ">=1.0.0, <1.4.0") is False

    pre_resolution = resolve_package_manifests(
        [
            _manifest("consumer", "1.0.0", {"pre": ">=1.0.0-alpha"}),
            _manifest("pre", "1.0.0-alpha"),
            _manifest("pre", "1.0.0"),
        ]
    )
    selected_pre = {f"{m.identity.name}@{m.identity.version}" for m in pre_resolution.manifests}
    assert selected_pre == {"consumer@1.0.0", "pre@1.0.0"}

    # Conflicting diamond fails instead of emitting dual versions and explains the conflict
    with pytest.raises(PackageManifestError, match="pkg-c") as exc_info:
        resolve_package_manifests(
            [
                _manifest("app", "1.0.0", {"pkg-a": "^1.0.0", "pkg-b": "^1.0.0"}),
                _manifest("pkg-a", "1.0.0", {"pkg-c": "^1.5.0"}),
                _manifest("pkg-b", "1.0.0", {"pkg-c": "~1.3.0"}),
                _manifest("pkg-c", "1.3.0"),
                _manifest("pkg-c", "1.5.0"),
            ]
        )
    assert "pkg-a@1.0.0" in str(exc_info.value) or "pkg-b@1.0.0" in str(exc_info.value)

    # Deep unsatisfiable diamond terminates quickly due to no-good memoization
    deep_manifests = [
        _manifest("root", "1.0.0", {"left0": ">=1.0.0", "right": "=1.0.0"}),
        _manifest("right", "1.0.0", {"leaf": "=1.0.0"}),
        _manifest("leaf", "1.0.0"),
        _manifest("leaf", "2.0.0"),
    ]
    for i in range(12):
        dep_name = f"left{i + 1}" if i < 11 else "leaf"
        dep_expr = ">=1.0.0" if i < 11 else "=2.0.0"
        deep_manifests.extend([_manifest(f"left{i}", v, {dep_name: dep_expr}) for v in ("1.0.0", "1.1.0", "1.2.0")])
    with pytest.raises(PackageManifestError, match="conflicting dependency constraints"):
        resolve_package_manifests(deep_manifests)

    # Compatible diamond unifies on single mutually satisfying version
    ok_resolution = resolve_package_manifests(
        [
            _manifest("app", "1.0.0", {"pkg-a": "^1.0.0", "pkg-b": "^1.0.0"}),
            _manifest("pkg-a", "1.0.0", {"pkg-c": "^1.2.0"}),
            _manifest("pkg-b", "1.0.0", {"pkg-c": ">=1.3.0, <1.5.0"}),
            _manifest("pkg-c", "1.2.0"),
            _manifest("pkg-c", "1.4.0"),
            _manifest("pkg-c", "1.6.0"),
        ]
    )
    selected_ok = [f"{m.identity.name}@{m.identity.version}" for m in ok_resolution.manifests]
    assert selected_ok == ["app@1.0.0", "pkg-a@1.0.0", "pkg-b@1.0.0", "pkg-c@1.4.0"]


def test_open_range_clamps_before_breaking_and_cyclic_projections_diagnose_cleanly(
    tmp_path: Path,
) -> None:
    (tmp_path / "open_range.mdl").write_text(
        """
domain catalog {
  owner: "catalog-team"
  entity Product @ 1 (additive) {
    @key productId: uuid
    sku: string
  }
  entity Product @ 2 (additive) {
    @key productId: uuid
    sku: string
    name?: string
  }
  entity Product @ 3 (breaking) {
    @key productId: uuid
    title: string
  }
  auto projections Product @ 1 {
    reply
  }
  auto projections Product @ 2 {
    reply
  }
  auto projections Product @ 3 {
    reply
  }
}

domain orders {
  owner: "orders-team"
  entity Line @ 1 (additive) {
    @key lineId: uuid
    product: ref<catalog.ProductReply @ >=1>
    latestProduct: ref<catalog.ProductReply>
  }
  projection LineView @ 1 from catalog.Product @ >=1 as p {
    productId <- p.productId
    sku <- p.sku
  }
}
""",
        encoding="utf-8",
    )
    ws = load_workspace(tmp_path / "open_range.mdl")
    assert not ws.errors, ws.errors

    line_view = next(v for d in ws.mdl.domains if d.name == "orders" for v in d.projections["LineView"])
    # Field 'sku' only exists up to Product@2 (removed in @3), proving @>=1 resolved to @2.
    assert any(f.name == "sku" for f in line_view.fields)

    cycle_dir = tmp_path / "cycles"
    cycle_dir.mkdir()
    (cycle_dir / "cycles.mdl").write_text(
        """
domain d {
  owner: "team"
  projection A @ 1 from d.B @ 1 as b {
    x <- b.x
  }
  projection B @ 1 from d.C @ 1 as c {
    x <- c.x
  }
  projection C @ 1 from d.A @ 1 as a {
    x <- a.x
  }
}
""",
        encoding="utf-8",
    )
    cycle_ws = load_workspace(cycle_dir / "cycles.mdl")
    assert cycle_ws.errors
    assert any("cycl" in diag.message.lower() for diag in cycle_ws.errors)


def test_oci_stub_removed_and_rejected_cleanly(tmp_path: Path) -> None:
    import importlib.util

    assert importlib.util.find_spec("modelable.registry.oci") is None
    with pytest.raises(ValueError, match="oci://"):
        get_registry("oci://ghcr.io/acme/inv")

    src = tmp_path / "w.mdl"
    src.write_text('domain d { owner: "t" entity E @ 1 (additive) { @key id: uuid } }', encoding="utf-8")
    with pytest.raises(CompilationError, match="oci://"):
        CompilationService().execute_direct(
            CompilationRequest(
                source=src,
                target="json-schema",
                out_dir=tmp_path / "out",
                registry_path="oci://ghcr.io/acme/inv",
            )
        )
