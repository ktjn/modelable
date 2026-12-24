"""Modelable 3.0 migration preparation manifest (C01a, design D6).

Captures a point-in-time ``modelable.migration-manifest/v1`` document ahead of
a 2.3.0 -> 3.0 upgrade: compiler revision, source/config/overlay fingerprints,
target selections, dependency locks, resolved semantic identities,
representation names, artifact fingerprints, Protobuf assignments and
registry identities. Capture is read-only: it reuses
:meth:`CompilationService.preview`, which writes only to staging outside the
workspace, then discards the staging. The manifest itself is written
atomically and only after every input has been gathered, so a failed capture
never publishes a partial manifest.
"""

from __future__ import annotations

import json
import os
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from modelable.extensions import modelable_version
from modelable.operations.compilation import (
    CompilationError,
    CompilationPolicy,
    CompilationRequest,
    CompilationService,
)
from modelable.registry.signature import (
    compute_enum_projection_signature,
    compute_semantic_signature,
    compute_version_signature,
)

MIGRATION_MANIFEST_FORMAT = "modelable.migration-manifest/v1"
MIGRATION_MANIFEST_DIR = ".modelable/migration"
MIGRATION_MANIFEST_NAME = "manifest.json"


def default_registry_ids_path(workspace_root: Path) -> Path:
    """Default path, relative to ``workspace_root``, as required by the preview policy."""
    return (
        Path("registry-ids.lock")
        if (workspace_root / "registry-ids.lock").exists()
        else Path(".modelable/registry-ids.lock")
    )


def default_enum_numbers_path(workspace_root: Path) -> Path:
    """Default path, relative to ``workspace_root``, as required by the preview policy."""
    return (
        Path("enum-numbers.lock")
        if (workspace_root / "enum-numbers.lock").exists()
        else Path(".modelable/enum-numbers.lock")
    )


def default_protobuf_numbers_path(workspace_root: Path) -> Path:
    """Default path, relative to ``workspace_root``, as required by the preview policy."""
    return (
        Path("protobuf-numbers.lock")
        if (workspace_root / "protobuf-numbers.lock").exists()
        else Path(".modelable/protobuf-numbers.lock")
    )


def _as_workspace_relative(path: Path, workspace_root: Path) -> Path:
    if not path.is_absolute():
        return path
    try:
        return path.resolve().relative_to(workspace_root)
    except ValueError as error:
        raise CompilationError(f"path resolves outside the workspace: {path}") from error


def _source_root(source: Path) -> Path:
    return (source if source.is_dir() else source.parent).resolve()


def _relative(path: Path, root: Path) -> str:
    try:
        return path.resolve().relative_to(root).as_posix()
    except ValueError:
        return path.as_posix()


def _canonical_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"))


def _sha256_of(value: Any) -> str:
    import hashlib

    return hashlib.sha256(_canonical_json(value).encode("utf-8")).hexdigest()


def _sha256_file(path: Path) -> str:
    import hashlib

    return hashlib.sha256(path.read_bytes()).hexdigest()


def build_migration_manifest(
    source: Path,
    *,
    targets: tuple[str, ...],
    registry_ids_path: Path | None = None,
    enum_numbers_path: Path | None = None,
    protobuf_numbers_path: Path | None = None,
    overlay_path: Path | None = None,
    domains: tuple[str, ...] = (),
) -> dict[str, Any]:
    if not targets:
        raise CompilationError("migrate --prepare requires at least one --target.")

    workspace_root = _source_root(source)
    registry_ids_relative = (
        default_registry_ids_path(workspace_root)
        if registry_ids_path is None
        else _as_workspace_relative(registry_ids_path, workspace_root)
    )
    enum_numbers_relative = (
        default_enum_numbers_path(workspace_root)
        if enum_numbers_path is None
        else _as_workspace_relative(enum_numbers_path, workspace_root)
    )
    protobuf_numbers_relative = (
        default_protobuf_numbers_path(workspace_root)
        if protobuf_numbers_path is None
        else _as_workspace_relative(protobuf_numbers_path, workspace_root)
    )
    registry_ids_absolute = workspace_root / registry_ids_relative
    enum_numbers_absolute = workspace_root / enum_numbers_relative
    protobuf_numbers_absolute = workspace_root / protobuf_numbers_relative
    overlay_relative = _as_workspace_relative(overlay_path, workspace_root) if overlay_path is not None else None

    service = CompilationService()
    policy = CompilationPolicy(restrict_to_workspace=True, write_audit=False)

    sources_entry: list[dict[str, Any]] = []
    registry_identities: dict[str, int] = {}
    target_artifacts: dict[str, list[dict[str, Any]]] = {}
    for target in sorted(set(targets)):
        pending = service.preview(
            CompilationRequest(
                source=source,
                target=target,
                registry_ids_path=registry_ids_relative,
                enum_numbers_path=enum_numbers_relative,
                protobuf_numbers_path=protobuf_numbers_relative,
                domains=domains,
                overlay_path=overlay_relative,
            ),
            policy=policy,
        )
        try:
            sources_entry = [
                {"path": _relative(fingerprint.path, workspace_root), "sha256": fingerprint.content_hash}
                for fingerprint in sorted(pending.source_fingerprints, key=lambda item: item.path.as_posix())
            ]
            registry_identities = dict(sorted(pending.registry_ids_before.items()))
            target_artifacts[target] = [
                {
                    "path": _relative(file_preview.destination, workspace_root),
                    "ref": file_preview.ref,
                    "sha256": file_preview.after_hash,
                }
                for file_preview in sorted(pending.files, key=lambda item: item.destination.as_posix())
                if file_preview.category == "artifact"
            ]
        finally:
            service.discard(pending)

    config_path = workspace_root / "modelable.toml"
    config_fingerprint = _sha256_file(config_path) if config_path.is_file() else None
    overlay_fingerprint = (
        _sha256_file(workspace_root / overlay_relative)
        if overlay_relative is not None and (workspace_root / overlay_relative).is_file()
        else None
    )

    protobuf_assignments: dict[str, Any] = {}
    if protobuf_numbers_absolute.is_file():
        protobuf_assignments = json.loads(protobuf_numbers_absolute.read_text(encoding="utf-8"))

    resolved_semantics = _resolve_semantic_signatures(source)

    dependency_locks: dict[str, Any] = {}
    for name, path in (
        ("registry_ids", registry_ids_absolute),
        ("enum_numbers", enum_numbers_absolute),
        ("protobuf_numbers", protobuf_numbers_absolute),
    ):
        dependency_locks[name] = (
            {"path": _relative(path, workspace_root), "sha256": _sha256_file(path)} if path.is_file() else None
        )

    manifest: dict[str, Any] = {
        "format": MIGRATION_MANIFEST_FORMAT,
        "compiler_revision": modelable_version(),
        "created_at": datetime.now(UTC).isoformat(),
        "workspace_root": workspace_root.as_posix(),
        "sources": sources_entry,
        "source_fingerprint": _sha256_of(sources_entry),
        "config_fingerprint": config_fingerprint,
        "overlay_fingerprint": overlay_fingerprint,
        "target_selections": sorted(set(targets)),
        "dependency_locks": dependency_locks,
        "registry_identities": registry_identities,
        "protobuf_assignments": protobuf_assignments,
        "resolved_semantics": resolved_semantics,
        "representation_names": {
            target: sorted(entry["path"] for entry in entries) for target, entries in target_artifacts.items()
        },
        "artifact_fingerprints": target_artifacts,
    }
    manifest["receipt_id"] = _sha256_of({key: value for key, value in manifest.items() if key != "created_at"})
    return manifest


def _resolve_semantic_signatures(source: Path) -> dict[str, str]:
    from modelable.compiler.workspace import load_workspace

    workspace = load_workspace(source)
    signatures: dict[str, str] = {}
    for domain in workspace.mdl.domains:
        for model_name, model_versions in domain.models.items():
            for model_version in model_versions:
                signatures[f"{domain.name}.{model_name}@{model_version.version}"] = compute_version_signature(
                    domain.name, model_name, model_version
                )
        for projection_name, projection_versions in domain.projections.items():
            for projection_version in projection_versions:
                signatures[f"{domain.name}.{projection_name}@{projection_version.version}"] = compute_version_signature(
                    domain.name, projection_name, projection_version
                )
        for declaration in domain.semantic_types:
            signatures[f"{domain.name}.{declaration.name}@{declaration.version}"] = compute_semantic_signature(
                domain.name, declaration
            )
        for projection in domain.enum_projections:
            signatures[f"{domain.name}.{projection.name}@{projection.version}"] = compute_enum_projection_signature(
                domain.name, projection
            )
    return dict(sorted(signatures.items()))


def migration_manifest_path(workspace_root: Path) -> Path:
    return workspace_root / MIGRATION_MANIFEST_DIR / MIGRATION_MANIFEST_NAME


def write_migration_manifest(workspace_root: Path, manifest: dict[str, Any]) -> Path:
    """Write the manifest atomically; a crash mid-write leaves no partial file."""
    destination = migration_manifest_path(workspace_root)
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_name(f".{destination.name}.tmp-{uuid.uuid4().hex}")
    try:
        with temporary.open("x", encoding="utf-8") as stream:
            json.dump(manifest, stream, ensure_ascii=False, indent=2, sort_keys=True)
            stream.write("\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, destination)
    finally:
        temporary.unlink(missing_ok=True)
    gitignore_path = destination.parent.parent / ".gitignore"
    if not gitignore_path.exists():
        gitignore_path.write_text("*\n", encoding="utf-8")
    return destination
