from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest
from click.testing import CliRunner

from modelable.cli import cli
from modelable.compiler.workspace import load_workspace
from modelable.extensions import PROTOCOL, ExtensionDescriptor, pin_extension_descriptor
from modelable.migration_manifest import build_migration_manifest, migration_manifest_path, write_migration_manifest
from modelable.operations.compilation import CompilationRequest, CompilationService
from modelable.registry.snapshot import resolve_workspace_snapshot


@pytest.fixture(autouse=True)
def _isolate_cwd(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.chdir(tmp_path)


def test_compile_writes_deterministic_artifact_manifest(tmp_path: Path) -> None:
    source = tmp_path / "customer.mdl"
    source.write_text(
        """
domain customer {
  owner: "customer-team"
  entity Customer @ 1 (additive) {
    @key
    customerId: uuid
    name: string
  }
}
""".strip(),
        encoding="utf-8",
    )
    output = tmp_path / "dist"
    runner = CliRunner()
    with runner.isolated_filesystem(temp_dir=tmp_path):
        result = runner.invoke(cli, ["compile", str(source), "--target", "typescript", "--out", str(output)])

    assert result.exit_code == 0, result.output
    manifest_path = output / "modelable-artifact-manifest.json"
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert manifest["format"] == "modelable.artifact-manifest.v1"
    assert manifest["target"] == {"kind": "language", "name": "typescript", "status": "implemented"}
    assert manifest["extensions"] == [
        {
            "accepted_plan_versions": ["modelable.plan/v0", "modelable.plan/v1"],
            "capabilities": ["enum-projections", "enums", "maps", "records", "semantic-types"],
            "compatibility_support": False,
            "configuration_schema": None,
            "id": "modelable.target.typescript",
            "output_kinds": ["language"],
            "protocol": "modelable.extension/v1",
            "version": manifest["compiler"]["version"],
        }
    ]
    assert manifest["inputs"][0]["path"] == "customer.mdl"
    assert manifest["inputs"][0]["signature"]
    assert manifest["snapshot"]["sha256"] is None
    assert "overlay" not in manifest
    assert manifest["plugins"] == []
    assert manifest["extension_pins"] == []
    assert {entry["path"] for entry in manifest["artifacts"]} == {"customer.Customer.v1.ts"}
    assert all(entry["sha256"] for entry in manifest["artifacts"])
    assert all("content" in entry for entry in manifest["artifacts"])

    # The manifest's claimed identity must match the bytes actually written
    # to disk -- not just be present (T27, D8).
    for entry in manifest["artifacts"]:
        written = (output / entry["path"]).read_bytes()
        assert hashlib.sha256(written).hexdigest() == entry["sha256"], entry["path"]


def test_compile_carries_verified_extension_pins_into_manifest(tmp_path: Path) -> None:
    source = tmp_path / "customer.mdl"
    source.write_text(
        """
domain customer {
  owner: "customer-team"
  entity Customer @ 1 (additive) {
    @key customerId: uuid
  }
}
""".strip(),
        encoding="utf-8",
    )
    descriptor = ExtensionDescriptor(
        protocol=PROTOCOL,
        id="example.target",
        version="1.2.3",
        accepted_plan_versions=("modelable.plan/v0",),
        capabilities=("records",),
        configuration_schema=None,
        output_kinds=("artifact",),
        compatibility_support=False,
    )
    pin = pin_extension_descriptor(descriptor, "a" * 64, source="oci://example/target")
    resolve_workspace_snapshot(load_workspace(tmp_path), tmp_path / ".modelable", extension_pins=(pin,))

    result = CliRunner().invoke(
        cli, ["compile", str(source), "--target", "typescript", "--out", str(tmp_path / "dist")]
    )

    assert result.exit_code == 0, result.output
    manifest = json.loads((tmp_path / "dist" / "modelable-artifact-manifest.json").read_text(encoding="utf-8"))
    assert manifest["extension_pins"] == [pin.as_dict()]


def test_compile_records_overlay_provenance_in_manifest(tmp_path: Path) -> None:
    source = tmp_path / "customer.mdl"
    source.write_text(
        """
domain customer {
  owner: "customer-team"
  entity Customer @ 1 (additive) {
    @key
    customerId: uuid
  }
}
""".strip(),
        encoding="utf-8",
    )
    overlay = tmp_path / "postgres.toml"
    overlay.write_text(
        """
target = "sql-postgres"
version = 1

[models."customer.Customer@1"]
table = "customers"
""".strip(),
        encoding="utf-8",
    )

    # Driven through the request directly: `modelable compile` no longer exposes
    # an --overlay flag (M07, D2), and `modelable migrate --prepare` is the one
    # caller that still supplies one, to fingerprint a 2.x workspace before its
    # conversion.
    CompilationService().execute_direct(
        CompilationRequest(
            source=source,
            target="sql-postgres",
            out_dir=tmp_path / "dist",
            registry_path=str(tmp_path / ".modelable" / "registry.db"),
            overlay_path=overlay,
        )
    )

    manifest = json.loads((tmp_path / "dist" / "modelable-artifact-manifest.json").read_text(encoding="utf-8"))
    assert manifest["overlay"] == {
        "path": "postgres.toml",
        "sha256": hashlib.sha256(overlay.read_bytes()).hexdigest(),
    }


def _write_order_workspace(tmp_path: Path) -> Path:
    source = tmp_path / "orders.mdl"
    source.write_text(
        """
domain orders {
  owner: "orders-team"
  entity Order @ 1 (additive) {
    @key
    orderId: uuid
    total: int
  }
}
""".strip(),
        encoding="utf-8",
    )
    return source


def test_build_migration_manifest_captures_required_fields(tmp_path: Path) -> None:
    source = _write_order_workspace(tmp_path)

    manifest = build_migration_manifest(source, targets=("typescript",))

    assert manifest["format"] == "modelable.migration-manifest/v1"
    assert manifest["compiler_revision"]
    assert manifest["sources"] == [{"path": "orders.mdl", "sha256": hashlib.sha256(source.read_bytes()).hexdigest()}]
    assert manifest["source_fingerprint"]
    assert manifest["config_fingerprint"] is None
    assert manifest["overlay_fingerprint"] is None
    assert manifest["target_selections"] == ["typescript"]
    assert manifest["registry_identities"] == {}
    assert manifest["protobuf_assignments"] == {}
    assert manifest["resolved_semantics"] == {
        "orders.Order@1": manifest["resolved_semantics"]["orders.Order@1"],
    }
    assert manifest["representation_names"]["typescript"][0].endswith("orders.Order.v1.ts")
    assert manifest["artifact_fingerprints"]["typescript"][0]["path"].endswith("orders.Order.v1.ts")
    assert manifest["artifact_fingerprints"]["typescript"][0]["sha256"]
    assert manifest["receipt_id"]
    # Preview-only capture: no destination output or registry state was written.
    assert not (tmp_path / "generated").exists()
    assert not (tmp_path / ".modelable").exists()


def test_build_migration_manifest_is_repeatable_on_unchanged_workspace(tmp_path: Path) -> None:
    source = _write_order_workspace(tmp_path)

    first = build_migration_manifest(source, targets=("typescript",))
    second = build_migration_manifest(source, targets=("typescript",))

    first.pop("created_at")
    second.pop("created_at")
    assert first == second
    assert first["receipt_id"] == second["receipt_id"]


def test_build_migration_manifest_rejects_no_targets(tmp_path: Path) -> None:
    source = _write_order_workspace(tmp_path)

    with pytest.raises(Exception, match="--target"):
        build_migration_manifest(source, targets=())


def test_write_migration_manifest_is_atomic_and_under_migration_dir(tmp_path: Path) -> None:
    source = _write_order_workspace(tmp_path)
    manifest = build_migration_manifest(source, targets=("typescript",))

    destination = write_migration_manifest(tmp_path, manifest)

    assert destination == migration_manifest_path(tmp_path)
    assert destination == tmp_path / ".modelable" / "migration" / "manifest.json"
    assert not any(tmp_path.joinpath(".modelable", "migration").glob(".manifest.json.tmp-*"))
    on_disk = json.loads(destination.read_text(encoding="utf-8"))
    assert on_disk["receipt_id"] == manifest["receipt_id"]


def test_cli_migrate_prepare_writes_manifest(tmp_path: Path) -> None:
    source = _write_order_workspace(tmp_path)

    result = CliRunner().invoke(cli, ["migrate", str(source), "--prepare", "--target", "typescript"])

    assert result.exit_code == 0, result.output
    manifest_path = tmp_path / ".modelable" / "migration" / "manifest.json"
    assert manifest_path.is_file()
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert manifest["format"] == "modelable.migration-manifest/v1"


def test_cli_migrate_without_prepare_is_rejected(tmp_path: Path) -> None:
    source = _write_order_workspace(tmp_path)

    result = CliRunner().invoke(cli, ["migrate", str(source), "--target", "typescript"])

    assert result.exit_code != 0
    assert "--prepare" in result.output


def test_cli_migrate_preview_reports_a_ready_block_source_conversion_without_writing(tmp_path: Path) -> None:
    source = tmp_path / "orders.mdl"
    source.write_text(
        """
domain orders {
  owner: "orders-team"
  entity Order @ 1 (additive) {
    @key orderId: uuid
  }
  projection OrderWithBlock @ 1
  {
    from orders.Order @ 1 as o
  }
  {
    orderId <- o.orderId
  }
}
""".strip(),
        encoding="utf-8",
    )
    original_bytes = source.read_bytes()

    result = CliRunner().invoke(cli, ["migrate", str(source), "--preview"])

    assert result.exit_code == 0, result.output
    assert "READY" in result.output
    assert "orders.OrderWithBlock@1" in result.output
    assert "1 ready, 0 blocked" in result.output
    assert source.read_bytes() == original_bytes


def test_cli_migrate_preview_does_not_require_a_target(tmp_path: Path) -> None:
    source = _write_order_workspace(tmp_path)

    result = CliRunner().invoke(cli, ["migrate", str(source), "--preview"])

    assert result.exit_code == 0, result.output
    assert "0 ready, 0 blocked" in result.output


def test_cli_migrate_preview_defaults_source_to_the_current_workspace(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "orders.mdl").write_text(
        """
domain orders {
  owner: "orders-team"
  entity Order @ 1 (additive) {
    @key orderId: uuid
  }
  projection OrderWithBlock @ 1
  {
    from orders.Order @ 1 as o
  }
  {
    orderId <- o.orderId
  }
}
""".strip(),
        encoding="utf-8",
    )
    monkeypatch.chdir(tmp_path)

    result = CliRunner().invoke(cli, ["migrate", "--preview"])

    assert result.exit_code == 0, result.output
    assert "1 ready, 0 blocked" in result.output
