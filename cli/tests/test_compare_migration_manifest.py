"""Detect drift between a captured migration manifest (C01a) and a
workspace's current state (Modelable 3.0 migration plan M05, D5/D6):
compares against the recorded manifest directly rather than only
checking that two current code paths agree with each other, so a bug
affecting every current path identically is still caught."""

from __future__ import annotations

from pathlib import Path

import pytest

from modelable.migration_manifest import build_migration_manifest, write_migration_manifest
from modelable.refactor.compare_migration_manifest import (
    IncompleteMigrationManifestError,
    MissingMigrationManifestError,
    StaleMigrationManifestError,
    compare_against_manifest,
)

_MDL = """
domain orders {
  owner: "orders-team"

  entity Order @ 1 (additive) {
    @key orderId: uuid
    customerId: uuid
    status: string
  }

  projection OrderView @ 1 from orders.Order @ 1 as o {
    orderId <- o.orderId
    customerId <- o.customerId
  }
}
"""

_REORDERED_MDL = """
domain orders {
  owner: "orders-team"

  entity Order @ 1 (additive) {
    @key orderId: uuid
    status: string
    customerId: uuid
  }

  projection OrderView @ 1 from orders.Order @ 1 as o {
    customerId <- o.customerId
    orderId <- o.orderId
  }
}
"""


def _prepare(tmp_path: Path, mdl_text: str = _MDL) -> Path:
    (tmp_path / "orders.mdl").write_text(mdl_text, encoding="utf-8")
    manifest = build_migration_manifest(tmp_path, targets=("json-schema",))
    write_migration_manifest(tmp_path, manifest)
    return tmp_path


def test_clean_workspace_matches_its_own_recorded_manifest(tmp_path: Path) -> None:
    root = _prepare(tmp_path)
    result = compare_against_manifest(root)
    assert result.clean
    assert result.drifted_fields == ()


def test_reordering_fields_is_detected_as_byte_drift_but_leaves_semantics_unchanged(tmp_path: Path) -> None:
    """Reordering a model's fields changes json-schema's serialized property
    order -- real byte drift the comparison must still catch -- but the
    declaration's resolved semantics and registry identities, which do not
    depend on source order, must stay reported as unchanged."""
    root = _prepare(tmp_path)
    (tmp_path / "orders.mdl").write_text(_REORDERED_MDL, encoding="utf-8")
    result = compare_against_manifest(root)
    assert result.drifted_fields == ("artifact_fingerprints",)
    assert result.candidate_manifest["resolved_semantics"] == result.recorded_manifest["resolved_semantics"]
    assert result.candidate_manifest["registry_identities"] == result.recorded_manifest["registry_identities"]


def test_a_renamed_projection_field_that_differs_from_the_recorded_manifest_is_detected_as_drift(
    tmp_path: Path,
) -> None:
    root = _prepare(tmp_path)
    renamed_mdl = _MDL.replace("customerId <- o.customerId", "custId <- o.customerId")
    (tmp_path / "orders.mdl").write_text(renamed_mdl, encoding="utf-8")
    result = compare_against_manifest(root)
    assert "artifact_fingerprints" in result.drifted_fields


def test_missing_manifest_is_rejected(tmp_path: Path) -> None:
    (tmp_path / "orders.mdl").write_text(_MDL, encoding="utf-8")
    with pytest.raises(MissingMigrationManifestError):
        compare_against_manifest(tmp_path)


def test_stale_dependency_lock_is_rejected(tmp_path: Path) -> None:
    root = _prepare(tmp_path)
    registry_ids_path = tmp_path / "registry-ids.lock"
    registry_ids_path.write_text("{}", encoding="utf-8")
    manifest = build_migration_manifest(tmp_path, targets=("json-schema",), registry_ids_path=registry_ids_path)
    write_migration_manifest(tmp_path, manifest)

    registry_ids_path.write_text('{"changed": true}', encoding="utf-8")
    with pytest.raises(StaleMigrationManifestError):
        compare_against_manifest(root)


def test_incomplete_manifest_missing_a_required_field_is_rejected(tmp_path: Path) -> None:
    root = _prepare(tmp_path)
    manifest_path = root / ".modelable" / "migration" / "manifest.json"
    import json

    payload = json.loads(manifest_path.read_text(encoding="utf-8"))
    del payload["protobuf_assignments"]
    manifest_path.write_text(json.dumps(payload), encoding="utf-8")

    with pytest.raises(IncompleteMigrationManifestError):
        compare_against_manifest(root)
