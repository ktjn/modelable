"""Detect drift between a workspace's captured `modelable.migration-manifest/v1`
document (C01a's `modelable migrate --prepare`) and its current state
(Modelable 3.0 migration plan M05, D5/D6).

Rebuilds the manifest fresh from the current workspace, under the exact
same target selections and dependency-lock paths the original recorded,
and compares every field a migration conversion must leave unchanged:
resolved semantics, artifact fingerprints, registry identities and
Protobuf assignments. Comparing against the *recorded* manifest, rather
than only checking that two current code paths agree with each other,
catches drift even when a bug affects every current path identically but
diverges from what was actually verified and shipped.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any, cast

from modelable.migration_manifest import (
    MIGRATION_MANIFEST_FORMAT,
    build_migration_manifest,
    migration_manifest_path,
)

_COMPARED_FIELDS = ("resolved_semantics", "artifact_fingerprints", "registry_identities", "protobuf_assignments")


class MigrationManifestComparisonError(ValueError):
    pass


class MissingMigrationManifestError(MigrationManifestComparisonError):
    pass


class IncompleteMigrationManifestError(MigrationManifestComparisonError):
    pass


class StaleMigrationManifestError(MigrationManifestComparisonError):
    pass


@dataclass(frozen=True)
class ManifestComparisonResult:
    drifted_fields: tuple[str, ...]
    recorded_manifest: dict[str, Any]
    candidate_manifest: dict[str, Any]

    @property
    def clean(self) -> bool:
        return not self.drifted_fields


def _sha256_file(path: Path) -> str:
    import hashlib

    return hashlib.sha256(path.read_bytes()).hexdigest()


def _load_recorded_manifest(workspace_root: Path) -> dict[str, Any]:
    manifest_path = migration_manifest_path(workspace_root)
    if not manifest_path.is_file():
        raise MissingMigrationManifestError(
            f"no migration manifest found at {manifest_path}; run `modelable migrate --prepare` first"
        )
    recorded = cast("dict[str, Any]", json.loads(manifest_path.read_text(encoding="utf-8")))
    if recorded.get("format") != MIGRATION_MANIFEST_FORMAT:
        raise IncompleteMigrationManifestError(
            f"manifest at {manifest_path} has unexpected format {recorded.get('format')!r}, expected "
            f"{MIGRATION_MANIFEST_FORMAT!r}"
        )
    required = {*_COMPARED_FIELDS, "target_selections", "dependency_locks"}
    missing = required - recorded.keys()
    if missing:
        raise IncompleteMigrationManifestError(
            f"manifest at {manifest_path} is missing required field(s): {sorted(missing)}"
        )
    return recorded


def _check_not_stale(workspace_root: Path, recorded: dict[str, Any]) -> None:
    for name, entry in recorded["dependency_locks"].items():
        if entry is None:
            continue
        lock_path = workspace_root / entry["path"]
        if not lock_path.is_file():
            raise StaleMigrationManifestError(
                f"the manifest's {name} lock file no longer exists at {lock_path}; re-run `modelable migrate --prepare`"
            )
        if _sha256_file(lock_path) != entry["sha256"]:
            raise StaleMigrationManifestError(
                f"the manifest's {name} lock file has changed since it was captured; re-run "
                "`modelable migrate --prepare` on the current workspace before comparing"
            )


def compare_against_manifest(workspace_root: Path) -> ManifestComparisonResult:
    """Compare the current workspace at `workspace_root` against its captured
    migration manifest. Raises if the manifest is missing, incomplete, or
    stale (a referenced dependency lock file has since changed). Otherwise
    rebuilds the manifest fresh and reports which of the compared fields
    (resolved_semantics, artifact_fingerprints, registry_identities,
    protobuf_assignments) differ from what was recorded -- empty when none
    do."""
    recorded = _load_recorded_manifest(workspace_root)
    _check_not_stale(workspace_root, recorded)

    locks = recorded["dependency_locks"]

    def _lock_path(name: str) -> Path | None:
        entry = locks.get(name)
        return workspace_root / entry["path"] if entry is not None else None

    candidate = build_migration_manifest(
        workspace_root,
        targets=tuple(recorded["target_selections"]),
        registry_ids_path=_lock_path("registry_ids"),
        enum_numbers_path=_lock_path("enum_numbers"),
        protobuf_numbers_path=_lock_path("protobuf_numbers"),
    )

    drifted = tuple(field for field in _COMPARED_FIELDS if candidate[field] != recorded[field])
    return ManifestComparisonResult(drifted_fields=drifted, recorded_manifest=recorded, candidate_manifest=candidate)
