from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from modelable.extensions import ExtensionDescriptor, modelable_version
from modelable.planner.protocol import PLAN_SCHEMA, PLAN_V1_SCHEMA, PlanProtocolError, validate_plan

if TYPE_CHECKING:
    from modelable.compiler.workspace import Workspace
    from modelable.emitters.base import EmittedArtifact
    from modelable.planner.protocol import PlanDocument

TargetStatus = Literal["implemented", "deferred"]
TargetKind = Literal["artifact", "language"]
TargetEmitter = Callable[..., list["EmittedArtifact"]]
PlanEmitter = Callable[..., "EmittedArtifact"]


@dataclass(frozen=True)
class CodegenTarget:
    name: str
    description: str
    status: TargetStatus
    kind: TargetKind
    default_out_dir: Path | None = None
    supports_compat_check: bool = False
    capabilities: tuple[str, ...] = ("enums", "maps", "records", "semantic-types")
    media_type: str = "text/plain"

    def extension_descriptor(self) -> ExtensionDescriptor:
        return ExtensionDescriptor(
            protocol="modelable.extension/v1",
            id=f"modelable.target.{self.name}",
            version=modelable_version(),
            accepted_plan_versions=(PLAN_SCHEMA, PLAN_V1_SCHEMA),
            capabilities=self.capabilities,
            # Always None since 3.0 (M07, D2): a built-in target has no
            # configuration a consumer may supply. The overlay schemas it used
            # to advertise describe a form the compiler now rejects; they remain
            # on disk only so `overlays.load_overlay` can validate one for
            # `modelable migrate`.
            configuration_schema=None,
            output_kinds=(self.kind,),
            compatibility_support=self.supports_compat_check,
        )


CODEGEN_TARGETS: tuple[CodegenTarget, ...] = (
    CodegenTarget(
        name="json-schema",
        description="JSON Schema 2020-12 artifacts with x-modelable extensions",
        status="implemented",
        kind="artifact",
        default_out_dir=Path("./dist/jsonschema"),
        supports_compat_check=True,
        capabilities=(
            "composite-keys",
            "constraints",
            "enum-projections",
            "enums",
            "maps",
            "records",
            "semantic-types",
            "unions",
        ),
    ),
    CodegenTarget(
        name="markdown",
        description="Markdown documentation with field and lineage tables",
        status="implemented",
        kind="artifact",
        default_out_dir=Path("./dist/docs"),
        capabilities=("composite-keys", "enums", "maps", "records", "semantic-types"),
    ),
    CodegenTarget(
        name="typescript",
        description="Native TypeScript interfaces emitted from the normalized graph",
        status="implemented",
        kind="language",
        default_out_dir=Path("./dist/types"),
        capabilities=("enum-projections", "enums", "maps", "records", "semantic-types"),
    ),
    CodegenTarget(
        name="csharp",
        description="Native C# records emitted from the normalized graph",
        status="implemented",
        kind="language",
        default_out_dir=Path("./dist/csharp"),
        capabilities=("enum-projections", "enums", "maps", "records", "semantic-types"),
    ),
    CodegenTarget(
        name="java",
        description="Native Java records emitted from the normalized graph",
        status="implemented",
        kind="language",
        default_out_dir=Path("./dist/java"),
        capabilities=("enum-projections", "enums", "maps", "records", "semantic-types"),
    ),
    CodegenTarget(
        name="python",
        description="Native Python dataclasses emitted from the normalized graph",
        status="implemented",
        kind="language",
        default_out_dir=Path("./dist/python"),
        capabilities=("enum-projections", "enums", "maps", "records", "semantic-types"),
    ),
    CodegenTarget(
        name="rust",
        description="Native Rust structs emitted from the normalized graph",
        status="implemented",
        kind="language",
        default_out_dir=Path("./dist/rust"),
        capabilities=("enum-projections", "enums", "maps", "records", "semantic-types", "unions"),
    ),
    CodegenTarget(
        name="go",
        description="Native Go structs emitted from the normalized graph",
        status="implemented",
        kind="language",
        default_out_dir=Path("./dist/go"),
        capabilities=("enum-projections", "enums", "maps", "records", "semantic-types"),
    ),
    CodegenTarget(
        name="sql-postgres",
        description="PostgreSQL CREATE TABLE DDL for projections",
        status="implemented",
        kind="artifact",
        default_out_dir=Path("./dist/sql/postgres"),
        supports_compat_check=True,
        capabilities=("composite-keys", "enums", "maps", "records", "semantic-types"),
    ),
    CodegenTarget(
        name="sql-clickhouse",
        description="ClickHouse CREATE TABLE DDL for projections",
        status="implemented",
        kind="artifact",
        default_out_dir=Path("./dist/sql/clickhouse"),
        supports_compat_check=True,
        capabilities=("composite-keys", "enums", "maps", "records", "semantic-types"),
    ),
    CodegenTarget(
        name="dbt-yaml",
        description="dbt schema.yml fragments for models and projections",
        status="implemented",
        kind="artifact",
        default_out_dir=Path("./dist/dbt"),
        media_type="application/yaml",
    ),
    CodegenTarget(
        name="openmetadata",
        description="OpenMetadata ingestion format for domains, lineage, and classification",
        status="implemented",
        kind="artifact",
        default_out_dir=Path("./dist/openmetadata"),
        capabilities=("composite-keys", "enums", "maps", "records", "semantic-types"),
        media_type="application/json",
    ),
    CodegenTarget(
        name="openlineage",
        description="OpenLineage design-time run events with dataset schema and column lineage facets",
        status="implemented",
        kind="artifact",
        default_out_dir=Path("./dist/openlineage"),
        media_type="application/json",
    ),
    CodegenTarget(
        name="odcs",
        description="Open Data Contract Standard YAML documents for models and projections",
        status="implemented",
        kind="artifact",
        default_out_dir=Path("./dist/odcs"),
        supports_compat_check=True,
        capabilities=("composite-keys", "enums", "maps", "records", "semantic-types"),
        media_type="application/yaml",
    ),
    CodegenTarget(
        name="protobuf",
        description="Protocol Buffers schema artifacts and Modelable schema manifest",
        status="implemented",
        kind="artifact",
        default_out_dir=Path("./dist/protobuf"),
        supports_compat_check=True,
        capabilities=("composite-keys", "enums", "maps", "records", "semantic-types"),
        media_type="text/x-protobuf",
    ),
    CodegenTarget(
        name="grpc",
        description="Scalable gRPC service profile over generated Protocol Buffers schemas",
        status="implemented",
        kind="artifact",
        default_out_dir=Path("./dist/grpc"),
        supports_compat_check=True,
        capabilities=("composite-keys", "enums", "maps", "records", "semantic-types"),
        media_type="text/x-protobuf",
    ),
    CodegenTarget(
        name="openapi",
        description="OpenAPI 3.1 component schemas generated from API-facing projections",
        status="implemented",
        kind="artifact",
        default_out_dir=Path("./dist/openapi"),
        supports_compat_check=True,
        capabilities=(
            "composite-keys",
            "constraints",
            "enum-projections",
            "enums",
            "maps",
            "records",
            "semantic-types",
            "unions",
        ),
        media_type="application/json",
    ),
    CodegenTarget(
        name="avro",
        description="Avro record schemas for models and event projections",
        status="implemented",
        kind="artifact",
        default_out_dir=Path("./dist/avro"),
        supports_compat_check=True,
        media_type="application/json",
    ),
    CodegenTarget(
        name="registry",
        description="Deterministic registry of generated contract versions and signatures",
        status="implemented",
        kind="artifact",
        default_out_dir=Path("./dist/registry"),
        media_type="application/json",
    ),
    CodegenTarget(
        name="event-sink",
        description="Adapter-neutral change-event and transactional outbox contract",
        status="implemented",
        kind="artifact",
        default_out_dir=Path("./dist/event-sink"),
        media_type="application/json",
    ),
)

_TARGET_MEDIA_TYPES: dict[str, str] = {
    "json-schema": "application/schema+json",
    "markdown": "text/markdown",
    "typescript": "application/typescript",
    "csharp": "text/x-csharp",
    "java": "text/x-java-source",
    "python": "text/x-python",
    "rust": "text/x-rust",
    "go": "text/x-go",
    "sql-postgres": "application/sql",
    "sql-clickhouse": "application/sql",
}

_CUSTOM_TARGETS: dict[str, CodegenTarget] = {}
_CUSTOM_EMITTERS: dict[str, TargetEmitter] = {}
_CUSTOM_PLAN_EMITTERS: dict[str, PlanEmitter] = {}


def register_codegen_target(
    target: CodegenTarget,
    emitter: TargetEmitter,
    *,
    media_type: str | None = None,
) -> None:
    """Register a dynamic codegen target plugin and its emitter callable."""
    stored = replace(target, media_type=media_type) if media_type is not None else target
    _CUSTOM_TARGETS[stored.name] = stored
    _CUSTOM_EMITTERS[stored.name] = emitter


def register_plan_target(
    target: CodegenTarget,
    emitter: PlanEmitter,
    *,
    media_type: str | None = None,
) -> None:
    """Register a dynamic Plan-IR emitter plugin callable taking ``(plan, out_dir, **kwargs)``."""
    stored = replace(target, media_type=media_type) if media_type is not None else target
    _CUSTOM_TARGETS[stored.name] = stored
    _CUSTOM_PLAN_EMITTERS[stored.name] = emitter


def unregister_codegen_target(name: str) -> None:
    """Remove a previously registered dynamic codegen or Plan-IR target."""
    _CUSTOM_TARGETS.pop(name, None)
    _CUSTOM_EMITTERS.pop(name, None)
    _CUSTOM_PLAN_EMITTERS.pop(name, None)


def resolve_target_name(name: str) -> str:
    """Normalize browser/CLI target aliases to the canonical target name."""
    return "json-schema" if name == "jsonSchema" else name


def media_type_for_target(name: str) -> str:
    canonical = resolve_target_name(name)
    if canonical in _CUSTOM_TARGETS:
        return _CUSTOM_TARGETS[canonical].media_type
    if canonical in _TARGET_MEDIA_TYPES:
        return _TARGET_MEDIA_TYPES[canonical]
    return get_codegen_target(canonical).media_type


def _confine_artifact(artifact: EmittedArtifact, out_dir: Path) -> EmittedArtifact:
    out_resolved = out_dir.resolve(strict=False)
    art_resolved = Path(artifact.path).resolve(strict=False)
    if art_resolved == out_resolved or not art_resolved.is_relative_to(out_resolved):
        raise ValueError(f"emitted artifact path escapes output directory {out_dir!s}: {artifact.path!s}")
    return artifact


def _confine_artifacts(artifacts: list[EmittedArtifact], out_dir: Path) -> list[EmittedArtifact]:
    for artifact in artifacts:
        _confine_artifact(artifact, out_dir)
    return artifacts


def emit_target(
    name: str,
    workspace: Workspace,
    out_dir: Path,
    **kwargs: Any,
) -> list[EmittedArtifact]:
    """Emit artifacts for any built-in or registered plugin target through one unified dispatch."""
    canonical = resolve_target_name(name)
    custom = _CUSTOM_EMITTERS.get(canonical)
    if custom is not None:
        return _confine_artifacts(custom(workspace, out_dir, **kwargs), out_dir)

    registry_ids: dict[str, int] | None = kwargs.get("registry_ids")
    enum_numbers: Any = kwargs.get("enum_numbers")
    protobuf_numbers: Any = kwargs.get("protobuf_numbers")
    overlay: Any = kwargs.get("overlay")
    rust_temporal: str | None = kwargs.get("rust_temporal")
    rust_temporal_wire: str | None = kwargs.get("rust_temporal_wire")
    typescript_legacy_numbers: bool = bool(kwargs.get("typescript_legacy_numbers", False))

    if canonical == "json-schema":
        from modelable.emitters.json_schema import emit_json_schema

        return _confine_artifacts(emit_json_schema(workspace, out_dir), out_dir)
    if canonical == "markdown":
        from modelable.emitters.markdown import emit_markdown

        return _confine_artifacts(emit_markdown(workspace, out_dir), out_dir)
    if canonical == "typescript":
        from modelable.emitters.typescript import emit_typescript

        return _confine_artifacts(
            emit_typescript(workspace, out_dir, legacy_numeric_json=True if typescript_legacy_numbers else None),
            out_dir,
        )
    if canonical == "csharp":
        from modelable.emitters.csharp import emit_csharp

        return _confine_artifacts(emit_csharp(workspace, out_dir), out_dir)
    if canonical == "java":
        from modelable.emitters.java import emit_java

        return _confine_artifacts(emit_java(workspace, out_dir), out_dir)
    if canonical == "python":
        from modelable.emitters.python import emit_python

        return _confine_artifacts(emit_python(workspace, out_dir), out_dir)
    if canonical == "rust":
        from modelable.emitters.rust import emit_rust

        return _confine_artifacts(
            emit_rust(
                workspace,
                out_dir,
                registry_ids=registry_ids,
                enum_numbers=enum_numbers,
                temporal=rust_temporal,
                temporal_wire=rust_temporal_wire,
            ),
            out_dir,
        )
    if canonical == "go":
        from modelable.emitters.go import emit_go

        return _confine_artifacts(emit_go(workspace, out_dir), out_dir)
    if canonical == "dbt-yaml":
        from modelable.emitters.dbt_yaml import emit_dbt_yaml

        return _confine_artifacts(emit_dbt_yaml(workspace, out_dir), out_dir)
    if canonical == "openmetadata":
        from modelable.emitters.openmetadata import emit_openmetadata

        return _confine_artifacts(emit_openmetadata(workspace, out_dir), out_dir)
    if canonical == "openlineage":
        from modelable.emitters.openlineage import emit_openlineage

        return _confine_artifacts(emit_openlineage(workspace, out_dir), out_dir)
    if canonical == "odcs":
        from modelable.emitters.odcs import emit_odcs

        return _confine_artifacts(emit_odcs(workspace, out_dir), out_dir)
    if canonical == "openapi":
        from modelable.emitters.openapi import emit_openapi

        return _confine_artifacts(emit_openapi(workspace, out_dir), out_dir)
    if canonical == "registry":
        from modelable.emitters.registry_manifest import emit_registry_manifest

        return _confine_artifacts(emit_registry_manifest(workspace, out_dir, registry_ids=registry_ids), out_dir)
    if canonical == "event-sink":
        from modelable.emitters.event_sink import emit_event_sink

        return _confine_artifacts(emit_event_sink(workspace, out_dir), out_dir)
    if canonical == "avro":
        from modelable.emitters.avro import emit_avro

        return _confine_artifacts(emit_avro(workspace, out_dir), out_dir)
    if canonical == "protobuf":
        from modelable.emitters.protobuf import emit_protobuf

        return _confine_artifacts(
            emit_protobuf(
                workspace,
                out_dir,
                registry_ids=registry_ids,
                enum_numbers=enum_numbers,
                protobuf_numbers=protobuf_numbers,
            ),
            out_dir,
        )
    if canonical == "grpc":
        from modelable.emitters.grpc import emit_grpc

        return _confine_artifacts(
            emit_grpc(
                workspace,
                out_dir,
                registry_ids=registry_ids,
                enum_numbers=enum_numbers,
                protobuf_numbers=protobuf_numbers,
            ),
            out_dir,
        )
    if canonical in ("sql-postgres", "sql-clickhouse"):
        from modelable.emitters.sql import emit_sql

        return _confine_artifacts(emit_sql(workspace, out_dir, canonical.removeprefix("sql-"), overlay), out_dir)
    raise KeyError(name)


def emit_plan_target(
    name: str,
    plan: PlanDocument,
    out_dir: Path,
    **kwargs: Any,
) -> EmittedArtifact:
    """Emit a single projection artifact directly from a ``PlanDocument`` (no workspace/AST needed)."""
    canonical = resolve_target_name(name)
    custom_plan = _CUSTOM_PLAN_EMITTERS.get(canonical)
    if custom_plan is not None:
        # Every built-in plan emitter validates its own input as its first
        # step; a registered (third-party) plan target has no such
        # guarantee, so an incompatible or malformed document must fail
        # here, before the extension ever runs, rather than reaching
        # arbitrary extension code unvalidated (T26, D8).
        try:
            validated_plan = validate_plan(plan)
        except PlanProtocolError as error:
            raise ValueError(f"plan target {canonical!r} rejected an invalid plan document: {error}") from error
        return _confine_artifact(custom_plan(validated_plan, out_dir, **kwargs), out_dir)

    from modelable.emitters.base import EmittedArtifact, artifact_id, compute_content_hash

    if canonical == "json-schema":
        from modelable.emitters.json_schema_plan import emit_json_schema_plan

        return _confine_artifact(emit_json_schema_plan(plan, out_dir), out_dir)
    if canonical == "markdown":
        from modelable.emitters.markdown_plan import emit_markdown_projection_plan

        return _confine_artifact(emit_markdown_projection_plan(plan, out_dir), out_dir)
    if canonical == "typescript":
        from modelable.emitters.typescript_plan import emit_typescript_projection_plan

        return _confine_artifact(
            emit_typescript_projection_plan(
                plan,
                out_dir,
                legacy_numeric_json=bool(kwargs.get("typescript_legacy_numbers", False)),
            ),
            out_dir,
        )
    if canonical == "csharp":
        from modelable.emitters.csharp_plan import emit_csharp_projection_plan

        return _confine_artifact(emit_csharp_projection_plan(plan, out_dir), out_dir)
    if canonical == "java":
        from modelable.emitters.java_plan import emit_java_projection_plan

        return _confine_artifact(emit_java_projection_plan(plan, out_dir), out_dir)
    if canonical == "python":
        from modelable.emitters.python_plan import emit_python_projection_plan

        return _confine_artifact(emit_python_projection_plan(plan, out_dir), out_dir)
    if canonical == "rust":
        from modelable.emitters.rust_plan import emit_rust_projection_plan

        return _confine_artifact(emit_rust_projection_plan(plan, out_dir), out_dir)
    if canonical == "go":
        from modelable.emitters.go_plan import emit_go_projection_plan

        return _confine_artifact(emit_go_projection_plan(plan, out_dir), out_dir)
    if canonical == "dbt-yaml":
        from modelable.emitters.dbt_plan import emit_dbt_projection_plan

        return _confine_artifact(emit_dbt_projection_plan(plan, out_dir), out_dir)
    if canonical == "odcs":
        from modelable.emitters.odcs_plan import emit_odcs_projection_plan

        return _confine_artifact(emit_odcs_projection_plan(plan, out_dir), out_dir)
    if canonical == "openlineage":
        from modelable.emitters.openlineage_plan import emit_openlineage_plan

        return _confine_artifact(emit_openlineage_plan(plan, out_dir), out_dir)
    if canonical == "avro":
        from modelable.emitters.avro_plan import emit_avro_projection_plan

        return _confine_artifact(emit_avro_projection_plan(plan, out_dir), out_dir)
    if canonical == "protobuf":
        from modelable.emitters.protobuf_plan import emit_protobuf_projection_plan

        proto_artifact, _manifest_entry = emit_protobuf_projection_plan(plan, out_dir)
        return _confine_artifact(proto_artifact, out_dir)
    if canonical in ("sql-postgres", "sql-clickhouse"):
        from modelable.emitters.sql_plan import emit_sql_projection_plan

        return _confine_artifact(emit_sql_projection_plan(plan, out_dir, canonical.removeprefix("sql-")), out_dir)

    domain = str(plan["domain"])
    projection = str(plan["projection"])
    raw_version = plan["version"]
    version = raw_version if isinstance(raw_version, int) else int(str(raw_version))
    ref = f"{domain}.{projection}@{version}"
    aid = artifact_id(domain, projection, version)

    if canonical == "openapi":
        from modelable.emitters.openapi_plan import emit_openapi_projection_plan

        components: dict[str, dict[str, Any]] = {}
        schema_doc = emit_openapi_projection_plan(plan, None, components)
        return _confine_artifact(
            EmittedArtifact(
                target="openapi",
                ref=ref,
                artifact_id=aid,
                path=out_dir / f"{aid}.openapi.json",
                content=schema_doc,
                content_hash=compute_content_hash(schema_doc),
            ),
            out_dir,
        )
    if canonical == "openmetadata":
        from modelable.emitters.openmetadata_plan import emit_openmetadata_projection_plan

        asset, lineage = emit_openmetadata_projection_plan(plan)
        payload: dict[str, Any] = {"asset": asset, "lineage": lineage}
        return _confine_artifact(
            EmittedArtifact(
                target="openmetadata",
                ref=ref,
                artifact_id=aid,
                path=out_dir / f"{aid}.openmetadata.json",
                content=payload,
                content_hash=compute_content_hash(payload),
            ),
            out_dir,
        )
    raise KeyError(name)


def list_codegen_targets() -> list[CodegenTarget]:
    return [*CODEGEN_TARGETS, *_CUSTOM_TARGETS.values()]


def list_implemented_codegen_targets() -> list[CodegenTarget]:
    return [target for target in list_codegen_targets() if target.status == "implemented"]


def get_codegen_target(name: str) -> CodegenTarget:
    canonical = resolve_target_name(name)
    if canonical in _CUSTOM_TARGETS:
        return _CUSTOM_TARGETS[canonical]
    for target in CODEGEN_TARGETS:
        if target.name == canonical:
            return target
    raise KeyError(name)


def list_compat_checkable_targets() -> list[CodegenTarget]:
    return [target for target in list_codegen_targets() if target.supports_compat_check]
