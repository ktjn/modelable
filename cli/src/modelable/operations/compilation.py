from __future__ import annotations

import dataclasses
import difflib
import hashlib
import json
import os
import shutil
import tempfile
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal, cast

from modelable.artifact_manifest import MANIFEST_NAME, build_artifact_manifest, write_artifact_manifest
from modelable.compiler.workspace import Workspace, load_workspace
from modelable.config import load_config
from modelable.diagnostics.model import Diagnostic
from modelable.emitters.base import EmittedArtifact, compute_content_hash
from modelable.emitters.descriptors import DescriptorGenerationError, compile_descriptor_set
from modelable.emitters.targets import (
    emit_target,
    get_codegen_target,
    list_implemented_codegen_targets,
)
from modelable.extensions import (
    ExtensionDescriptorError,
    advisory_capability_losses,
    validate_extension_admission,
)
from modelable.operations.compilation_audit import (
    CompilationAuditDestination,
    CompilationAuditRecord,
)
from modelable.operations.file_transaction import (
    FileTransaction,
    FileTransactionCommittedError,
    RollbackError,
    StagedFile,
)
from modelable.overlays import OverlayDocument, OverlayError, load_overlay
from modelable.parser.ir import (
    ArrayType,
    EnumProjectionDecl,
    EnumRefType,
    FieldDef,
    FieldType,
    MapType,
    MdlFile,
    NamedType,
    ObjectType,
    ParseError,
    SemanticTypeDecl,
    UnionType,
)
from modelable.planner.plans import write_plans
from modelable.planner.protocol import PLAN_V1_SCHEMA
from modelable.registry.enum_numbers import EnumNumberAllocation, EnumNumberConflictError, allocate_enum_numbers
from modelable.registry.enum_numbers import read_lock_file as read_enum_numbers_lock_file
from modelable.registry.enum_numbers import write_lock_file as write_enum_numbers_lock_file
from modelable.registry.factory import get_registry
from modelable.registry.ids import RegistryIdLock, allocate_registry_ids, read_lock_file, write_lock_file
from modelable.registry.index import build_registry
from modelable.registry.mapping_resolver import MappingSelectionError, validate_mapping_selection
from modelable.registry.protobuf_numbers import (
    MissingFieldNumberEvidenceError,
    ProtobufFieldAllocation,
    ProtobufFieldNumberConflictError,
    allocate_protobuf_field_numbers,
)
from modelable.registry.protobuf_numbers import read_lock_file as read_protobuf_numbers_lock_file
from modelable.registry.protobuf_numbers import write_lock_file as write_protobuf_numbers_lock_file
from modelable.registry.resolver import resolve_model_ref, resolve_named_declaration
from modelable.registry.snapshot import load_snapshot_extension_pins, load_workspace_with_snapshot
from modelable.registry.usage import build_usage_manifest
from modelable.registry.usage_protocol import USAGE_MANIFEST_NAME, write_usage_manifest

TARGETS = tuple(target.name for target in list_implemented_codegen_targets())
# Target support is enabled one target-family slice at a time after real
# compiler verification.
_ENUM_PROJECTION_FIELD_SUPPORTED_TARGETS: frozenset[str] = frozenset(
    target.name for target in list_implemented_codegen_targets() if "enum-projections" in target.capabilities
)

_DEFAULT_OUT_DIRS: dict[str, Path] = {
    target.name: target.default_out_dir
    for target in list_implemented_codegen_targets()
    if target.default_out_dir is not None
}
_TEXT_PREVIEW_LIMIT = 2 * 1024 * 1024
_INTERNAL_MODELABLE_PATHS = {
    (".modelable", "audit"),
    (".modelable", "locks"),
    (".modelable", "staging"),
}


def default_output_dir(target: str) -> Path:
    """Return the authoritative default output directory for a target."""
    try:
        target_obj = get_codegen_target(target)
    except KeyError as error:
        raise CompilationError(f"Unknown compilation target: {target}") from error
    if getattr(target_obj, "status", "implemented") != "implemented":
        raise CompilationError(f"Unknown compilation target: {target}")
    default_dir = getattr(target_obj, "default_out_dir", None)
    if not isinstance(default_dir, Path):
        return Path("./dist") / target
    return default_dir


class CompilationError(Exception):
    """A user-facing failure while compiling a workspace."""


class CompilationDiagnosticsError(CompilationError):
    """Structured parse or workspace diagnostics for presentation adapters."""

    def __init__(
        self,
        diagnostics: tuple[Diagnostic, ...],
        *,
        origin: Literal["parse", "workspace"],
    ) -> None:
        self.diagnostics = diagnostics
        self.origin = origin
        super().__init__("\n".join(diagnostic.message for diagnostic in diagnostics))


class StaleCompilationError(CompilationError):
    """A pending compilation no longer matches the confirmed workspace state."""


@dataclass(frozen=True)
class CompilationRequest:
    source: Path
    target: str
    out_dir: Path | None = None
    registry_path: str = ".modelable/registry.db"
    snapshot_path: Path | None = None
    registry_ids_path: Path = Path("registry-ids.lock")
    allow_orphaned_registry_ids: bool = False
    enum_numbers_path: Path = Path("enum-numbers.lock")
    protobuf_numbers_path: Path = Path("protobuf-numbers.lock")
    domains: tuple[str, ...] = ()
    descriptor_set: bool = False
    package: str | None = None
    overlay_path: Path | None = None
    usage_manifest: bool = False
    mapping_selection: str | None = None


@dataclass(frozen=True)
class CompilationPolicy:
    restrict_to_workspace: bool
    write_audit: bool

    @classmethod
    def conversation(cls) -> CompilationPolicy:
        return cls(restrict_to_workspace=True, write_audit=True)


@dataclass(frozen=True)
class FileFingerprint:
    path: Path
    content_hash: str
    size: int
    resolved_parent: Path


@dataclass(frozen=True)
class CompilationFilePreview:
    category: Literal[
        "registry_ids", "enum_numbers", "protobuf_numbers", "registry", "plan", "artifact", "descriptor", "manifest"
    ]
    destination: Path
    staged_path: Path
    status: Literal["created", "changed", "unchanged"]
    media_type: str
    ref: str | None
    before_hash: str | None
    after_hash: str
    before_size: int
    after_size: int
    before_text: str | None
    after_text: str | None
    diff_text: str | None
    resolved_parent: Path


@dataclass(frozen=True)
class AffectedDefinition:
    ref: str
    status: str
    reason: str


@dataclass(frozen=True)
class RegistryIdChange:
    ref: str
    registry_id: int


@dataclass(frozen=True)
class PendingCompilation:
    action_id: str
    request: CompilationRequest
    workspace_root: Path
    staging_dir: Path
    files: tuple[CompilationFilePreview, ...]
    source_fingerprints: tuple[FileFingerprint, ...]
    affected_definitions: tuple[AffectedDefinition, ...]
    registry_id_changes: tuple[RegistryIdChange, ...]
    registry_ids_before: dict[str, int]
    warnings: tuple[str, ...]
    manifest_fingerprint: str
    preview_timestamp: str
    audit_resolved_parent: Path

    @property
    def audit_path(self) -> Path:
        return _compilation_audit_path(self.workspace_root, self.action_id)


@dataclass(frozen=True)
class CompilationConfirmation:
    session_id: str
    action_id: str
    manifest_fingerprint: str
    surface: Literal["cli-chat", "vscode-chat"]
    provider: str | None
    model: str | None


@dataclass(frozen=True)
class AppliedCompilation:
    action_id: str
    written_paths: tuple[Path, ...]
    affected_definitions: tuple[AffectedDefinition, ...]
    files: tuple[CompilationFilePreview, ...]
    audit_path: Path


@dataclass(frozen=True)
class CompilationEvent:
    level: Literal["ok", "warning", "info"]
    message: str
    path: Path | None = None
    content_hash: str | None = None


@dataclass(frozen=True)
class DirectCompilationResult:
    written_paths: tuple[Path, ...]
    events: tuple[CompilationEvent, ...]


@dataclass(frozen=True)
class _CompilationRunResult:
    direct: DirectCompilationResult
    artifacts: tuple[EmittedArtifact, ...]


class CompilationService:
    def __init__(
        self,
        *,
        temp_root: Path | None = None,
        new_id: Callable[[], str] = lambda: str(uuid.uuid4()),
        clock: Callable[[], str] = lambda: _timestamp_now(),
        transaction_factory: Callable[[Path], FileTransaction] = (
            lambda root: FileTransaction(
                workspace_root=root,
                lock_timeout=30,
            )
        ),
    ) -> None:
        self.temp_root = temp_root
        self.new_id = new_id
        self.clock = clock
        self.transaction_factory = transaction_factory

    def execute_direct(self, request: CompilationRequest) -> DirectCompilationResult:
        workspace_root = _workspace_root(request.source)
        staging_dir = Path(
            tempfile.mkdtemp(
                prefix="modelable-direct-compile-",
                dir=self.temp_root,
            )
        ).resolve()
        try:
            with (
                RegistryIdLock(_registry_ids_path(request, workspace_root)),
                RegistryIdLock(_enum_numbers_path(request, workspace_root)),
                RegistryIdLock(_protobuf_numbers_path(request, workspace_root)),
            ):
                result = self._execute_direct_staged(
                    request,
                    workspace_root=workspace_root,
                    staging_dir=staging_dir,
                )
        except FileTransactionCommittedError as error:
            _remove_staging_after_commit(staging_dir, error)
            raise
        except BaseException:
            _remove_staging(staging_dir)
            raise
        _remove_staging_after_success(staging_dir, result.written_paths)
        return result

    def _execute_direct_staged(
        self,
        request: CompilationRequest,
        *,
        workspace_root: Path,
        staging_dir: Path,
    ) -> DirectCompilationResult:
        # Finish or undo a promotion that a dead process left behind before
        # reading any workspace state to stage from.
        self.transaction_factory(workspace_root).recover()
        staged_output = staging_dir / "output"
        staged_registry_ids = staging_dir / "registry-ids.lock"
        staged_enum_numbers = staging_dir / "enum-numbers.lock"
        staged_protobuf_numbers = staging_dir / "protobuf-numbers.lock"
        staged_registry = staging_dir / "registry" / "registry.db"
        staged_plans = staging_dir / "plans"
        if request.registry_ids_path.exists():
            staged_registry_ids.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(request.registry_ids_path, staged_registry_ids)
        if request.enum_numbers_path.exists():
            staged_enum_numbers.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(request.enum_numbers_path, staged_enum_numbers)
        if request.protobuf_numbers_path.exists():
            staged_protobuf_numbers.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(request.protobuf_numbers_path, staged_protobuf_numbers)
        staged_request = dataclasses.replace(
            request,
            out_dir=staged_output,
            registry_path=(
                request.registry_path if request.registry_path.startswith("oci://") else str(staged_registry)
            ),
            registry_ids_path=staged_registry_ids,
            enum_numbers_path=staged_enum_numbers,
            protobuf_numbers_path=staged_protobuf_numbers,
        )
        run = _run_compilation(
            staged_request,
            plans_dir=staged_plans,
            registry_work_dir=staging_dir / "registry-work",
        )
        mapper = _DirectPathMapper(
            request=request,
            workspace_root=workspace_root,
            staged_output=staged_output,
            staged_registry_ids=staged_registry_ids,
            staged_enum_numbers=staged_enum_numbers,
            staged_protobuf_numbers=staged_protobuf_numbers,
            staged_registry=staged_registry,
            staged_plans=staged_plans,
        )
        staged_files = tuple(
            StagedFile.from_path(
                destination=mapper.destination_for(path),
                staged_path=path.resolve(),
            )
            for path in sorted(
                run.direct.written_paths,
                key=mapper.promotion_order,
            )
        )
        output = request.out_dir or default_output_dir(request.target)
        written_paths = self.transaction_factory(workspace_root).promote(
            staged_files,
            required_directories=(output,) if staged_output.is_dir() else (),
        )
        return DirectCompilationResult(
            written_paths=written_paths,
            events=tuple(mapper.event(event) for event in run.direct.events),
        )

    def preview(
        self,
        request: CompilationRequest,
        *,
        policy: CompilationPolicy,
    ) -> PendingCompilation:
        workspace_root = _workspace_root(request.source)
        workspace = _load_preview_workspace(request.source)
        source_paths = _validated_source_paths(workspace, workspace_root)
        layout = _validate_preview_request(request, workspace_root, source_paths, policy)
        config_path = _configuration_input_path(request, workspace_root)
        input_paths = (
            *source_paths,
            *((config_path,) if config_path is not None else ()),
            *((layout.overlay,) if layout.overlay is not None else ()),
        )
        source_fingerprints = tuple(_fingerprint_source(path) for path in input_paths)
        existing_registry_ids = read_lock_file(layout.registry_ids)
        if self.temp_root is not None and Path(self.temp_root).resolve().is_relative_to(workspace_root):
            raise CompilationError("Compilation staging must be created outside the workspace.")

        staging_dir = Path(
            tempfile.mkdtemp(
                prefix="modelable-compile-",
                dir=self.temp_root,
            )
        ).resolve()
        try:
            staged_request = _stage_request(request, workspace_root, staging_dir, layout)
            if layout.registry_ids.exists():
                staged_request.registry_ids_path.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(layout.registry_ids, staged_request.registry_ids_path)
            if layout.enum_numbers.exists():
                staged_request.enum_numbers_path.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(layout.enum_numbers, staged_request.enum_numbers_path)
            if layout.protobuf_numbers.exists():
                staged_request.protobuf_numbers_path.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(layout.protobuf_numbers, staged_request.protobuf_numbers_path)

            run = _run_compilation(
                staged_request,
                plans_dir=staging_dir / ".modelable" / "plans",
            )
            result = run.direct
            artifact_refs = {Path(artifact.path).resolve(): artifact.ref for artifact in run.artifacts}

            files = _build_file_previews(
                result.written_paths,
                staging_dir=staging_dir,
                workspace_root=workspace_root,
                source_paths=set(source_paths),
                layout=layout,
                artifact_refs=artifact_refs,
            )
            _check_text_preview_limit(files)
            staged_registry_ids = read_lock_file(staged_request.registry_ids_path)
            registry_id_changes = tuple(
                RegistryIdChange(ref, registry_id)
                for ref, registry_id in sorted(staged_registry_ids.items())
                if ref not in existing_registry_ids
            )
            affected_definitions = _affected_definitions(
                workspace,
                request,
                artifacts=run.artifacts,
                registry_id_changes=registry_id_changes,
            )
            warnings = tuple(
                _sanitize_preview_warning(
                    event.message,
                    files=files,
                    staging_dir=staging_dir,
                    workspace_root=workspace_root,
                )
                for event in result.events
                if event.level == "warning"
            )
            action_id = self.new_id()
            preview_timestamp = self.clock()
            audit_resolved_parent = (workspace_root / ".modelable" / "audit" / "compilations").resolve(strict=False)
            manifest_fingerprint = _manifest_fingerprint(
                action_id=action_id,
                request=request,
                workspace_root=workspace_root,
                staging_dir=staging_dir,
                files=files,
                source_fingerprints=source_fingerprints,
                affected_definitions=affected_definitions,
                registry_id_changes=registry_id_changes,
                warnings=warnings,
                audit_resolved_parent=audit_resolved_parent,
                preview_timestamp=preview_timestamp,
            )
            return PendingCompilation(
                action_id=action_id,
                request=request,
                workspace_root=workspace_root,
                staging_dir=staging_dir,
                files=files,
                source_fingerprints=source_fingerprints,
                affected_definitions=affected_definitions,
                registry_id_changes=registry_id_changes,
                registry_ids_before=existing_registry_ids,
                warnings=warnings,
                manifest_fingerprint=manifest_fingerprint,
                preview_timestamp=preview_timestamp,
                audit_resolved_parent=audit_resolved_parent,
            )
        except BaseException:
            _remove_staging(staging_dir)
            raise

    def discard(self, pending: PendingCompilation) -> None:
        _remove_staging(pending.staging_dir)

    def apply(
        self,
        pending: PendingCompilation,
        *,
        confirmation: CompilationConfirmation,
    ) -> AppliedCompilation:
        try:
            _verify_confirmation(pending, confirmation)
            audit_path = pending.audit_path
            audit_staged_path = pending.staging_dir / "compilation-audit.json"
            audit_staged_path.write_bytes(
                _audit_record(
                    pending,
                    confirmation,
                    confirmation_timestamp=self.clock(),
                ).to_bytes()
            )
            transaction_files = [
                StagedFile(
                    destination=item.destination,
                    staged_path=item.staged_path,
                    content_hash=item.after_hash,
                )
                for item in pending.files
            ]
            transaction_files.append(
                StagedFile.from_path(
                    destination=audit_path,
                    staged_path=audit_staged_path,
                )
            )
            registry_ids_path = next(item.destination for item in pending.files if item.category == "registry_ids")
            with RegistryIdLock(registry_ids_path):
                _verify_apply_freshness(pending, audit_path)
                if read_lock_file(registry_ids_path) != pending.registry_ids_before:
                    raise StaleCompilationError("The registry ID ledger changed after this compilation was previewed.")
                written_paths = self.transaction_factory(pending.workspace_root).promote(
                    transaction_files,
                    validate=lambda: _verify_apply_freshness(
                        pending,
                        audit_path,
                    ),
                )
            applied = AppliedCompilation(
                action_id=pending.action_id,
                written_paths=written_paths,
                affected_definitions=pending.affected_definitions,
                files=pending.files,
                audit_path=audit_path,
            )
        except FileTransactionCommittedError as error:
            _remove_staging_after_commit(pending.staging_dir, error)
            raise
        except BaseException:
            _remove_staging(pending.staging_dir)
            raise
        _remove_staging_after_success(pending.staging_dir, applied.written_paths)
        return applied


@dataclass(frozen=True)
class _PreviewLayout:
    out_dir: Path
    registry: Path
    registry_ids: Path
    enum_numbers: Path
    protobuf_numbers: Path
    overlay: Path | None


@dataclass(frozen=True)
class _DirectPathMapper:
    request: CompilationRequest
    workspace_root: Path
    staged_output: Path
    staged_registry_ids: Path
    staged_enum_numbers: Path
    staged_protobuf_numbers: Path
    staged_registry: Path
    staged_plans: Path

    def promotion_order(self, staged_path: Path) -> tuple[int, str]:
        resolved = staged_path.resolve()
        if resolved == self.staged_registry_ids.resolve():
            return (0, str(resolved))
        if resolved == self.staged_enum_numbers.resolve():
            return (0, str(resolved))
        if resolved == self.staged_protobuf_numbers.resolve():
            return (0, str(resolved))
        if resolved == self.staged_registry.resolve():
            return (1, str(resolved))
        if resolved.is_relative_to(self.staged_plans.resolve()):
            return (2, str(resolved))
        if resolved.is_relative_to(self.staged_output.resolve()):
            return (3, str(resolved))
        return (4, str(resolved))

    def destination_for(self, staged_path: Path) -> Path:
        resolved = staged_path.resolve()
        if resolved == self.staged_registry_ids.resolve():
            return self.request.registry_ids_path
        if resolved == self.staged_enum_numbers.resolve():
            return self.request.enum_numbers_path
        if resolved == self.staged_protobuf_numbers.resolve():
            return self.request.protobuf_numbers_path
        if resolved == self.staged_registry.resolve():
            return Path(self.request.registry_path)
        if resolved.is_relative_to(self.staged_plans.resolve()):
            relative = resolved.relative_to(self.staged_plans.resolve())
            return (self.workspace_root / ".modelable" / "plans" / relative).resolve()
        if resolved.is_relative_to(self.staged_output.resolve()):
            relative = resolved.relative_to(self.staged_output.resolve())
            output = self.request.out_dir or default_output_dir(self.request.target)
            return output / relative
        raise CompilationError(f"Direct compiler wrote outside staging: {staged_path}")

    def event(self, event: CompilationEvent) -> CompilationEvent:
        if event.path is None:
            staged_registry_message = f"wrote {self.staged_registry}"
            message = (
                f"wrote {self.request.registry_path}" if event.message == staged_registry_message else event.message
            )
            return dataclasses.replace(event, message=message)
        resolved = event.path.resolve()
        if resolved.is_relative_to(self.staged_plans.resolve()):
            destination = Path(".modelable") / "plans" / resolved.relative_to(self.staged_plans.resolve())
        else:
            destination = self.destination_for(event.path)
        message = f"wrote {destination}" if event.message.startswith("wrote ") else str(destination)
        return dataclasses.replace(event, message=message, path=destination)


def _workspace_root(source: Path) -> Path:
    resolved = source.resolve()
    if resolved.is_file():
        return resolved.parent
    return resolved


def _registry_ids_path(request: CompilationRequest, workspace_root: Path) -> Path:
    path = request.registry_ids_path
    return path if path.is_absolute() else workspace_root / path


def _enum_numbers_path(request: CompilationRequest, workspace_root: Path) -> Path:
    path = request.enum_numbers_path
    return path if path.is_absolute() else workspace_root / path


def _protobuf_numbers_path(request: CompilationRequest, workspace_root: Path) -> Path:
    path = request.protobuf_numbers_path
    return path if path.is_absolute() else workspace_root / path


def _load_preview_workspace(source: Path) -> Workspace:
    try:
        workspace = load_workspace(source)
    except FileNotFoundError as exc:
        raise CompilationError(str(exc)) from exc
    except ParseError as exc:
        raise CompilationDiagnosticsError(
            (exc.diagnostic(path=str(source)),),
            origin="parse",
        ) from exc
    if workspace.errors:
        raise CompilationDiagnosticsError(tuple(workspace.errors), origin="workspace")
    return workspace


def _validated_source_paths(workspace: Workspace, workspace_root: Path) -> tuple[Path, ...]:
    paths: list[Path] = []
    for source in workspace.sources:
        if source.path is None:
            continue
        path = source.path.resolve()
        if not path.is_relative_to(workspace_root):
            raise CompilationError(f".mdl source resolves outside the workspace: {source.path}")
        paths.append(path)
    return tuple(sorted(paths))


def _validate_preview_request(
    request: CompilationRequest,
    workspace_root: Path,
    source_paths: tuple[Path, ...],
    policy: CompilationPolicy,
) -> _PreviewLayout:
    default_output_dir(request.target)
    if request.registry_path.startswith("oci://"):
        raise CompilationError("OCI registry paths are not allowed for conversational compilation.")
    if request.descriptor_set and request.target not in ("protobuf", "grpc"):
        raise CompilationError("descriptor sets are supported only for protobuf and grpc targets")
    if not policy.restrict_to_workspace:
        raise CompilationError("Compilation preview requires a workspace-restricted policy.")

    output = request.out_dir or default_output_dir(request.target)
    out_dir = _resolve_conversation_path(
        workspace_root,
        output,
        label="output path",
        source_paths=source_paths,
        reject_modelable=True,
    )
    registry = _resolve_conversation_path(
        workspace_root,
        Path(request.registry_path),
        label="registry path",
        source_paths=source_paths,
    )
    registry_ids = _resolve_conversation_path(
        workspace_root,
        request.registry_ids_path,
        label="registry ID path",
        source_paths=source_paths,
    )
    enum_numbers = _resolve_conversation_path(
        workspace_root,
        request.enum_numbers_path,
        label="enum number ledger path",
        source_paths=source_paths,
    )
    protobuf_numbers = _resolve_conversation_path(
        workspace_root,
        request.protobuf_numbers_path,
        label="protobuf field number ledger path",
        source_paths=source_paths,
    )
    if registry == registry_ids:
        raise CompilationError("Registry and registry ID paths must be distinct.")
    if registry_ids == enum_numbers:
        raise CompilationError("Registry ID and enum number ledger paths must be distinct.")
    if registry == enum_numbers:
        raise CompilationError("Registry and enum number ledger paths must be distinct.")
    if registry_ids == protobuf_numbers:
        raise CompilationError("Registry ID and protobuf field number ledger paths must be distinct.")
    if enum_numbers == protobuf_numbers:
        raise CompilationError("Enum number and protobuf field number ledger paths must be distinct.")
    if registry == protobuf_numbers:
        raise CompilationError("Registry and protobuf field number ledger paths must be distinct.")
    if out_dir == registry_ids or out_dir.is_relative_to(registry_ids):
        raise CompilationError("Output path overlaps the registry ID control path.")
    if out_dir == enum_numbers or out_dir.is_relative_to(enum_numbers):
        raise CompilationError("Output path overlaps the enum number ledger control path.")
    if out_dir == protobuf_numbers or out_dir.is_relative_to(protobuf_numbers):
        raise CompilationError("Output path overlaps the protobuf field number ledger control path.")
    if out_dir == registry or out_dir.is_relative_to(registry):
        raise CompilationError("Output path overlaps the registry control path.")
    overlay = _resolve_overlay_path(
        _requested_overlay_path(request, workspace_root),
        workspace_root,
        require_relative=True,
        source_paths=source_paths,
        target=request.target,
    )
    return _PreviewLayout(
        out_dir=out_dir,
        registry=registry,
        registry_ids=registry_ids,
        enum_numbers=enum_numbers,
        protobuf_numbers=protobuf_numbers,
        overlay=overlay,
    )


def _resolve_conversation_path(
    workspace_root: Path,
    path: Path,
    *,
    label: str,
    source_paths: tuple[Path, ...] | set[Path],
    reject_modelable: bool = False,
) -> Path:
    if path.is_absolute():
        raise CompilationError(f"{label} must be workspace-relative.")
    normalized = Path(os.path.normpath(workspace_root / path))
    resolved = normalized.resolve(strict=False)
    if not resolved.is_relative_to(workspace_root):
        raise CompilationError(f"{label} resolves outside the workspace: {path}")

    relative_parts = tuple(
        canonical
        for part in resolved.relative_to(workspace_root).parts
        if (canonical := _canonical_policy_component(part))
    )
    if ".git" in relative_parts:
        raise CompilationError(f"{label} must not be inside .git: {path}")
    for prohibited in _INTERNAL_MODELABLE_PATHS:
        if relative_parts[: len(prohibited)] == prohibited:
            rendered = "/".join(prohibited)
            raise CompilationError(f"{label} must not be inside {rendered}: {path}")
    if reject_modelable and relative_parts[:1] == (".modelable",):
        raise CompilationError(f"output path must not use internal .modelable paths: {path}")
    if (
        any(resolved == source or resolved.is_relative_to(source) for source in source_paths)
        or resolved.suffix.lower() == ".mdl"
    ):
        raise CompilationError(f"{label} overlaps a .mdl source: {path}")
    return normalized


def _resolve_overlay_path(
    path: Path | None,
    workspace_root: Path,
    *,
    require_relative: bool,
    source_paths: tuple[Path, ...] | set[Path] = (),
    target: str,
) -> Path | None:
    if path is None:
        return None
    if target not in ("sql-postgres", "sql-clickhouse"):
        raise CompilationError("--overlay is currently supported only for SQL targets.")
    if require_relative and path.is_absolute():
        raise CompilationError("overlay path must be workspace-relative.")
    candidate = path if path.is_absolute() else workspace_root / path
    resolved = candidate.resolve(strict=False)
    if not resolved.is_relative_to(workspace_root):
        raise CompilationError(f"overlay path resolves outside the workspace: {path}")
    relative_parts = tuple(_canonical_policy_component(part) for part in resolved.relative_to(workspace_root).parts)
    if ".git" in relative_parts or relative_parts[:2] in ((".modelable", "audit"), (".modelable", "locks")):
        raise CompilationError(f"overlay path is inside a protected workspace path: {path}")
    if any(resolved == source or resolved.is_relative_to(source) for source in source_paths):
        raise CompilationError(f"overlay path overlaps a .mdl source: {path}")
    if not resolved.is_file():
        raise CompilationError(f"overlay file does not exist: {path}")
    return resolved


def _requested_overlay_path(request: CompilationRequest, workspace_root: Path) -> Path | None:
    """Resolve the overlay for this compilation, if the caller supplied one.

    A *configured* overlay (`[[target]].overlay`) and the conventional
    `modelable.extensions/<target>.toml` are both removed in 3.0 (M07, D2):
    representation rules belong to an MDL `mapping`, which every SQL target
    resolves natively (T13/T14). A configured overlay is rejected rather than
    ignored, so it cannot silently stop applying.

    `request.overlay_path` survives for migration tooling only --
    `modelable migrate --prepare` fingerprints a 2.x overlay to produce the
    evidence a conversion is compared against. `modelable compile` no longer
    exposes a flag that sets it.
    """
    try:
        configured = load_config(workspace_root).overlay_for_target(request.target)
    except ValueError as exc:
        raise CompilationError(str(exc)) from exc
    if configured is not None and request.overlay_path is None:
        raise CompilationError(
            f"[[target]] '{request.target}' configures `overlay`, which is removed in Modelable 3.0; "
            "representation rules belong in an MDL `mapping` declaration. Run `modelable migrate --preview` "
            "to see the equivalent mapping, then `modelable migrate --apply` to write it and drop this key."
        )
    return request.overlay_path


def _configured_rust_temporal(request: CompilationRequest, workspace_root: Path) -> str | None:
    if request.target != "rust":
        return None
    return load_config(workspace_root).rust_temporal()


def _configured_rust_temporal_wire(request: CompilationRequest, workspace_root: Path) -> str | None:
    if request.target != "rust":
        return None
    return load_config(workspace_root).rust_temporal_wire()


def _configuration_input_path(request: CompilationRequest, workspace_root: Path) -> Path | None:
    if request.overlay_path is not None:
        return None
    config_path = workspace_root / "modelable.toml"
    return config_path.resolve() if config_path.is_file() else None


def _canonical_policy_component(component: str) -> str:
    return component.rstrip(" .").lower()


def _stage_request(
    request: CompilationRequest,
    workspace_root: Path,
    staging_dir: Path,
    layout: _PreviewLayout,
) -> CompilationRequest:
    def staged(path: Path) -> Path:
        return staging_dir / path.relative_to(workspace_root)

    return dataclasses.replace(
        request,
        source=request.source.resolve(),
        out_dir=staged(layout.out_dir),
        registry_path=str(staged(layout.registry)),
        registry_ids_path=staged(layout.registry_ids),
        enum_numbers_path=staged(layout.enum_numbers),
        protobuf_numbers_path=staged(layout.protobuf_numbers),
        overlay_path=layout.overlay,
    )


def _build_file_previews(
    written_paths: tuple[Path, ...],
    *,
    staging_dir: Path,
    workspace_root: Path,
    source_paths: set[Path],
    layout: _PreviewLayout,
    artifact_refs: dict[Path, str],
) -> tuple[CompilationFilePreview, ...]:
    previews: list[CompilationFilePreview] = []
    for written_path in sorted(set(written_paths)):
        staged_path = written_path.resolve()
        if not staged_path.is_relative_to(staging_dir):
            raise CompilationError(f"Compiler wrote outside the staging directory: {written_path}")
        relative = staged_path.relative_to(staging_dir)
        destination = workspace_root / relative
        _resolve_conversation_path(
            workspace_root,
            relative,
            label="generated destination",
            source_paths=source_paths,
            reject_modelable=relative.parts[:1] == (".modelable",)
            and not (
                destination == layout.registry
                or destination == layout.registry_ids
                or destination == layout.enum_numbers
                or destination == layout.protobuf_numbers
                or relative.parts[:2] == (".modelable", "plans")
            ),
        )
        category = _file_category(destination, layout)
        before_bytes = destination.read_bytes() if destination.exists() else None
        after_bytes = staged_path.read_bytes()
        previews.append(
            _file_preview(
                category=category,
                destination=destination,
                staged_path=staged_path,
                before_bytes=before_bytes,
                after_bytes=after_bytes,
                ref=artifact_refs.get(staged_path),
            )
        )
    return tuple(sorted(previews, key=lambda item: item.destination.as_posix()))


def _file_category(
    destination: Path,
    layout: _PreviewLayout,
) -> Literal[
    "registry_ids", "enum_numbers", "protobuf_numbers", "registry", "plan", "artifact", "descriptor", "manifest"
]:
    if destination == layout.registry_ids:
        return "registry_ids"
    if destination == layout.enum_numbers:
        return "enum_numbers"
    if destination == layout.protobuf_numbers:
        return "protobuf_numbers"
    if destination == layout.registry:
        return "registry"
    if destination.suffix == ".pb":
        return "descriptor"
    if destination.name.endswith(".plan.json"):
        return "plan"
    if destination.name in {MANIFEST_NAME, USAGE_MANIFEST_NAME}:
        return "manifest"
    return "artifact"


def _file_preview(
    *,
    category: Literal[
        "registry_ids", "enum_numbers", "protobuf_numbers", "registry", "plan", "artifact", "descriptor", "manifest"
    ],
    destination: Path,
    staged_path: Path,
    before_bytes: bytes | None,
    after_bytes: bytes,
    ref: str | None,
) -> CompilationFilePreview:
    before_hash = _bytes_hash(before_bytes) if before_bytes is not None else None
    after_hash = _bytes_hash(after_bytes)
    status: Literal["created", "changed", "unchanged"]
    if before_bytes is None:
        status = "created"
    elif before_bytes == after_bytes:
        status = "unchanged"
    else:
        status = "changed"

    before_text: str | None = None
    after_text: str | None = None
    diff_text: str | None = None
    is_binary = category in ("registry", "descriptor")
    if not is_binary:
        try:
            decoded_after = after_bytes.decode("utf-8")
            decoded_before = "" if before_bytes is None else before_bytes.decode("utf-8")
        except UnicodeDecodeError:
            is_binary = True
        else:
            if status != "unchanged":
                before_text = decoded_before
                after_text = decoded_after
                diff_text = "".join(
                    difflib.unified_diff(
                        decoded_before.splitlines(keepends=True),
                        decoded_after.splitlines(keepends=True),
                        fromfile=str(destination),
                        tofile=str(destination),
                    )
                )

    return CompilationFilePreview(
        category=category,
        destination=destination,
        staged_path=staged_path,
        status=status,
        media_type=_media_type(destination, binary=is_binary),
        ref=_plan_ref(destination) if category == "plan" else ref,
        before_hash=before_hash,
        after_hash=after_hash,
        before_size=len(before_bytes) if before_bytes is not None else 0,
        after_size=len(after_bytes),
        before_text=before_text,
        after_text=after_text,
        diff_text=diff_text,
        resolved_parent=destination.parent.resolve(strict=False),
    )


def _media_type(path: Path, *, binary: bool) -> str:
    if binary:
        return "application/octet-stream"
    if path.suffix == ".json" or path.name.endswith(".lock"):
        return "application/json"
    if path.suffix in (".yaml", ".yml"):
        return "application/yaml"
    return "text/plain; charset=utf-8"


def is_text_media_type(media_type: str) -> bool:
    normalized = media_type.partition(";")[0].strip().lower()
    return (
        normalized.startswith("text/")
        or normalized
        in {
            "application/json",
            "application/yaml",
            "application/x-yaml",
            "application/xml",
        }
        or normalized.endswith(("+json", "+yaml", "+xml"))
    )


def _plan_ref(path: Path) -> str | None:
    stem = path.name.removesuffix(".plan.json")
    domain_and_name, _, version = stem.rpartition(".v")
    return f"{domain_and_name}@{version}" if domain_and_name and version else None


def _check_text_preview_limit(files: tuple[CompilationFilePreview, ...]) -> None:
    payload = [
        {
            "before": item.before_text,
            "after": item.after_text,
            "diff": item.diff_text,
        }
        for item in files
        if item.after_text is not None
    ]
    size = len(json.dumps(payload, ensure_ascii=False).encode("utf-8"))
    if size > _TEXT_PREVIEW_LIMIT:
        raise CompilationError(
            "Compilation text preview exceeds the 2 MiB limit; use direct modelable compile instead."
        )


def _sanitize_preview_warning(
    warning: str,
    *,
    files: tuple[CompilationFilePreview, ...],
    staging_dir: Path,
    workspace_root: Path,
) -> str:
    sanitized = warning
    for item in sorted(
        files,
        key=lambda file: len(str(file.staged_path)),
        reverse=True,
    ):
        logical_path = item.destination.relative_to(workspace_root).as_posix()
        sanitized = sanitized.replace(str(item.staged_path), logical_path)
        sanitized = sanitized.replace(item.staged_path.as_posix(), logical_path)
    sanitized = sanitized.replace(str(staging_dir), ".")
    return sanitized.replace(staging_dir.as_posix(), ".")


def _fingerprint_source(path: Path) -> FileFingerprint:
    content = path.read_bytes()
    return FileFingerprint(
        path=path,
        content_hash=_bytes_hash(content),
        size=len(content),
        resolved_parent=path.parent.resolve(),
    )


def _affected_definitions(
    workspace: Workspace,
    request: CompilationRequest,
    *,
    artifacts: tuple[EmittedArtifact, ...],
    registry_id_changes: tuple[RegistryIdChange, ...],
) -> tuple[AffectedDefinition, ...]:
    affected: dict[str, AffectedDefinition] = {}
    artifact_refs = sorted({artifact.ref for artifact in artifacts})
    for ref in artifact_refs:
        affected[ref] = AffectedDefinition(ref, "generated", f"{request.target} artifact")
        for dependency in _definition_dependencies(workspace.mdl, ref):
            affected.setdefault(
                dependency,
                AffectedDefinition(dependency, "consumed", f"required by {ref}"),
            )
    for change in registry_id_changes:
        affected.setdefault(
            change.ref,
            AffectedDefinition(change.ref, "allocated", "new registry ID allocated"),
        )
    return tuple(affected[ref] for ref in sorted(affected))


def _definition_dependencies(mdl: MdlFile, ref: str) -> tuple[str, ...]:
    qualified_name, separator, version_text = ref.rpartition("@")
    if not separator:
        domain = next((item for item in mdl.domains if item.name == ref), None)
        if domain is None:
            return ()
        definitions = {
            *(
                f"{domain.name}.{name}@{version.version}"
                for name, versions in domain.models.items()
                for version in versions
            ),
            *(
                f"{domain.name}.{name}@{version.version}"
                for name, versions in domain.projections.items()
                for version in versions
            ),
        }
        domain_dependencies = set(definitions)
        for definition in definitions:
            domain_dependencies.update(_definition_dependencies(mdl, definition))
        return tuple(sorted(domain_dependencies))
    if not version_text.isdigit():
        return ()
    domain_name, separator, definition_name = qualified_name.partition(".")
    if not separator:
        return ()
    domain = next((item for item in mdl.domains if item.name == domain_name), None)
    if domain is None:
        return ()
    version = int(version_text)
    model = next(
        (item for item in domain.models.get(definition_name, ()) if item.version == version),
        None,
    )
    projection = next(
        (item for item in domain.projections.get(definition_name, ()) if item.version == version),
        None,
    )
    dependencies: set[str] = set()
    if model is not None:
        for field in model.fields:
            names: set[str] = set()
            _collect_named_type_names(field.type, names)
            dependencies.update(_semantic_refs(mdl, domain_name, names))
    if projection is not None:
        references = [
            (projection.source.model, projection.source.version),
            *((join.model, join.version) for join in projection.joins),
        ]
        for model_ref, version_spec in references:
            try:
                resolved = resolve_model_ref(mdl, model_ref, version_spec)
            except LookupError:
                continue
            dependency = resolved.identity
            dependencies.add(dependency)
            for source_field in resolved.version.fields:
                if not isinstance(source_field, FieldDef):
                    continue
                names = set()
                _collect_named_type_names(source_field.type, names)
                dependencies.update(_semantic_refs(mdl, resolved.domain_name, names))
    dependencies.discard(ref)
    return tuple(sorted(dependencies))


def _semantic_refs(mdl: MdlFile, current_domain: str, names: set[str]) -> set[str]:
    refs: set[str] = set()
    for name in sorted(names):
        try:
            resolved = resolve_named_declaration(mdl, current_domain, name, include_enum_projections=False)
            domain_name = resolved.domain_name
            decl = cast(SemanticTypeDecl, resolved.declaration)
        except LookupError:
            continue
        refs.add(f"{domain_name}.{decl.name}")
    return refs


def _manifest_fingerprint(
    *,
    action_id: str,
    request: CompilationRequest,
    workspace_root: Path,
    staging_dir: Path,
    files: tuple[CompilationFilePreview, ...],
    source_fingerprints: tuple[FileFingerprint, ...],
    affected_definitions: tuple[AffectedDefinition, ...],
    registry_id_changes: tuple[RegistryIdChange, ...],
    warnings: tuple[str, ...],
    audit_resolved_parent: Path,
    preview_timestamp: str,
) -> str:
    manifest = {
        "action_id": action_id,
        "request": {
            "source": str(request.source),
            "target": request.target,
            "out_dir": str(request.out_dir) if request.out_dir is not None else None,
            "registry_path": request.registry_path,
            "registry_ids_path": str(request.registry_ids_path),
            "allow_orphaned_registry_ids": request.allow_orphaned_registry_ids,
            "domains": request.domains,
            "descriptor_set": request.descriptor_set,
            "overlay_path": str(request.overlay_path) if request.overlay_path is not None else None,
            "usage_manifest": request.usage_manifest,
        },
        "workspace_root": str(workspace_root),
        "files": [
            {
                "category": item.category,
                "destination": str(item.destination),
                "staged_path": str(item.staged_path.resolve().relative_to(staging_dir.resolve())),
                "status": item.status,
                "media_type": item.media_type,
                "ref": item.ref,
                "before_hash": item.before_hash,
                "after_hash": item.after_hash,
                "before_size": item.before_size,
                "after_size": item.after_size,
                "resolved_parent": str(item.resolved_parent),
            }
            for item in files
        ],
        "sources": [
            {
                "path": str(item.path),
                "content_hash": item.content_hash,
                "size": item.size,
                "resolved_parent": str(item.resolved_parent),
            }
            for item in source_fingerprints
        ],
        "affected": [dataclasses.asdict(item) for item in affected_definitions],
        "registry_id_changes": [dataclasses.asdict(item) for item in registry_id_changes],
        "warnings": warnings,
        "audit_resolved_parent": str(audit_resolved_parent),
        "preview_timestamp": preview_timestamp,
    }
    serialized = json.dumps(manifest, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return _bytes_hash(serialized.encode("utf-8"))


def _bytes_hash(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()


def _timestamp_now() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


def _compilation_audit_path(workspace_root: Path, action_id: str) -> Path:
    return workspace_root / ".modelable" / "audit" / "compilations" / f"{action_id}.json"


def _verify_confirmation(
    pending: PendingCompilation,
    confirmation: CompilationConfirmation,
) -> None:
    if confirmation.action_id != pending.action_id:
        raise StaleCompilationError("Compilation confirmation action ID does not match.")
    if confirmation.manifest_fingerprint != pending.manifest_fingerprint:
        raise StaleCompilationError("Compilation confirmation manifest fingerprint does not match.")


def _verify_freshness(pending: PendingCompilation) -> None:
    for source in pending.source_fingerprints:
        if not source.path.is_file():
            raise StaleCompilationError(f"Compilation source changed after preview: {source.path}")
        content = source.path.read_bytes()
        if len(content) != source.size or _bytes_hash(content) != source.content_hash:
            raise StaleCompilationError(f"Compilation source changed after preview: {source.path}")
        if source.path.parent.resolve(strict=False) != source.resolved_parent:
            raise StaleCompilationError(f"Compilation source resolved parent changed after preview: {source.path}")

    for item in pending.files:
        exists = item.destination.is_file()
        if item.before_hash is None:
            if exists or item.destination.exists():
                raise StaleCompilationError(
                    f"Compilation {_category_label(item.category)} destination changed "
                    f"after preview: {item.destination}"
                )
        elif not exists:
            raise StaleCompilationError(
                f"Compilation {_category_label(item.category)} destination changed after preview: {item.destination}"
            )
        else:
            content = item.destination.read_bytes()
            if len(content) != item.before_size or _bytes_hash(content) != item.before_hash:
                raise StaleCompilationError(
                    f"Compilation {_category_label(item.category)} destination changed "
                    f"after preview: {item.destination}"
                )
        if item.destination.parent.resolve(strict=False) != item.resolved_parent:
            raise StaleCompilationError(f"Compilation resolved parent changed after preview: {item.destination.parent}")

    for item in pending.files:
        if not item.staged_path.is_file() or not item.staged_path.resolve().is_relative_to(pending.staging_dir):
            raise StaleCompilationError(f"Compilation staged file changed after preview: {item.staged_path}")
        content = item.staged_path.read_bytes()
        if len(content) != item.after_size or _bytes_hash(content) != item.after_hash:
            raise StaleCompilationError(f"Compilation staged file changed after preview: {item.staged_path}")

    manifest_fingerprint = _manifest_fingerprint(
        action_id=pending.action_id,
        request=pending.request,
        workspace_root=pending.workspace_root,
        staging_dir=pending.staging_dir,
        files=pending.files,
        source_fingerprints=pending.source_fingerprints,
        affected_definitions=pending.affected_definitions,
        registry_id_changes=pending.registry_id_changes,
        warnings=pending.warnings,
        audit_resolved_parent=pending.audit_resolved_parent,
        preview_timestamp=pending.preview_timestamp,
    )
    if manifest_fingerprint != pending.manifest_fingerprint:
        raise StaleCompilationError("Compilation manifest changed after preview.")


def _verify_apply_freshness(
    pending: PendingCompilation,
    audit_path: Path,
) -> None:
    _verify_freshness(pending)
    if audit_path.exists():
        raise StaleCompilationError(f"Compilation audit destination changed after preview: {audit_path}")
    if audit_path.parent.resolve(strict=False) != pending.audit_resolved_parent:
        raise StaleCompilationError(f"Compilation audit resolved parent changed after preview: {audit_path.parent}")


def _category_label(
    category: Literal[
        "registry_ids", "enum_numbers", "protobuf_numbers", "registry", "plan", "artifact", "descriptor", "manifest"
    ],
) -> str:
    return category.replace("_", " ")


def _audit_record(
    pending: PendingCompilation,
    confirmation: CompilationConfirmation,
    *,
    confirmation_timestamp: str,
) -> CompilationAuditRecord:
    output = pending.request.out_dir or default_output_dir(pending.request.target)
    return CompilationAuditRecord(
        action_id=pending.action_id,
        session_id=confirmation.session_id,
        preview_timestamp=pending.preview_timestamp,
        confirmation_timestamp=confirmation_timestamp,
        confirmation_surface=confirmation.surface,
        provider=confirmation.provider,
        model=confirmation.model,
        plan={
            "descriptorSet": pending.request.descriptor_set,
            "domains": list(pending.request.domains),
            "output": output.as_posix(),
            "target": pending.request.target,
        },
        affected_definitions=tuple(item.ref for item in pending.affected_definitions),
        destinations=tuple(
            CompilationAuditDestination(
                status=item.status,
                path=item.destination.relative_to(pending.workspace_root).as_posix(),
                size=item.after_size,
                content_hash=item.after_hash,
            )
            for item in pending.files
        ),
        registry_id_allocations=tuple((item.ref, item.registry_id) for item in pending.registry_id_changes),
        warnings=pending.warnings,
        manifest_fingerprint=pending.manifest_fingerprint,
        outcome="applied",
    )


def _remove_staging(path: Path) -> None:
    if not path.exists():
        return
    try:
        shutil.rmtree(path)
    except OSError as exc:
        raise CompilationError(f"Compilation staging cleanup failed: {path}") from exc
    if path.exists():
        raise CompilationError(f"Compilation staging cleanup failed: {path}")


def _remove_staging_after_success(path: Path, written_paths: tuple[Path, ...]) -> None:
    try:
        _remove_staging(path)
    except Exception as cleanup_error:
        raise FileTransactionCommittedError(
            written_paths,
            (RollbackError(path, cleanup_error),),
        ) from cleanup_error


def _remove_staging_after_commit(
    path: Path,
    committed_error: FileTransactionCommittedError,
) -> None:
    try:
        _remove_staging(path)
    except Exception as cleanup_error:
        raise FileTransactionCommittedError(
            committed_error.written_paths,
            (
                *committed_error.cleanup_errors,
                RollbackError(path, cleanup_error),
            ),
        ) from committed_error


def _execute_compilation(request: CompilationRequest) -> DirectCompilationResult:
    return _run_compilation(request, plans_dir=Path(".modelable/plans")).direct


def _run_compilation(
    request: CompilationRequest,
    *,
    plans_dir: Path,
    registry_work_dir: Path = Path(".modelable"),
) -> _CompilationRunResult:
    default_output_dir(request.target)

    workspace_root = _workspace_root(request.source)
    overlay_path = _resolve_overlay_path(
        _requested_overlay_path(request, workspace_root),
        workspace_root,
        require_relative=False,
        target=request.target,
    )
    overlay: OverlayDocument | None = None
    if overlay_path is not None:
        try:
            overlay = load_overlay(overlay_path)
        except OverlayError as exc:
            raise CompilationError(str(exc)) from exc

    try:
        workspace = load_workspace(request.source)
    except FileNotFoundError:
        return _CompilationRunResult(
            direct=DirectCompilationResult(
                written_paths=(),
                events=(CompilationEvent("warning", "No .mdl files found."),),
            ),
            artifacts=(),
        )
    except ParseError as exc:
        raise CompilationDiagnosticsError(
            (exc.diagnostic(path=str(request.source)),),
            origin="parse",
        ) from exc

    if request.snapshot_path is not None:
        try:
            workspace = load_workspace_with_snapshot(workspace, request.snapshot_path)
        except (FileNotFoundError, ValueError) as exc:
            raise CompilationError(f"Cannot load offline registry snapshot: {exc}") from exc

    if workspace.errors:
        raise CompilationDiagnosticsError(
            tuple(workspace.errors),
            origin="workspace",
        )

    registry_lock = (
        request.snapshot_path / "registry.lock"
        if request.snapshot_path is not None
        else _workspace_root(request.source) / ".modelable" / "registry.lock"
    )
    try:
        extension_pins = load_snapshot_extension_pins(registry_lock.parent)
    except ValueError as exc:
        raise CompilationError(f"Cannot load extension provenance from registry snapshot: {exc}") from exc

    _reject_unsupported_enum_projection_fields(workspace, request.target)
    emit_workspace = _scope_workspace(workspace, request)
    _validate_package_request(workspace, request)
    try:
        validate_mapping_selection(workspace.mdl, request.mapping_selection)
    except MappingSelectionError as exc:
        raise CompilationError(str(exc)) from exc
    try:
        target_descriptor = get_codegen_target(request.target).extension_descriptor()
        validate_extension_admission(target_descriptor, emit_workspace.mdl, plan_version=PLAN_V1_SCHEMA)
        capability_losses = advisory_capability_losses(target_descriptor, emit_workspace.mdl)
    except ExtensionDescriptorError as exc:
        raise CompilationError(str(exc)) from exc

    existing_registry_ids = read_lock_file(request.registry_ids_path)
    try:
        registry_ids = allocate_registry_ids(
            workspace.mdl,
            existing_registry_ids,
            allow_orphaned=request.allow_orphaned_registry_ids,
        )
    except ValueError as exc:
        raise CompilationError(str(exc)) from exc
    write_lock_file(request.registry_ids_path, registry_ids)

    existing_enum_numbers = read_enum_numbers_lock_file(request.enum_numbers_path)
    try:
        enum_numbers = allocate_enum_numbers(workspace.mdl, existing_enum_numbers)
    except EnumNumberConflictError as exc:
        raise CompilationError(str(exc)) from exc
    write_enum_numbers_lock_file(request.enum_numbers_path, enum_numbers)

    protobuf_numbers: dict[str, ProtobufFieldAllocation] = {}
    if request.target in ("protobuf", "grpc"):
        # Scoped to the targets that actually consume durable field numbers:
        # a workspace's field-removal history only needs `reserved protobuf {}`
        # evidence when something reads the ledger, never for an unrelated
        # target like json-schema or typescript (T21, D5).
        existing_protobuf_numbers = read_protobuf_numbers_lock_file(request.protobuf_numbers_path)
        try:
            protobuf_numbers = allocate_protobuf_field_numbers(workspace.mdl, existing_protobuf_numbers)
        except (ProtobufFieldNumberConflictError, MissingFieldNumberEvidenceError) as exc:
            raise CompilationError(str(exc)) from exc
        write_protobuf_numbers_lock_file(request.protobuf_numbers_path, protobuf_numbers)

    try:
        registry = get_registry(request.registry_path)
    except ValueError as exc:
        raise CompilationError(str(exc)) from exc
    if request.registry_path.startswith("oci://"):
        built_registry_path = build_registry(
            workspace,
            registry_work_dir,
            registry_ids=registry_ids,
        )
    else:
        local_registry_path = Path(request.registry_path)
        built_registry_path = build_registry(
            workspace,
            local_registry_path.parent,
            registry_ids=registry_ids,
        )
    registry.push(built_registry_path)

    events = [CompilationEvent("ok", f"wrote {request.registry_path}")]
    events.extend(CompilationEvent("warning", loss) for loss in capability_losses)
    written_paths = [request.registry_ids_path, request.enum_numbers_path]
    if request.target in ("protobuf", "grpc"):
        written_paths.append(request.protobuf_numbers_path)
    if not request.registry_path.startswith("oci://"):
        written_paths.append(Path(request.registry_path))

    plan_paths = write_plans(workspace, plans_dir, schema=PLAN_V1_SCHEMA)
    written_paths.extend(Path(path).resolve() for path in plan_paths)
    events.extend(CompilationEvent("ok", f"wrote {path}", path=Path(path)) for path in plan_paths)

    output = request.out_dir or default_output_dir(request.target)
    output.mkdir(parents=True, exist_ok=True)
    try:
        artifacts = _emit_target(
            emit_workspace,
            request.target,
            output,
            registry_ids,
            descriptor_set=request.descriptor_set,
            enum_numbers=enum_numbers,
            protobuf_numbers=protobuf_numbers,
            overlay=overlay,
            rust_temporal=_configured_rust_temporal(request, workspace_root),
            rust_temporal_wire=_configured_rust_temporal_wire(request, workspace_root),
            typescript_legacy_numbers=load_config(workspace_root).typescript_legacy_numbers(),
        )
    except ValueError as exc:
        raise CompilationError(str(exc)) from exc
    if request.package is not None:
        artifacts = [a for a in artifacts if _artifact_belongs_to_package(a, output, request.package)]
    for artifact in artifacts:
        _write_artifact(artifact)
        path = Path(artifact.path)
        written_paths.append(path)
        events.extend(CompilationEvent("warning", warning) for warning in artifact.warnings)
        events.append(
            CompilationEvent(
                "ok",
                str(artifact.path),
                path=path,
                content_hash=artifact.content_hash,
            )
        )
    manifest_path = output / MANIFEST_NAME
    manifest = build_artifact_manifest(
        workspace,
        tuple(artifacts),
        target=request.target,
        workspace_root=_workspace_root(request.source),
        registry_lock=registry_lock,
        output_root=output,
        extension_pins=extension_pins,
        overlay_path=overlay_path,
    )
    write_artifact_manifest(manifest_path, manifest)
    written_paths.append(manifest_path)
    events.append(CompilationEvent("ok", str(manifest_path), path=manifest_path))
    if request.usage_manifest:
        usage_manifest_path = output / USAGE_MANIFEST_NAME
        write_usage_manifest(
            usage_manifest_path,
            build_usage_manifest(emit_workspace, artifact_manifests=(manifest,)),
        )
        written_paths.append(usage_manifest_path)
        events.append(CompilationEvent("ok", str(usage_manifest_path), path=usage_manifest_path))
    if not artifacts:
        events.append(CompilationEvent("warning", "No artifacts generated."))

    return _CompilationRunResult(
        direct=DirectCompilationResult(
            written_paths=tuple(sorted(set(written_paths))),
            events=tuple(events),
        ),
        artifacts=tuple(artifacts),
    )


def _validate_package_request(workspace: Workspace, request: CompilationRequest) -> None:
    if request.package is None:
        return
    if request.target != "rust":
        raise CompilationError(
            f"--package is only supported for --target rust (got '{request.target}'); "
            "other targets don't yet emit a package-scoped output layout."
        )
    known_packages = {
        pkg.name for pkg in (workspace.mdl.workspace.packages if workspace.mdl.workspace is not None else [])
    }
    if request.package not in known_packages:
        available = ", ".join(sorted(known_packages)) if known_packages else "(no package {} blocks configured)"
        raise CompilationError(f"Unknown --package value '{request.package}'. Available packages: {available}")


def _artifact_belongs_to_package(artifact: EmittedArtifact, output: Path, package: str) -> bool:
    try:
        relative = Path(artifact.path).relative_to(output)
    except ValueError:
        return False
    return relative.parts[:1] == (package,)


def _reject_unsupported_enum_projection_fields(workspace: Workspace, target: str) -> None:
    """Fail before target emission when a target lacks projection-field support."""
    diagnostics: list[Diagnostic] = []

    def visit(field_type: FieldType, domain_name: str, owner: str) -> None:
        current_domain = next((domain for domain in workspace.mdl.domains if domain.name == domain_name), None)
        if isinstance(field_type, NamedType) and not (
            current_domain is not None and field_type.name in current_domain.models
        ):
            try:
                resolved = resolve_named_declaration(
                    workspace.mdl, domain_name, field_type.name, include_enum_projections=True
                )
                _declaring_domain = resolved.domain_name
                declaration = cast(EnumProjectionDecl | SemanticTypeDecl, resolved.declaration)
            except LookupError:
                return
            if isinstance(declaration, EnumProjectionDecl):
                if target in _ENUM_PROJECTION_FIELD_SUPPORTED_TARGETS:
                    return
                diagnostics.append(
                    Diagnostic(
                        code="EMIT007",
                        message=(
                            f"{owner}: target '{target}' does not support enum-projection-typed fields "
                            f"('{_declaring_domain}.{declaration.name}@{declaration.version}')"
                        ),
                        severity="error",
                        path="<workspace>",
                    )
                )
                return
        elif isinstance(field_type, EnumRefType):
            try:
                resolved = resolve_named_declaration(
                    workspace.mdl,
                    domain_name,
                    field_type.name,
                    exact_version=field_type.version,
                    include_enum_projections=True,
                )
                _declaring_domain = resolved.domain_name
                declaration = cast(EnumProjectionDecl | SemanticTypeDecl, resolved.declaration)
            except LookupError:
                return
            if isinstance(declaration, EnumProjectionDecl):
                if target in _ENUM_PROJECTION_FIELD_SUPPORTED_TARGETS:
                    declaring_domain = next(
                        domain for domain in workspace.mdl.domains if domain.name == _declaring_domain
                    )
                    latest_versions = [
                        projection
                        for projection in declaring_domain.enum_projections
                        if projection.name == declaration.name
                    ]
                    latest_version = max((projection.version for projection in latest_versions), default=None)
                    if latest_version is None or field_type.version == latest_version:
                        return
                    message = (
                        f"{owner}: target '{target}' does not support non-latest enum projection references "
                        f"('{_declaring_domain}.{declaration.name}@{field_type.version}'; latest is "
                        f"@{latest_version})"
                    )
                else:
                    message = (
                        f"{owner}: target '{target}' does not support enum-projection-typed fields "
                        f"('{_declaring_domain}.{declaration.name}@{declaration.version}')"
                    )
                diagnostics.append(
                    Diagnostic(
                        code="EMIT007",
                        message=message,
                        severity="error",
                        path="<workspace>",
                    )
                )
                return
        elif isinstance(field_type, ArrayType):
            visit(field_type.item, domain_name, owner)
        elif isinstance(field_type, MapType):
            visit(field_type.key, domain_name, owner)
            visit(field_type.value, domain_name, owner)
        elif isinstance(field_type, ObjectType):
            for nested in field_type.fields:
                visit(nested.type, domain_name, f"{owner}.{nested.name}")
        elif isinstance(field_type, UnionType):
            for variant in field_type.variants:
                visit(variant.type, domain_name, f"{owner}.{variant.tag}")

    for domain in workspace.mdl.domains:
        for model_name, versions in domain.models.items():
            for version in versions:
                for field in version.fields:
                    visit(field.type, domain.name, f"{domain.name}.{model_name}@{version.version}.{field.name}")
    if diagnostics:
        raise CompilationDiagnosticsError(tuple(diagnostics), origin="workspace")


def _scope_workspace(workspace: Workspace, request: CompilationRequest) -> Workspace:
    if not request.domains:
        return workspace

    known_domains = {domain.name for domain in workspace.mdl.domains}
    unknown_domains = sorted(set(request.domains) - known_domains)
    if unknown_domains:
        raise CompilationError(
            f"Unknown --domain value(s): {', '.join(unknown_domains)}. "
            f"Available domains: {', '.join(sorted(known_domains))}"
        )
    requested = set(request.domains)
    violations = _find_domain_scope_violations(
        workspace.mdl,
        requested,
        resolve_semantics=request.target in ("protobuf", "grpc"),
    )
    if violations:
        raise CompilationError(
            "Cannot scope compilation with --domain: the requested domain(s) have "
            "dependencies outside the requested set:\n"
            + "\n".join(f"  - {violation}" for violation in violations)
            + "\nAdd the missing domain(s) to --domain, or narrow the requested set."
        )
    scoped_domains = [domain for domain in workspace.mdl.domains if domain.name in request.domains]
    return dataclasses.replace(
        workspace,
        mdl=workspace.mdl.model_copy(update={"domains": scoped_domains}),
    )


def _emit_target(
    workspace: Workspace,
    target: str,
    output: Path,
    registry_ids: dict[str, int],
    *,
    descriptor_set: bool,
    enum_numbers: dict[str, EnumNumberAllocation] | None = None,
    protobuf_numbers: dict[str, ProtobufFieldAllocation] | None = None,
    overlay: OverlayDocument | None = None,
    rust_temporal: str | None = None,
    rust_temporal_wire: str | None = None,
    typescript_legacy_numbers: bool = False,
) -> list[EmittedArtifact]:
    try:
        artifacts = emit_target(
            target,
            workspace,
            output,
            registry_ids=registry_ids,
            enum_numbers=enum_numbers,
            protobuf_numbers=protobuf_numbers,
            overlay=overlay,
            rust_temporal=rust_temporal,
            rust_temporal_wire=rust_temporal_wire,
            typescript_legacy_numbers=typescript_legacy_numbers,
        )
    except KeyError as exc:
        raise CompilationError(f"Unknown compilation target: {target}") from exc
    if target == "protobuf" and descriptor_set:
        try:
            return _emit_protobuf_with_descriptors(artifacts, output)
        except DescriptorGenerationError as exc:
            raise CompilationError(str(exc)) from exc
    if target == "grpc" and descriptor_set:
        try:
            return _emit_grpc_with_descriptors(artifacts, output)
        except DescriptorGenerationError as exc:
            raise CompilationError(str(exc)) from exc
    return artifacts


def _collect_named_type_names(field_type: FieldType, result: set[str]) -> None:
    if isinstance(field_type, (NamedType, EnumRefType)):
        result.add(field_type.name)
    elif isinstance(field_type, ArrayType):
        _collect_named_type_names(field_type.item, result)
    elif isinstance(field_type, MapType):
        _collect_named_type_names(field_type.key, result)
        _collect_named_type_names(field_type.value, result)
    elif isinstance(field_type, ObjectType):
        for field in field_type.fields:
            _collect_named_type_names(field.type, result)
    elif isinstance(field_type, UnionType):
        for variant in field_type.variants:
            _collect_named_type_names(variant.type, result)


def _domain_defining(mdl: MdlFile, name: str) -> str | None:
    if "." in name:
        qualified_domain, qualified_name = name.split(".", 1)
        for domain in mdl.domains:
            if domain.name == qualified_domain and (
                qualified_name in domain.models
                or any(projection.name == qualified_name for projection in domain.enum_projections)
            ):
                return domain.name
    for domain in mdl.domains:
        if name in domain.models:
            return domain.name
        if any(projection.name == name for projection in domain.enum_projections):
            return domain.name
        if any(declaration.name == name for declaration in domain.semantic_types):
            return domain.name
    return None


def _semantic_domains_defining(mdl: MdlFile, name: str) -> tuple[str, ...]:
    return tuple(
        sorted(
            domain.name
            for domain in mdl.domains
            if any(declaration.name == name for declaration in domain.semantic_types)
            or any(projection.name == name for projection in domain.enum_projections)
        )
    )


def _find_domain_scope_violations(
    mdl: MdlFile,
    requested: set[str],
    *,
    resolve_semantics: bool = False,
) -> list[str]:
    violations: list[str] = []
    for domain in mdl.domains:
        if domain.name not in requested:
            continue
        for model_name, versions in domain.models.items():
            for version in versions:
                for field in version.fields:
                    names: set[str] = set()
                    _collect_named_type_names(field.type, names)
                    for name in names:
                        semantic_domains = _semantic_domains_defining(mdl, name) if resolve_semantics else ()
                        if len(semantic_domains) > 1:
                            candidates = ", ".join(f"{target_domain}.{name}" for target_domain in semantic_domains)
                            violations.append(
                                f"{domain.name}.{model_name}@{version.version} field '{field.name}' "
                                f"references ambiguous type '{name}'; candidates: {candidates}"
                            )
                            continue
                        target_domain = semantic_domains[0] if semantic_domains else _domain_defining(mdl, name)
                        if (
                            target_domain is not None
                            and target_domain != domain.name
                            and target_domain not in requested
                        ):
                            violations.append(
                                f"{domain.name}.{model_name}@{version.version} field '{field.name}' "
                                f"references type '{name}' defined in domain '{target_domain}', "
                                "which is excluded by --domain"
                            )
        for projection_name, projection_versions in domain.projections.items():
            for projection_version in projection_versions:
                referenced_models = [
                    projection_version.source.model,
                    *(join.model for join in projection_version.joins),
                ]
                for referenced_model in referenced_models:
                    try:
                        source_domain, _ = referenced_model.rsplit(".", 1)
                    except ValueError:
                        continue
                    if source_domain != domain.name and source_domain not in requested:
                        violations.append(
                            f"{domain.name}.{projection_name}@{projection_version.version} references "
                            f"'{referenced_model}' in domain '{source_domain}', which is excluded by --domain"
                        )
    return violations


def _write_artifact(artifact: EmittedArtifact) -> None:
    path = Path(artifact.path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(artifact.content, bytes):
        path.write_bytes(artifact.content)
    elif isinstance(artifact.content, dict):
        path.write_bytes((json.dumps(artifact.content, indent=2, ensure_ascii=False) + "\n").encode("utf-8"))
    else:
        path.write_bytes(artifact.content.encode("utf-8"))


def _emit_protobuf_with_descriptors(
    artifacts: list[EmittedArtifact],
    output: Path,
) -> list[EmittedArtifact]:
    for artifact in artifacts:
        if artifact.path.name != "schema-manifest.json":
            _write_artifact(artifact)

    result: list[EmittedArtifact] = []
    for artifact in artifacts:
        if artifact.path.name != "schema-manifest.json":
            result.append(artifact)
            continue
        assert isinstance(artifact.content, str)
        schema = json.loads(artifact.content)["schemas"][0]
        ref = str(schema["ref"])
        proto_path = Path(artifact.path.parent / (artifact.path.parent.name + ".proto"))
        descriptor_path = Path(artifact.path.parent / (artifact.path.parent.name + ".descriptor.pb"))
        descriptor_bytes = compile_descriptor_set(
            proto_root=output,
            proto_files=[proto_path],
            out_path=descriptor_path,
            target_ref=ref,
        )
        descriptor_artifact = EmittedArtifact(
            target=artifact.target,
            ref=artifact.ref,
            artifact_id=f"{artifact.artifact_id}.descriptor",
            path=descriptor_path,
            content=descriptor_bytes,
            content_hash=compute_content_hash(descriptor_bytes),
        )
        manifest_content = _with_schema_descriptor_metadata(
            artifact.content,
            descriptor_path=descriptor_path,
            descriptor_hash=descriptor_artifact.content_hash,
        )
        manifest_artifact = EmittedArtifact(
            target=artifact.target,
            ref=artifact.ref,
            artifact_id=artifact.artifact_id,
            path=artifact.path,
            content=manifest_content,
            content_hash=compute_content_hash(manifest_content),
            warnings=artifact.warnings,
        )
        result.extend([descriptor_artifact, manifest_artifact])
    return result


def _with_schema_descriptor_metadata(
    manifest_content: str,
    *,
    descriptor_path: Path,
    descriptor_hash: str,
) -> str:
    manifest = json.loads(manifest_content)
    schema = manifest["schemas"][0]
    schema["descriptor"] = {
        "path": descriptor_path.name,
        "content_hash": descriptor_hash,
        "include_imports": True,
    }
    return json.dumps(manifest, indent=2, ensure_ascii=False) + "\n"


def _emit_grpc_with_descriptors(
    artifacts: list[EmittedArtifact],
    output: Path,
) -> list[EmittedArtifact]:
    for artifact in artifacts:
        if artifact.path.name != "service-manifest.json":
            _write_artifact(artifact)

    result: list[EmittedArtifact] = []
    for artifact in artifacts:
        if artifact.path.name != "service-manifest.json":
            result.append(artifact)
            continue
        assert isinstance(artifact.content, str)
        manifest = json.loads(artifact.content)
        ref = str(manifest["ref"])
        service_proto = Path(artifact.path.parent / str(manifest["service_proto"]))
        payload_proto = Path(artifact.path.parent / (artifact.path.parent.name + ".proto"))
        descriptor_path = Path(artifact.path.parent / (artifact.path.parent.name + ".grpc.descriptor.pb"))
        proto_files = [service_proto]
        if payload_proto.exists():
            proto_files.append(payload_proto)
        descriptor_bytes = compile_descriptor_set(
            proto_root=output,
            proto_files=proto_files,
            out_path=descriptor_path,
            target_ref=ref,
        )
        descriptor_artifact = EmittedArtifact(
            target=artifact.target,
            ref=artifact.ref,
            artifact_id=f"{artifact.artifact_id}.descriptor",
            path=descriptor_path,
            content=descriptor_bytes,
            content_hash=compute_content_hash(descriptor_bytes),
        )
        manifest_content = _with_service_descriptor_metadata(
            artifact.content,
            descriptor_path=descriptor_path,
            descriptor_hash=descriptor_artifact.content_hash,
        )
        manifest_artifact = EmittedArtifact(
            target=artifact.target,
            ref=artifact.ref,
            artifact_id=artifact.artifact_id,
            path=artifact.path,
            content=manifest_content,
            content_hash=compute_content_hash(manifest_content),
            warnings=artifact.warnings,
        )
        result.extend([descriptor_artifact, manifest_artifact])
    return result


def _with_service_descriptor_metadata(
    manifest_content: str,
    *,
    descriptor_path: Path,
    descriptor_hash: str,
) -> str:
    manifest = json.loads(manifest_content)
    manifest["descriptor"] = {
        "path": descriptor_path.name,
        "content_hash": descriptor_hash,
        "include_imports": True,
    }
    return json.dumps(manifest, indent=2, ensure_ascii=False) + "\n"
