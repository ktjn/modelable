from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass
from dataclasses import field as dc_field
from pathlib import Path
from typing import Any, cast

from modelable.compat.projection_fields import (
    resolve_projection_field_type_and_optionality,
    resolve_projection_field_wire,
)
from modelable.compiler.workspace import Workspace
from modelable.dependency_graph import resolve_projection_aliases
from modelable.emitters.base import EmittedArtifact, compute_content_hash
from modelable.emitters.diagnostics import (
    enum_member_collision,
    missing_metadata,
    storage_bound_field_case_default,
    type_loss,
)
from modelable.emitters.naming import find_identifier_collisions
from modelable.emitters.naming import pascalize_titlecase as _pascalize
from modelable.emitters.naming import snake_case as _snake_case
from modelable.emitters.package_graph import PackageGraph, build_package_graph
from modelable.emitters.rust_plan import emit_rust_projection_plan
from modelable.emitters.rust_temporal import (
    CANONICAL_TEXT_KINDS,
    CANONICAL_WIRE_PROFILE,
    TEMPORAL_BACKENDS,
    canonical_wire,
    crates_in,
    current_backend,
    requires_header,
    temporal_rust_type,
    use_backend,
)
from modelable.emitters.shapes import TypeShape, TypeShapeField, TypeShapeVariant
from modelable.parser.ir import (
    ArrayType,
    DecimalType,
    DirectMapping,
    DomainDef,
    EnumProjectionDecl,
    EnumRefType,
    EnumType,
    FieldDef,
    FieldType,
    FixedBinaryType,
    MapType,
    MdlFile,
    ModelVersion,
    NamedType,
    ObjectType,
    PackageConfig,
    PrimitiveType,
    ProjectionField,
    ProjectionVersion,
    SemanticTypeDecl,
    UnionType,
    WireTargetHint,
)
from modelable.planner.plans import build_plan_documents
from modelable.planner.protocol import PLAN_V1_SCHEMA, PlanDocument
from modelable.registry.enum_numbers import EnumNumberAllocation, resolve_projection_numbers
from modelable.registry.mapping_resolver import explain_target_mapping
from modelable.registry.resolver import (
    AmbiguousSemanticTypeError,
    latest_enum_projection_declarations,
    latest_semantic_type_declarations,
    resolve_model_ref,
    resolve_named_declaration,
)
from modelable.registry.signature import compute_version_signature


@dataclass
class _FieldSpec:
    index: int
    name: str
    annotation: str
    optional: bool
    serde_attrs: list[str] = dc_field(default_factory=list)


def _lineage_enum_from_impl_lines(
    version: ProjectionVersion,
    mdl: MdlFile,
    proj_domain: str,
    proj_type_name: str,
    *,
    current_pkg: str | None = None,
    package_for_domain: dict[str, str] | None = None,
    clickhouse_row: bool = False,
) -> list[str]:
    """Generate `From` impls between a source model's nested enum types and the
    projection's re-declared copies of them, for direct-mapped fields only.

    Conversions come exclusively from explicit projection lineage: a projection
    field directly mapped from `source.field` needs exactly one conversion
    between those two concrete generated enum types. Two enums with identical
    member sets are never connected implicitly — same members do not imply the
    same type (nominal-enum plan, Slice 0).
    """
    try:
        src_domain_str, src_model_name = version.source.model.rsplit(".", 1)
    except ValueError:
        return []
    if package_for_domain is None:
        # Single-crate layout: files live one level below their domain module,
        # so a sibling file is `super::{module}` and another domain's file is
        # `super::{domain_mod}::{module}`.
        prefix = "super" if src_domain_str == proj_domain else f"super::{_domain_mod_name(src_domain_str)}"
    else:
        if src_domain_str not in package_for_domain or proj_domain not in package_for_domain:
            return []
        prefix = _import_prefix(src_domain_str, proj_domain, current_pkg, package_for_domain)

    try:
        resolved = resolve_model_ref(mdl, version.source.model, version.source.version)
    except LookupError:
        return []
    src_version = resolved.version
    if not isinstance(src_version, ModelVersion):
        return []

    src_type_name = _stable_type_name(src_domain_str, src_model_name, src_version.version)
    prefix = _import_prefix(src_domain_str, proj_domain, current_pkg, package_for_domain)

    lines: list[str] = []
    seen: set[tuple[str, str]] = set()
    for field in version.fields:
        if not isinstance(field.mapping, DirectMapping):
            continue
        shape = _resolve_projection_field_shape(field, version, mdl)
        if shape is None:
            continue
        lines.extend(
            _emit_shape_from_impls(
                shape,
                src_prefix=f"{prefix}::{_snake_case(src_type_name)}",
                src_type_name=src_type_name,
                proj_type_name=proj_type_name,
                src_path=[field.mapping.source_field],
                proj_path=[field.name],
                clickhouse_row=clickhouse_row,
                storage_gated=False,
                seen=seen,
            )
        )
    return lines


def _emit_shape_from_impls(
    shape: TypeShape,
    *,
    src_prefix: str,
    src_type_name: str,
    proj_type_name: str,
    src_path: list[str],
    proj_path: list[str],
    clickhouse_row: bool,
    storage_gated: bool,
    seen: set[tuple[str, str]],
) -> list[str]:
    lines: list[str] = []
    if shape.kind == "enum":
        if clickhouse_row:
            return lines
        src_enum = _nested_type_name(src_type_name, src_path)
        proj_enum = _nested_type_name(proj_type_name, proj_path)
        key = (src_enum, proj_enum)
        if key in seen:
            return lines
        seen.add(key)
        lines.append("")
        lines.append(f"use {src_prefix}::{src_enum};")
        lines.append(f"impl From<{src_enum}> for {proj_enum} {{")
        lines.append(f"    fn from(src: {src_enum}) -> Self {{")
        lines.append("        match src {")
        for raw_v in shape.enum_values:
            member = _enum_member_name(raw_v)
            lines.append(f"            {src_enum}::{member} => {proj_enum}::{member},")
        lines += ["        }", "    }", "}"]
        return lines
    if shape.kind == "array" and shape.element is not None:
        return _emit_shape_from_impls(
            shape.element,
            src_prefix=src_prefix,
            src_type_name=src_type_name,
            proj_type_name=proj_type_name,
            src_path=[*src_path, "Item"],
            proj_path=[*proj_path, "Item"],
            clickhouse_row=clickhouse_row,
            storage_gated=storage_gated,
            seen=seen,
        )
    if shape.kind == "map" and shape.value is not None:
        return _emit_shape_from_impls(
            shape.value,
            src_prefix=src_prefix,
            src_type_name=src_type_name,
            proj_type_name=proj_type_name,
            src_path=[*src_path, "Value"],
            proj_path=[*proj_path, "Value"],
            clickhouse_row=clickhouse_row,
            storage_gated=storage_gated,
            seen=seen,
        )
    if shape.kind == "object":
        for child in shape.fields:
            lines.extend(
                _emit_shape_from_impls(
                    child.shape,
                    src_prefix=src_prefix,
                    src_type_name=src_type_name,
                    proj_type_name=proj_type_name,
                    src_path=[*src_path, child.name],
                    proj_path=[*proj_path, child.name],
                    clickhouse_row=clickhouse_row,
                    storage_gated=storage_gated,
                    seen=seen,
                )
            )
        src_obj = _nested_type_name(src_type_name, src_path)
        proj_obj = _nested_type_name(proj_type_name, proj_path)
        key = (src_obj, proj_obj)
        if key not in seen:
            seen.add(key)
            lines.append("")
            if storage_gated:
                lines.append('#[cfg(feature = "storage")]')
            lines.append(f"use {src_prefix}::{src_obj};")
            if storage_gated:
                lines.append('#[cfg(feature = "storage")]')
            lines.append("#[allow(clippy::useless_conversion)]")
            lines.append(f"impl From<{src_obj}> for {proj_obj} {{")
            lines.append(f"    fn from(src: {src_obj}) -> Self {{")
            lines.append("        Self {")
            for child in shape.fields:
                c_name = _field_name(child.name)
                lines.append(f"            {c_name}: {_direct_field_conversion_expr(child.name, child.shape)},")
            lines += ["        }", "    }", "}"]
    return lines


def _direct_field_conversion_expr(field_name: str, shape: TypeShape) -> str:
    src_name = _field_name(field_name)
    is_opt = shape.optional or shape.nullable
    if shape.kind == "object":
        return f"src.{src_name}.map(Into::into)" if is_opt else f"src.{src_name}.into()"
    if shape.kind == "array" and shape.element is not None and _shape_involves_object(shape.element):
        if is_opt:
            return f"src.{src_name}.map(|items| items.into_iter().map(Into::into).collect())"
        return f"src.{src_name}.into_iter().map(Into::into).collect()"
    if shape.kind == "map" and shape.value is not None and _shape_involves_object(shape.value):
        if is_opt:
            return f"src.{src_name}.map(|entries| entries.into_iter().map(|(k, v)| (k, v.into())).collect())"
        return f"src.{src_name}.into_iter().map(|(k, v)| (k, v.into())).collect()"
    return f"src.{src_name}.into()"


def emit_rust(
    workspace: Workspace,
    out_dir: Path,
    *,
    registry_ids: dict[str, int] | None = None,
    enum_numbers: dict[str, EnumNumberAllocation] | None = None,
    temporal: str | None = None,
    temporal_wire: str | None = None,
) -> list[EmittedArtifact]:
    """Emit Rust source files for every model and projection version.

    ``temporal`` selects the crate temporal primitives map to: ``chrono``
    (default), ``jiff`` or ``time``. ``temporal_wire`` selects their serde
    form: ``crate`` (default; each crate's own text) or ``canonical`` (one
    fixed RFC 3339 / ISO 8601 form independent of the crate).

    When the workspace has no ``package {}`` blocks, this emits the flat
    single-crate layout unchanged. When packages are configured, each
    package's domains are emitted under their own ``src/`` tree with a
    generated Cargo.toml, lib.rs, and per-domain mod.rs.
    """
    with use_backend(temporal, temporal_wire):
        return _emit_rust(workspace, out_dir, registry_ids=registry_ids, enum_numbers=enum_numbers)


def _emit_rust(
    workspace: Workspace,
    out_dir: Path,
    *,
    registry_ids: dict[str, int] | None,
    enum_numbers: dict[str, EnumNumberAllocation] | None,
) -> list[EmittedArtifact]:
    _validate_rust_enum_projection_versions(workspace)
    package_graph = build_package_graph(workspace.mdl)
    plans: dict[tuple[object, object, object], PlanDocument] = {
        (plan["domain"], plan["projection"], plan["version"]): plan
        for plan in build_plan_documents(workspace, schema=PLAN_V1_SCHEMA)
    }
    if package_graph.package_for_domain:
        return _emit_rust_packages(
            workspace, out_dir, package_graph, registry_ids=registry_ids, plans=plans, enum_numbers=enum_numbers
        )
    return _emit_rust_single_crate(
        workspace, out_dir, registry_ids=registry_ids, plans=plans, enum_numbers=enum_numbers
    )


def _validate_rust_enum_projection_versions(workspace: Workspace) -> None:
    """Reject exact non-latest projection references before direct emission."""
    latest_by_domain_and_name = {
        (domain.name, projection.name): projection.version
        for domain in workspace.mdl.domains
        for projection in latest_enum_projection_declarations(domain)
    }

    def visit(field_type: FieldType, domain_name: str, owner: str) -> None:
        if isinstance(field_type, EnumRefType):
            try:
                resolved = resolve_named_declaration(
                    workspace.mdl,
                    domain_name,
                    field_type.name,
                    exact_version=field_type.version,
                    include_enum_projections=True,
                )
                declaring_domain = resolved.domain_name
                declaration = cast(SemanticTypeDecl | EnumProjectionDecl, resolved.declaration)
            except (LookupError, AmbiguousSemanticTypeError):  # fmt: skip
                return
            if isinstance(declaration, EnumProjectionDecl):
                latest_version = latest_by_domain_and_name[(declaring_domain, declaration.name)]
                if field_type.version != latest_version:
                    raise ValueError(
                        f"{owner}: Rust emission does not support non-latest enum projection references "
                        f"('{declaring_domain}.{declaration.name}@{field_type.version}'; latest is "
                        f"@{latest_version})"
                    )
        elif isinstance(field_type, (NamedType,)):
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


def _emit_rust_single_crate(
    workspace: Workspace,
    out_dir: Path,
    *,
    registry_ids: dict[str, int] | None = None,
    plans: dict[tuple[object, object, object], PlanDocument] | None = None,
    enum_numbers: dict[str, EnumNumberAllocation] | None = None,
) -> list[EmittedArtifact]:
    postgres_sources = _adapter_bound_sources(workspace.mdl, "postgres")
    clickhouse_sources = _adapter_bound_sources(workspace.mdl, "clickhouse")
    postcard_sources = _adapter_bound_sources(workspace.mdl, "postcard")
    artifacts: list[EmittedArtifact] = []
    for domain in workspace.mdl.domains:
        for decl in latest_semantic_type_declarations(domain):
            qualified_name = f"{domain.name}.{decl.name}"
            allocated_id = (registry_ids or {}).get(qualified_name) if decl.registry else None
            allocation = (enum_numbers or {}).get(qualified_name)
            artifacts.append(
                _emit_semantic_type(
                    domain,
                    decl,
                    out_dir,
                    allocated_id=allocated_id,
                    enum_allocation=allocation,
                    mapped=_semantic_representation(workspace.mdl, domain.name, decl),
                )
            )
        for projection in latest_enum_projection_declarations(domain):
            resolved = resolve_named_declaration(
                workspace.mdl,
                domain.name,
                projection.source_name,
                projection.source_version,
                include_enum_projections=False,
            )
            source_domain = resolved.domain_name
            source_decl = cast(SemanticTypeDecl, resolved.declaration)
            source_qualified_name = f"{source_domain}.{source_decl.name}"
            source_allocation = (enum_numbers or {}).get(source_qualified_name)
            artifacts.append(
                _emit_enum_projection(
                    domain,
                    projection,
                    source_domain,
                    source_decl,
                    out_dir,
                    source_allocation=source_allocation,
                )
            )
        for model_name, versions in domain.models.items():
            for version in versions:
                artifacts.append(
                    _emit_model(
                        domain,
                        model_name,
                        version,
                        out_dir,
                        mdl=workspace.mdl,
                        suppress_skip_serializing=f"{domain.name}.{model_name}" in postcard_sources,
                    )
                )
        for projection_name, projection_versions in domain.projections.items():
            for projection_version in projection_versions:
                source = projection_version.source.model
                artifacts.append(
                    _emit_projection(
                        domain,
                        projection_name,
                        projection_version,
                        out_dir,
                        workspace.mdl,
                        sqlx_fromrow=source in postgres_sources,
                        clickhouse_row=source in clickhouse_sources,
                        suppress_skip_serializing=source in postcard_sources,
                        plan=plans.get((domain.name, projection_name, projection_version.version)) if plans else None,
                    )
                )
    return artifacts


def _emit_rust_packages(
    workspace: Workspace,
    out_dir: Path,
    package_graph: PackageGraph,
    *,
    registry_ids: dict[str, int] | None = None,
    plans: dict[tuple[object, object, object], PlanDocument] | None = None,
    enum_numbers: dict[str, EnumNumberAllocation] | None = None,
) -> list[EmittedArtifact]:
    mdl = workspace.mdl
    assert mdl.workspace is not None
    postgres_sources = _adapter_bound_sources(mdl, "postgres")
    clickhouse_sources = _adapter_bound_sources(mdl, "clickhouse")
    postcard_sources = _adapter_bound_sources(mdl, "postcard")
    package_for_domain = package_graph.package_for_domain
    domains_by_name = {domain.name: domain for domain in mdl.domains}

    artifacts: list[EmittedArtifact] = []
    domain_modules: dict[str, dict[str, list[str]]] = {}  # pkg -> domain -> [module names]

    for pkg in mdl.workspace.packages:
        pkg_dir = out_dir / pkg.name / "src"
        for domain_name in pkg.include:
            domain = domains_by_name.get(domain_name)
            if domain is None:
                continue
            modules: list[str] = []
            for decl in latest_semantic_type_declarations(domain):
                qualified_name = f"{domain.name}.{decl.name}"
                allocated_id = (registry_ids or {}).get(qualified_name) if decl.registry else None
                allocation = (enum_numbers or {}).get(qualified_name)
                artifact = _emit_semantic_type(
                    domain,
                    decl,
                    pkg_dir,
                    allocated_id=allocated_id,
                    mdl=mdl,
                    current_pkg=pkg.name,
                    package_for_domain=package_for_domain,
                    enum_allocation=allocation,
                    mapped=_semantic_representation(mdl, domain.name, decl),
                )
                artifacts.append(artifact)
                modules.append(artifact.path.stem)
            for projection in latest_enum_projection_declarations(domain):
                resolved = resolve_named_declaration(
                    mdl,
                    domain.name,
                    projection.source_name,
                    projection.source_version,
                    include_enum_projections=False,
                )
                source_domain = resolved.domain_name
                source_decl = cast(SemanticTypeDecl, resolved.declaration)
                source_qualified_name = f"{source_domain}.{source_decl.name}"
                source_allocation = (enum_numbers or {}).get(source_qualified_name)
                artifact = _emit_enum_projection(
                    domain,
                    projection,
                    source_domain,
                    source_decl,
                    pkg_dir,
                    current_pkg=pkg.name,
                    package_for_domain=package_for_domain,
                    source_allocation=source_allocation,
                )
                artifacts.append(artifact)
                modules.append(artifact.path.stem)
            for model_name, versions in domain.models.items():
                for version in versions:
                    artifact = _emit_model(
                        domain,
                        model_name,
                        version,
                        pkg_dir,
                        mdl=mdl,
                        current_pkg=pkg.name,
                        package_for_domain=package_for_domain,
                        suppress_skip_serializing=f"{domain.name}.{model_name}" in postcard_sources,
                    )
                    artifacts.append(artifact)
                    modules.append(artifact.path.stem)
            for projection_name, projection_versions in domain.projections.items():
                for projection_version in projection_versions:
                    source = projection_version.source.model
                    artifact = _emit_projection(
                        domain,
                        projection_name,
                        projection_version,
                        pkg_dir,
                        mdl,
                        sqlx_fromrow=source in postgres_sources,
                        clickhouse_row=source in clickhouse_sources,
                        suppress_skip_serializing=source in postcard_sources,
                        current_pkg=pkg.name,
                        package_for_domain=package_for_domain,
                        plan=plans.get((domain.name, projection_name, projection_version.version)) if plans else None,
                    )
                    artifacts.append(artifact)
                    modules.append(artifact.path.stem)
            domain_modules.setdefault(pkg.name, {})[domain.name] = sorted(modules)

    for pkg in mdl.workspace.packages:
        pkg_dir = out_dir / pkg.name
        pkg_domains = domain_modules.get(pkg.name, {})
        if not pkg_domains:
            continue
        for domain_name, modules in pkg_domains.items():
            artifacts.append(_emit_domain_mod_rs(pkg.name, domain_name, modules, pkg_dir / "src"))
        artifacts.append(_emit_lib_rs(pkg.name, sorted(pkg_domains), pkg_dir / "src"))
        deps = sorted(package_graph.edges.get(pkg.name, set()))
        pkg_artifacts = [a for a in artifacts if a.path.is_relative_to(pkg_dir)]
        artifacts.append(_emit_cargo_toml(pkg, deps, pkg_artifacts, pkg_dir))

    return artifacts


def _emit_domain_mod_rs(pkg_name: str, domain_name: str, modules: list[str], src_dir: Path) -> EmittedArtifact:
    domain_mod = _domain_mod_name(domain_name)
    lines = ["// @generated by Modelable"]
    lines.extend(f"pub mod {module};" for module in modules)
    text = "\n".join(lines) + "\n"
    artifact_id = f"{pkg_name}.{domain_name}.mod"
    return EmittedArtifact(
        target="rust",
        ref=f"package:{pkg_name}#{domain_name}",
        artifact_id=artifact_id,
        path=src_dir / domain_mod / "mod.rs",
        content=text,
        content_hash=compute_content_hash(text),
        warnings=[],
    )


def _emit_lib_rs(pkg_name: str, domains: list[str], src_dir: Path) -> EmittedArtifact:
    lines = ["// @generated by Modelable"]
    lines.extend(f"pub mod {_domain_mod_name(domain)};" for domain in domains)
    text = "\n".join(lines) + "\n"
    artifact_id = f"{pkg_name}.lib"
    return EmittedArtifact(
        target="rust",
        ref=f"package:{pkg_name}#lib",
        artifact_id=artifact_id,
        path=src_dir / "lib.rs",
        content=text,
        content_hash=compute_content_hash(text),
        warnings=[],
    )


def _emit_cargo_toml(
    pkg: PackageConfig, deps: list[str], pkg_artifacts: list[EmittedArtifact], pkg_dir: Path
) -> EmittedArtifact:
    needs_uuid = any("requires: uuid" in _artifact_text(a) for a in pkg_artifacts)
    needs_serde_json = any("requires: serde_json" in _artifact_text(a) for a in pkg_artifacts)
    needs_serde_with = any("requires: serde_with" in _artifact_text(a) for a in pkg_artifacts)
    needs_sqlx = any("requires: sqlx" in _artifact_text(a) for a in pkg_artifacts)
    needs_clickhouse = any("requires: clickhouse" in _artifact_text(a) for a in pkg_artifacts)
    temporal_crates = [
        crate for crate in TEMPORAL_BACKENDS if any(f"requires: {crate} " in _artifact_text(a) for a in pkg_artifacts)
    ]

    lines = [
        "[package]",
        f'name = "{pkg.name}"',
        'version = "0.1.0"',
        'edition = "2021"',
        "",
        "[dependencies]",
        'serde = { version = "1", features = ["derive"] }',
    ]
    if needs_uuid:
        lines.append('uuid = { version = "1", features = ["serde"] }')
    if needs_serde_json:
        lines.append('serde_json = "1"')
    if needs_serde_with:
        lines.append('serde_with = "3"')
    if needs_sqlx:
        lines.append('sqlx = "0.8"')
    if needs_clickhouse:
        lines.append('clickhouse = "0.13"')
    for crate in temporal_crates:
        lines.append(_cargo_dependency_for(crate))
    for dep in deps:
        # Cargo dependency table keys can contain hyphens directly; the key IS
        # the package name unless a `package = "..."` override is given, and
        # cargo maps it to the underscored `use` identifier automatically.
        lines.append(f'{dep} = {{ path = "../{dep}" }}')

    text = "\n".join(lines) + "\n"
    artifact_id = f"{pkg.name}.Cargo.toml"
    return EmittedArtifact(
        target="rust",
        ref=f"package:{pkg.name}#manifest",
        artifact_id=artifact_id,
        path=pkg_dir / "Cargo.toml",
        content=text,
        content_hash=compute_content_hash(text),
        warnings=[],
    )


def _cargo_dependency_for(crate: str) -> str:
    return TEMPORAL_BACKENDS[crate].cargo_dependency


def _artifact_text(artifact: EmittedArtifact) -> str:
    return artifact.content if isinstance(artifact.content, str) else ""


def _adapter_bound_sources(mdl: MdlFile, adapter_type: str) -> set[str]:
    """Return fully-qualified model names (domain.Model) bound to the given adapter type.

    Handles two-level indirection: a model binding may reference a connector binding by
    name (e.g. adapter: my-ch-conn), and the connector binding carries the actual
    adapter type (e.g. adapter: clickhouse).
    """
    adapter_types: dict[str, str] = {b.name: b.adapter for b in mdl.bindings if b.adapter}
    sources: set[str] = set()
    for b in mdl.bindings:
        if not b.model:
            continue
        resolved = adapter_types.get(b.adapter, b.adapter)
        if resolved == adapter_type:
            sources.add(b.model)
    return sources


def _artifact_id(domain: str, name: str, version: int) -> str:
    return f"{domain}.{name}.v{version}"


def _stable_type_name(domain: str, name: str, version: int) -> str:
    return f"{_pascalize(domain)}{_pascalize(name)}V{version}"


def _collect_named_type_refs(field_type: FieldType, result: set[str]) -> None:
    """Recursively collect NamedType/EnumRefType names from a field type."""
    if isinstance(field_type, (NamedType, EnumRefType)):
        result.add(field_type.name)
    elif isinstance(field_type, ArrayType):
        _collect_named_type_refs(field_type.item, result)
    elif isinstance(field_type, MapType):
        _collect_named_type_refs(field_type.key, result)
        _collect_named_type_refs(field_type.value, result)
    elif isinstance(field_type, ObjectType):
        for field in field_type.fields:
            _collect_named_type_refs(field.type, result)
    elif isinstance(field_type, UnionType):
        for variant in field_type.variants:
            _collect_named_type_refs(variant.type, result)


def _collect_named_type_refs_from_shape(shape: TypeShape, result: set[str]) -> None:
    """Recursively collect NamedType references from a resolved TypeShape."""
    if shape.kind == "named" and shape.ref:
        result.add(shape.ref)
    elif shape.kind == "array" and shape.element is not None:
        _collect_named_type_refs_from_shape(shape.element, result)
    elif shape.kind == "map" and shape.value is not None:
        if shape.key is not None:
            _collect_named_type_refs_from_shape(shape.key, result)
        _collect_named_type_refs_from_shape(shape.value, result)
    elif shape.kind == "object":
        for field in shape.fields:
            _collect_named_type_refs_from_shape(field.shape, result)
    elif shape.kind == "union":
        for variant in shape.variants:
            _collect_named_type_refs_from_shape(variant.shape, result)


def _crate_ident(package_name: str) -> str:
    """Rust `use` paths can't contain hyphens; Cargo maps a hyphenated package
    name to this identifier automatically."""
    return package_name.replace("-", "_")


def _domain_mod_name(domain: str) -> str:
    return _snake_case(domain)


def _import_prefix(
    target_domain: str,
    current_domain: str | None,
    current_pkg: str | None,
    package_for_domain: dict[str, str] | None,
) -> str:
    """Choose the `use` path prefix for a reference to `target_domain`'s module.

    Single-crate mode (package_for_domain is None) always uses `super::`,
    preserving existing behavior exactly. In package mode: same domain still
    uses `super::` (sibling file within the same domain directory); same
    package but a different domain uses `crate::{domain}::`; a different
    package uses `{other_pkg}::{domain}::`.
    """
    if package_for_domain is None or target_domain == current_domain:
        return "super"
    domain_mod = _domain_mod_name(target_domain)
    target_pkg = package_for_domain.get(target_domain)
    if target_pkg is None or target_pkg == current_pkg:
        return f"crate::{domain_mod}"
    return f"{_crate_ident(target_pkg)}::{domain_mod}"


def _domain_for_named_type(name: str, current_domain: str | None, mdl: MdlFile) -> str | None:
    """Which domain `name` resolves to: a same-named model in any domain wins
    first (matching _resolve_named_type_map's model-match branch), then a
    semantic type declaration (matching its semantic-match branch)."""
    for domain in mdl.domains:
        if name in domain.models:
            return domain.name
    try:
        resolved = resolve_named_declaration(mdl, current_domain or "", name, include_enum_projections=True)
        resolved_domain = resolved.domain_name
    except (AmbiguousSemanticTypeError, LookupError):  # fmt: skip
        return None
    return resolved_domain


def _resolve_named_type_map(
    named_refs: set[str],
    mdl: MdlFile | None,
    *,
    current_domain: str | None = None,
    current_pkg: str | None = None,
    package_for_domain: dict[str, str] | None = None,
) -> tuple[dict[str, str], list[str]]:
    """Resolve NamedType references to Rust type names from the workspace.

    Returns (name -> rust_type_name, list of use statements).
    """
    if not named_refs or mdl is None:
        return {}, []
    resolved_map: dict[str, str] = {}
    use_statements: list[str] = []
    for name in sorted(named_refs):
        local_domain = next((domain for domain in mdl.domains if domain.name == current_domain), None)
        local_projection = (
            next(
                (
                    projection
                    for projection in latest_enum_projection_declarations(local_domain)
                    if projection.name == name
                ),
                None,
            )
            if local_domain is not None
            else None
        )
        if local_projection is not None:
            module = _snake_case(local_projection.name)
            prefix = _import_prefix(current_domain or "", current_domain, current_pkg, package_for_domain)
            resolved_map[name] = local_projection.name
            use_statements.append(f"use {prefix}::{module}::{local_projection.name};")
            continue
        resolved = False
        for domain in mdl.domains:
            if name in domain.models:
                versions = domain.models[name]
                if versions:
                    latest = versions[-1]
                    rust_name = _stable_type_name(domain.name, name, latest.version)
                    module = _snake_case(rust_name)
                    prefix = _import_prefix(domain.name, current_domain, current_pkg, package_for_domain)
                    resolved_map[name] = rust_name
                    use_statements.append(f"use {prefix}::{module}::{rust_name};")
                    resolved = True
                    break
        if resolved:
            continue
        try:
            resolved_decl = resolve_named_declaration(mdl, current_domain or "", name, include_enum_projections=True)
            domain_name = resolved_decl.domain_name
            semantic_decl = cast(SemanticTypeDecl | EnumProjectionDecl, resolved_decl.declaration)
        except AmbiguousSemanticTypeError:
            raise
        except LookupError:
            continue
        module = _snake_case(semantic_decl.name)
        prefix = _import_prefix(domain_name, current_domain, current_pkg, package_for_domain)
        resolved_map[name] = semantic_decl.name
        use_statements.append(f"use {prefix}::{module}::{semantic_decl.name};")
    return resolved_map, use_statements


def _resolve_enum_backed_named(
    ref: str,
    mdl: MdlFile | None,
    current_domain: str,
) -> tuple[str, list[str]] | None:
    """If ``ref`` (a ``TypeShape.ref`` for a "named" shape) resolves to an
    enum-backed semantic declaration, return its (declared name, members).

    Used to detect nominal enum fields that ride the "named" shape kind
    (evolution plan E1+) so ClickHouse string-forcing (evolution plan E7,
    item 6) can still find them the same way it already does for anonymous
    ``enum(...)`` fields.
    """
    if mdl is None:
        return None
    try:
        resolved = resolve_named_declaration(mdl, current_domain, ref, include_enum_projections=True)
        decl = cast(SemanticTypeDecl | EnumProjectionDecl, resolved.declaration)
    except (LookupError, AmbiguousSemanticTypeError):  # fmt: skip
        return None
    if isinstance(decl, EnumProjectionDecl):
        return decl.name, list(decl.members)
    if isinstance(decl.underlying, EnumType):
        return decl.name, list(decl.underlying.values)
    return None


def _known_scalar_rust_types() -> set[str]:
    integer_types = {"u8", "u16", "u32", "u64", "u128", "i8", "i16", "i32", "i64", "i128"}
    temporal_types = {rust for backend in TEMPORAL_BACKENDS.values() for rust in backend.types.values()}
    return integer_types | temporal_types


def _rust_type_for_semantic_underlying(
    underlying: FieldType,
    *,
    mdl: MdlFile | None = None,
    current_domain: str | None = None,
    current_pkg: str | None = None,
    package_for_domain: dict[str, str] | None = None,
    rust_type_override: str | None = None,
) -> tuple[str, list[str], str | None]:
    """Resolve a semantic type's underlying FieldType to (rust_type, derive_traits, use_statement).

    ``rust_type_override`` is a ``@wire(rust.type: ...)`` on the declaration. Only
    types the emitter knows to be ``Copy + Eq + Hash`` keep those derives.

    derive_traits excludes Copy/Eq/Hash for underlying Rust types that don't
    support them (String, Vec<u8>, f64, serde_json::Value).
    """
    if isinstance(underlying, PrimitiveType) and rust_type_override is not None:
        if rust_type_override in _known_scalar_rust_types():
            return rust_type_override, ["Debug", "Clone", "Copy", "PartialEq", "Eq", "Hash"], None
        return rust_type_override, ["Debug", "Clone", "PartialEq"], None
    if isinstance(underlying, PrimitiveType):
        rust_type = _primitive_to_rust(underlying.kind)
        if rust_type == "f64":
            return rust_type, ["Debug", "Clone", "Copy", "PartialEq"], None
        if rust_type in ("String", "serde_json::Value"):
            return rust_type, ["Debug", "Clone", "PartialEq"], None
        return rust_type, ["Debug", "Clone", "Copy", "PartialEq", "Eq", "Hash"], None
    if isinstance(underlying, DecimalType):
        return "String", ["Debug", "Clone", "PartialEq"], None
    if isinstance(underlying, FixedBinaryType):
        rust_type = f"[u8; {underlying.length}]"
        return rust_type, ["Debug", "Clone", "Copy", "PartialEq", "Eq", "Hash"], None
    if isinstance(underlying, NamedType):
        module = _snake_case(underlying.name)
        prefix = "super"
        if mdl is not None:
            target_domain = _domain_for_named_type(underlying.name, current_domain, mdl)
            if target_domain is not None:
                prefix = _import_prefix(target_domain, current_domain, current_pkg, package_for_domain)
        return underlying.name, ["Debug", "Clone", "PartialEq"], f"use {prefix}::{module}::{underlying.name};"
    # Not reachable once validation has run; keep a safe, non-crashing fallback.
    return "String", ["Debug", "Clone", "PartialEq"], None


def _render_registry_id_impl(type_name: str, allocated_id: int) -> list[str]:
    _validate_rust_u32_constant("REGISTRY_ID", allocated_id, minimum=1)
    return [
        "",
        f"impl {type_name} {{",
        f"    pub const REGISTRY_ID: u32 = {allocated_id};",
        "}",
    ]


def _validate_rust_u32_constant(name: str, value: int, *, minimum: int) -> None:
    maximum = 2**32 - 1
    if type(value) is not int or not minimum <= value <= maximum:
        raise ValueError(f"{name} must be between {minimum} and {maximum}")


def _signature_bytes(signature: str) -> bytes:
    if re.fullmatch(r"[0-9a-fA-F]{64}", signature) is None:
        raise ValueError("canonical Modelable signature must contain exactly 64 hexadecimal characters")
    return bytes.fromhex(signature)


def _render_schema_identity_impl(
    type_name: str,
    version: int,
    signature: str,
    *,
    storage_gated: bool = False,
) -> list[str]:
    _validate_rust_u32_constant("SCHEMA_VERSION", version, minimum=0)
    values = _signature_bytes(signature)
    lines = [""]
    if storage_gated:
        lines.append('#[cfg(feature = "storage")]')
    lines.extend(
        [
            f"impl {type_name} {{",
            f"    pub const SCHEMA_VERSION: u32 = {version};",
            "    pub const SCHEMA_CONTENT_SIGNATURE: [u8; 32] = [",
        ]
    )
    for offset in range(0, len(values), 8):
        row = ", ".join(f"0x{value:02x}" for value in values[offset : offset + 8])
        lines.append(f"        {row},")
    lines.append("    ];")
    if canonical_wire():
        lines.append(f'    pub const TEMPORAL_WIRE: &str = "{CANONICAL_WIRE_PROFILE}";')
    lines.append("}")
    return lines


def _semantic_temporal_serde_attr(underlying: FieldType) -> str | None:
    """Field-level ``#[serde(with = ...)]`` a temporal semantic newtype needs, if any.

    ``chrono`` keeps its crate-native serde form. For ``jiff`` and ``time`` the
    same ISO-8601/RFC 3339 wire form is selected explicitly where the crate's
    default differs: ``time`` timestamps use ``time::serde::rfc3339`` and
    durations of either crate go through the shared ``modelable_duration`` adapter.
    """
    if not isinstance(underlying, PrimitiveType):
        return None
    backend = current_backend()
    if canonical_wire():
        if underlying.kind in CANONICAL_TEXT_KINDS:
            return f'#[serde(with = "modelable_wire_{underlying.kind}")]'
        if underlying.kind == "duration":
            return '#[serde(with = "modelable_duration")]'
        return None
    if underlying.kind in backend.serde_modules:
        return f'#[serde(with = "{backend.serde_modules[underlying.kind]}")]'
    if underlying.kind == "duration" and backend.name != "chrono":
        return '#[serde(with = "modelable_duration")]'
    return None


def _semantic_representation(mdl: MdlFile, domain_name: str, decl: SemanticTypeDecl) -> dict[str, dict[str, str]]:
    """A semantic declaration's mapped `type`/`using` per target (C27).

    The destination of `@wire(rust.type: ...)` and `@wire(json: "number")` on a
    `semantic` declaration, which have no per-field form to resolve: the options
    attach to the mapping's target block itself.
    """
    from modelable.registry.mapping_resolver import resolve_declaration_representation

    return {
        target: resolve_declaration_representation(mdl, domain_name, decl.name, decl.version, target)
        for target in ("rust", "json")
    }


def _emit_semantic_type(
    domain: DomainDef,
    decl: SemanticTypeDecl,
    out_dir: Path,
    *,
    allocated_id: int | None = None,
    mdl: MdlFile | None = None,
    current_pkg: str | None = None,
    package_for_domain: dict[str, str] | None = None,
    enum_allocation: EnumNumberAllocation | None = None,
    mapped: dict[str, dict[str, str]] | None = None,
) -> EmittedArtifact:
    artifact_id = f"{domain.name}.{decl.name}"
    struct_name = decl.name
    if isinstance(decl.underlying, EnumType):
        return _emit_semantic_enum_type(
            domain,
            decl,
            decl.underlying,
            out_dir,
            allocated_id=allocated_id,
            enum_allocation=enum_allocation,
        )
    rust_hint = decl.wire_targets().get("rust")
    legacy_rust_type = rust_hint.type if rust_hint is not None and isinstance(rust_hint.type, str) else None
    # A mapping wins over the legacy hint, the precedence every other
    # representation option already applies (C17/C18).
    rust_type_override = (mapped or {}).get("rust", {}).get("type") or legacy_rust_type
    if rust_type_override is not None:
        from modelable.validation.semantic import is_safe_rust_wire_type

        if not is_safe_rust_wire_type(rust_type_override):
            raise ValueError(f"unsafe rust.type wire override on {domain.name}.{decl.name}: {rust_type_override!r}")
    rust_type, base_derives, use_statement = _rust_type_for_semantic_underlying(
        decl.underlying,
        mdl=mdl,
        current_domain=domain.name,
        current_pkg=current_pkg,
        package_for_domain=package_for_domain,
        rust_type_override=rust_type_override,
    )
    derives = [*base_derives, "serde::Serialize", "serde::Deserialize"]

    needs_uuid = rust_type == "uuid::Uuid"
    needs_serde_json = rust_type == "serde_json::Value"
    field_attr = None if rust_type_override is not None else _semantic_temporal_serde_attr(decl.underlying)
    json_hint = decl.wire_targets().get("json")
    legacy_json_encoding = getattr(json_hint, "encoding", None) if json_hint is not None else None
    json_encoding = (mapped or {}).get("json", {}).get("using") or legacy_json_encoding
    needs_json_str = (
        field_attr is None
        and rust_type_override is None
        and json_encoding != "number"
        and rust_type in {"i64", "u64", "i128", "u128"}
    )
    if needs_json_str:
        field_attr = '#[serde(with = "modelable_json_str")]'
    temporal_crates = crates_in(rust_type)
    if field_attr is not None and not needs_json_str:
        temporal_crates |= crates_in(field_attr) | {current_backend().name}
    lines = _header_lines(
        uuid=needs_uuid,
        serde_json=needs_serde_json,
        temporal=temporal_crates,
        extra_uses=[use_statement] if use_statement else None,
    )
    if field_attr is not None and not needs_json_str:
        lines.extend(_render_temporal_serde_helpers_for(field_attr))
    if needs_json_str:
        lines.extend(_render_json_str_serde_module())
    if allocated_id is not None:
        lines.append(f"/// registry id: {allocated_id}")
    lines.append(f"#[derive({', '.join(derives)})]")
    lines.append("#[serde(transparent)]")
    field_prefix = f"{field_attr} " if field_attr is not None else ""
    lines.append(f"pub struct {struct_name}({field_prefix}pub {rust_type});")
    if allocated_id is not None:
        lines.extend(_render_registry_id_impl(struct_name, allocated_id))
    lines.append("")
    lines.append(f"impl From<{rust_type}> for {struct_name} {{")
    lines.append(f"    fn from(value: {rust_type}) -> Self {{")
    lines.append(f"        {struct_name}(value)")
    lines.append("    }")
    lines.append("}")
    lines.append("")
    lines.append(f"impl From<{struct_name}> for {rust_type} {{")
    lines.append(f"    fn from(value: {struct_name}) -> Self {{")
    lines.append("        value.0")
    lines.append("    }")
    lines.append("}")
    lines.append("")
    lines.append(f"impl std::ops::Deref for {struct_name} {{")
    lines.append(f"    type Target = {rust_type};")
    lines.append("")
    lines.append(f"    fn deref(&self) -> &{rust_type} {{")
    lines.append("        &self.0")
    lines.append("    }")
    lines.append("}")

    text = "\n".join(lines) + "\n"
    return EmittedArtifact(
        target="rust",
        ref=artifact_id,
        artifact_id=artifact_id,
        path=out_dir / _snake_case(domain.name) / f"{_snake_case(decl.name)}.rs",
        content=text,
        content_hash=compute_content_hash(text),
        warnings=[],
    )


def _emit_semantic_enum_type(
    domain: DomainDef,
    decl: SemanticTypeDecl,
    underlying: EnumType,
    out_dir: Path,
    *,
    allocated_id: int | None = None,
    enum_allocation: EnumNumberAllocation | None = None,
) -> EmittedArtifact:
    """Emit one nominal Rust ``pub enum`` for an enum-backed semantic
    declaration (evolution plan E7), reused by every field that references it
    instead of the opaque string-wrapper newtype other semantic underlying
    types get.

    When a Protobuf enum-numbers.lock allocation exists for this declaration,
    its member numbers are threaded through into a hand-written Serialize/
    Deserialize impl (see ``_render_enum_definition_with_wire_numbers``) so
    non-self-describing encodings (postcard, bincode) get the same wire
    stability against member reordering that the Protobuf target already has.
    """
    artifact_id = f"{domain.name}.{decl.name}"
    type_name = decl.name
    for identifier, members in find_identifier_collisions(list(underlying.values), _enum_member_name).items():
        raise ValueError(
            f"{artifact_id}: Rust enum '{type_name}' member collision: "
            + ", ".join(f"'{member}'" for member in members)
            + f" all generate identifier '{identifier}'"
        )
    lines = _header_lines()
    if allocated_id is not None:
        lines.append(f"/// registry id: {allocated_id}")
    discriminants = enum_allocation.member_numbers if enum_allocation is not None else None
    lines.extend(_render_enum_definition(type_name, list(underlying.values), discriminants=discriminants))
    if allocated_id is not None:
        lines.extend(_render_registry_id_impl(type_name, allocated_id))

    text = "\n".join(lines) + "\n"
    return EmittedArtifact(
        target="rust",
        ref=artifact_id,
        artifact_id=artifact_id,
        path=out_dir / _snake_case(domain.name) / f"{_snake_case(decl.name)}.rs",
        content=text,
        content_hash=compute_content_hash(text),
        warnings=[],
    )


def _emit_enum_projection(
    domain: DomainDef,
    projection: EnumProjectionDecl,
    source_domain: str,
    source_decl: SemanticTypeDecl,
    out_dir: Path,
    *,
    current_pkg: str | None = None,
    package_for_domain: dict[str, str] | None = None,
    source_allocation: EnumNumberAllocation | None = None,
) -> EmittedArtifact:
    """Emit one nominal Rust ``pub enum`` for an enum projection, plus proven
    lineage conversions to and from its source semantic-enum type (evolution
    plan E7). Projection-to-source is always total (a projection's members
    are always a subset of its source's, by construction). Source-to-
    projection is a checked ``TryFrom`` unless the projection covers every
    source member, in which case it is total too.
    """
    assert isinstance(source_decl.underlying, EnumType)
    artifact_id = f"{domain.name}.{projection.name}"
    type_name = projection.name
    source_type_name = source_decl.name
    source_values = list(source_decl.underlying.values)
    projected_values = list(projection.members)

    for identifier, members in find_identifier_collisions(projected_values, _enum_member_name).items():
        raise ValueError(
            f"{artifact_id}: Rust enum '{type_name}' member collision: "
            + ", ".join(f"'{member}'" for member in members)
            + f" all generate identifier '{identifier}'"
        )

    prefix = _import_prefix(source_domain, domain.name, current_pkg, package_for_domain)
    source_module = _snake_case(source_decl.name)

    discriminants = resolve_projection_numbers(projection, source_allocation) if source_allocation is not None else None
    lines = _header_lines(extra_uses=[f"use {prefix}::{source_module}::{source_type_name};"])
    lines.extend(_render_enum_definition(type_name, projected_values, discriminants=discriminants))

    lines.append("")
    lines.append(f"impl From<{type_name}> for {source_type_name} {{")
    lines.append(f"    fn from(value: {type_name}) -> Self {{")
    lines.append("        match value {")
    for value in projected_values:
        member = _enum_member_name(value)
        lines.append(f"            {type_name}::{member} => {source_type_name}::{member},")
    lines += ["        }", "    }", "}"]

    excluded = [value for value in source_values if value not in set(projected_values)]
    lines.append("")
    if excluded:
        error_name = f"{type_name}FromSourceError"
        lines.extend(
            [
                "#[derive(Debug, Clone, PartialEq)]",
                f"pub struct {error_name}(pub {source_type_name});",
                "",
                f"impl TryFrom<{source_type_name}> for {type_name} {{",
                f"    type Error = {error_name};",
                "",
                f"    fn try_from(value: {source_type_name}) -> Result<Self, Self::Error> {{",
                "        match value {",
            ]
        )
        for value in projected_values:
            member = _enum_member_name(value)
            lines.append(f"            {source_type_name}::{member} => Ok({type_name}::{member}),")
        lines.append(f"            other => Err({error_name}(other)),")
        lines += ["        }", "    }", "}"]
    else:
        lines.append(f"impl From<{source_type_name}> for {type_name} {{")
        lines.append(f"    fn from(value: {source_type_name}) -> Self {{")
        lines.append("        match value {")
        for value in projected_values:
            member = _enum_member_name(value)
            lines.append(f"            {source_type_name}::{member} => {type_name}::{member},")
        lines += ["        }", "    }", "}"]

    text = "\n".join(lines) + "\n"
    return EmittedArtifact(
        target="rust",
        ref=artifact_id,
        artifact_id=artifact_id,
        path=out_dir / _snake_case(domain.name) / f"{_snake_case(projection.name)}.rs",
        content=text,
        content_hash=compute_content_hash(text),
        warnings=[],
    )


def _emit_model(
    domain: DomainDef,
    model_name: str,
    version: ModelVersion,
    out_dir: Path,
    *,
    mdl: MdlFile | None = None,
    current_pkg: str | None = None,
    package_for_domain: dict[str, str] | None = None,
    suppress_skip_serializing: bool = False,
) -> EmittedArtifact:
    artifact_id = _artifact_id(domain.name, model_name, version.version)
    type_name = _stable_type_name(domain.name, model_name, version.version)
    nested_definitions: dict[str, list[str]] = {}

    # Resolve NamedType references from the workspace
    named_refs: set[str] = set()
    for field in version.fields:
        _collect_named_type_refs(field.type, named_refs)
    named_type_map, use_statements = _resolve_named_type_map(
        named_refs,
        mdl,
        current_domain=domain.name,
        current_pkg=current_pkg,
        package_for_domain=package_for_domain,
    )

    # A mapping's resolved per-field name/using (C06/C07, T11a) takes priority
    # over the legacy `@wire(json: ...)` hint for this declaration's JSON
    # representation, mirroring T07/T08/T10/T12.
    effective_options = (
        explain_target_mapping(mdl, domain.name, model_name, version.version, "json") if mdl is not None else {}
    )
    # The `rust` target block carries the native type (C18), separate from
    # `json`'s representation options above.
    rust_options = (
        explain_target_mapping(mdl, domain.name, model_name, version.version, "rust") if mdl is not None else {}
    )

    field_specs = _field_specs_from_model_fields(
        version.fields,
        owner_type=type_name,
        path=[],
        definitions=nested_definitions,
        named_type_map=named_type_map,
        declaration_wire=version.wire_targets(),
        suppress_skip_serializing=suppress_skip_serializing,
        effective_options=effective_options,
        rust_options=rust_options,
    )

    warnings: list[str] = []
    for field in version.fields:
        if isinstance(field.type, NamedType) and field.type.name not in named_type_map:
            warnings.append(missing_metadata(f"{domain.name}.{model_name}.{field.name}"))
        _append_enum_collision_warnings(
            TypeShape.from_field_type(field.type),
            owner=f"{type_name}.{field.name}",
            warnings=warnings,
            mdl=mdl,
            current_domain=domain.name,
        )

    needs_serde_with = _any_needs_serde_with(field_specs)
    needs_uuid = _any_needs_uuid(field_specs)
    needs_serde_json = _any_needs_serde_json(field_specs)
    needs_hashmap = _any_needs_hashmap(field_specs, nested_definitions)
    temporal_crates = _temporal_crates(field_specs, nested_definitions)
    lines = _header_lines(
        serde_with=needs_serde_with,
        uuid=needs_uuid,
        serde_json=needs_serde_json,
        hashmap=needs_hashmap,
        temporal=temporal_crates,
        extra_uses=use_statements,
    )
    lines.extend(_render_temporal_serde_helpers(field_specs, nested_definitions))
    lines.extend(_render_struct_definition(type_name, field_specs))
    lines.extend(
        _render_schema_identity_impl(
            type_name,
            version.version,
            compute_version_signature(domain.name, model_name, version),
        )
    )
    lines.extend(_render_nested_definitions(nested_definitions))

    text = "\n".join(lines) + "\n"
    module_path = (
        Path(_domain_mod_name(domain.name)) / _module_filename(type_name)
        if package_for_domain is not None
        else _module_path(domain.name, type_name)
    )
    return EmittedArtifact(
        target="rust",
        ref=f"{domain.name}.{model_name}@{version.version}",
        artifact_id=artifact_id,
        path=out_dir / module_path,
        content=text,
        content_hash=compute_content_hash(text),
        warnings=warnings,
    )


def _emit_projection(
    domain: DomainDef,
    projection_name: str,
    version: ProjectionVersion,
    out_dir: Path,
    mdl: MdlFile,
    *,
    sqlx_fromrow: bool = False,
    clickhouse_row: bool = False,
    suppress_skip_serializing: bool = False,
    current_pkg: str | None = None,
    package_for_domain: dict[str, str] | None = None,
    plan: PlanDocument | None = None,
) -> EmittedArtifact:
    if plan is not None and _can_route_rust_projection_plan(
        plan,
        sqlx_fromrow=sqlx_fromrow,
        clickhouse_row=clickhouse_row,
        suppress_skip_serializing=suppress_skip_serializing,
    ):
        return emit_rust_projection_plan(
            plan,
            out_dir,
            schema_signature=compute_version_signature(domain.name, projection_name, version),
        )
    artifact_id = _artifact_id(domain.name, projection_name, version.version)
    type_name = _stable_type_name(domain.name, projection_name, version.version)
    nested_definitions: dict[str, list[str]] = {}

    field_shapes: dict[str, TypeShape | None] = {
        field.name: _resolve_projection_field_shape(field, version, mdl) for field in version.fields
    }
    named_refs: set[str] = set()
    for field_shape in field_shapes.values():
        if field_shape is not None:
            _collect_named_type_refs_from_shape(field_shape, named_refs)
    named_type_map, use_statements = _resolve_named_type_map(
        named_refs,
        mdl,
        current_domain=domain.name,
        current_pkg=current_pkg,
        package_for_domain=package_for_domain,
    )

    field_specs: list[_FieldSpec] = []
    warnings: list[str] = []
    # A mapping's `rust` block for this projection: the native type (C18) and
    # the clickhouse-rs codec (C19). The projection path resolved no mapping
    # options at all before, so C18's `type` silently did not apply here.
    projection_json_options = (
        explain_target_mapping(mdl, domain.name, projection_name, version.version, "json") if mdl is not None else {}
    )
    projection_rust_options = (
        explain_target_mapping(mdl, domain.name, projection_name, version.version, "rust") if mdl is not None else {}
    )
    storage_gated = sqlx_fromrow or clickhouse_row
    default_cased_fields: list[str] = []
    for index, field in enumerate(version.fields):
        field_shape = field_shapes[field.name]
        if field_shape is None:
            warnings.append(type_loss(f"{domain.name}.{projection_name}.{field.name}"))
            field_specs.append(_FieldSpec(index=index, name=field.name, annotation="String", optional=False))
            continue
        wire = _effective_rust_wire(
            resolve_projection_field_wire(field, version, mdl),
            projection_rust_options.get(field.name, ({}, {}))[0],
        )
        _append_enum_collision_warnings(
            field_shape,
            owner=f"{type_name}.{field.name}",
            warnings=warnings,
            mdl=mdl,
            current_domain=domain.name,
        )
        is_nominal_enum = (
            field_shape.kind == "named"
            and field_shape.ref is not None
            and _resolve_enum_backed_named(field_shape.ref, mdl, domain.name)
        )
        if clickhouse_row and (field_shape.kind == "enum" or is_nominal_enum):
            # clickhouse-rs 0.15 panics on serialize_unit_variant for typed enums;
            # force String for all ClickHouse-bound enum fields, nominal or anonymous.
            annotation = "String"
        else:
            annotation = _shape_annotation(
                field_shape,
                owner_type=type_name,
                path=[field.name],
                definitions=nested_definitions,
                rust_hint=wire.get("rust"),
                clickhouse_hint=wire.get("clickhouse"),
                named_type_map=named_type_map,
            )
        optional = field_shape.optional or field_shape.nullable
        serde_attrs = _serde_attrs_for_field(
            wire,
            field_shape,
            clickhouse=clickhouse_row or sqlx_fromrow or suppress_skip_serializing,
            # A mapping's resolved `json` representation, which this path never
            # consulted: C19 resolved only the `rust` target block here, and
            # T11a wired the json one into the model path alone (C24).
            using=projection_json_options.get(field.name, ({}, {}))[0].get("using"),
        )
        merged_json_wire = _merge_declaration_wire(version.wire_targets(), wire)
        # A mapping's resolved per-field `as`, which this path never consulted:
        # the model path has passed it since T11a, so a projection honoured the
        # declaration's `@wire(json.fieldCase: ...)` but ignored the equivalent
        # mapping -- the asymmetry C21 closed for inherited options (C28).
        mapped_name = projection_json_options.get(field.name, ({}, {}))[0].get("name")
        json_name_attrs = _serde_json_name_attrs(field.name, merged_json_wire, mapped_name=mapped_name)
        explicit_name = mapped_name is not None and mapped_name != field.name
        if (
            storage_gated
            and json_name_attrs
            and not explicit_name
            and getattr(merged_json_wire.get("json"), "field_case", None) is None
        ):
            default_cased_fields.append(field.name)
        serde_attrs = [
            *json_name_attrs,
            *serde_attrs,
        ]
        if field_shape.optional and not clickhouse_row:
            serde_attrs = ["#[serde(default)]", *serde_attrs]
            if not suppress_skip_serializing:
                serde_attrs.insert(1, '#[serde(skip_serializing_if = "Option::is_none")]')
        field_specs.append(
            _FieldSpec(index=index, name=field.name, annotation=annotation, optional=optional, serde_attrs=serde_attrs)
        )

    if default_cased_fields:
        warnings.append(storage_bound_field_case_default("rust", type_name, default_cased_fields))

    needs_serde_with = _any_needs_serde_with(field_specs)
    needs_uuid = _any_needs_uuid(field_specs)
    needs_serde_json = _any_needs_serde_json(field_specs) or any(
        _projection_field_is_json_passthrough_to_string(
            f, version, mdl, domain_name=domain.name, projection_name=projection_name
        )
        for f in version.fields
    )
    needs_hashmap = _any_needs_hashmap(field_specs, nested_definitions)
    temporal_crates = _temporal_crates(field_specs, nested_definitions)
    extra_derives: list[str] = []
    if sqlx_fromrow:
        extra_derives.append("sqlx::FromRow")
    if clickhouse_row:
        extra_derives.append("clickhouse::Row")
    lines = _header_lines(
        serde_with=needs_serde_with,
        sqlx=sqlx_fromrow,
        clickhouse=clickhouse_row,
        uuid=needs_uuid,
        serde_json=needs_serde_json,
        hashmap=needs_hashmap,
        temporal=temporal_crates,
        extra_uses=use_statements,
    )
    lines.extend(_render_temporal_serde_helpers(field_specs, nested_definitions))
    lines.extend(
        _render_struct_definition(type_name, field_specs, extra_derives=extra_derives, storage_gated=storage_gated)
    )
    lines.extend(
        _render_schema_identity_impl(
            type_name,
            version.version,
            compute_version_signature(domain.name, projection_name, version),
            storage_gated=storage_gated,
        )
    )
    lines.extend(_render_nested_definitions(nested_definitions))
    lines.extend(
        _emit_from_impl(
            type_name,
            domain.name,
            version,
            mdl,
            storage_gated=storage_gated,
            clickhouse_row=clickhouse_row,
            current_pkg=current_pkg,
            package_for_domain=package_for_domain,
            projection_name=projection_name,
        )
    )
    lines.extend(
        _lineage_enum_from_impl_lines(
            version,
            mdl,
            domain.name,
            type_name,
            current_pkg=current_pkg,
            package_for_domain=package_for_domain,
            clickhouse_row=clickhouse_row,
        )
    )

    text = "\n".join(lines) + "\n"
    module_path = (
        Path(_domain_mod_name(domain.name)) / _module_filename(type_name)
        if package_for_domain is not None
        else _module_path(domain.name, type_name)
    )
    return EmittedArtifact(
        target="rust",
        ref=f"{domain.name}.{projection_name}@{version.version}",
        artifact_id=artifact_id,
        path=out_dir / module_path,
        content=text,
        content_hash=compute_content_hash(text),
        warnings=warnings,
    )


def _can_route_rust_projection_plan(
    plan: PlanDocument,
    *,
    sqlx_fromrow: bool,
    clickhouse_row: bool,
    suppress_skip_serializing: bool,
) -> bool:
    """Route only facts fully represented by plan/v1 in this migration slice."""
    fields = cast(list[dict[str, object]], plan.get("fields", []))
    joins = cast(list[dict[str, object]], plan.get("joins", []))
    if sqlx_fromrow or clickhouse_row or suppress_skip_serializing or joins:
        return False
    if any(field.get("kind") not in {"direct", "computed"} for field in fields):
        return False
    source = cast(dict[str, object], plan.get("source", {}))
    source_model = source.get("model")
    if not isinstance(source_model, str) or not source_model.startswith(f"{plan.get('domain')}."):
        return False
    for relation in [source, *joins]:
        resolved = relation.get("resolved") if isinstance(relation, dict) else None
        for field in resolved.get("fields", []) if isinstance(resolved, dict) else []:
            if field.get("annotations"):
                return False
    for field in fields:
        field_type = field.get("type")
        if field.get("nullable") is True:
            return False
        if isinstance(field_type, dict) and not _rust_plan_type_is_plain(field_type):
            return False
        if field.get("optional") is True and isinstance(field_type, dict) and field_type.get("kind") == "array":
            return False
        if (
            (current_backend().name != "chrono" or canonical_wire())
            and isinstance(field_type, dict)
            and _plan_type_needs_temporal_serde(field_type)
        ):
            # jiff/time timestamps and durations need field-level serde attributes
            # that only the direct emitter renders.
            return False
    return True


def _plan_type_needs_temporal_serde(field_type: dict[str, object]) -> bool:
    kind = field_type.get("kind")
    kinds = {"timestamp", "duration", "date", "time"} if canonical_wire() else {"timestamp", "duration"}
    if kind in kinds or field_type.get("type") in kinds:
        return True
    for key in ("item", "value"):
        nested = field_type.get(key)
        if isinstance(nested, dict) and _plan_type_needs_temporal_serde(nested):
            return True
    return False


def _rust_plan_type_is_plain(field_type: dict[str, object]) -> bool:
    kind = field_type.get("kind")
    if kind in {
        "string",
        "int",
        "float",
        "bool",
        "date",
        "time",
        "timestamp",
        "uuid",
        "duration",
        "binary",
        "json",
        "decimal",
        "fixed_binary",
        "primitive",
    }:
        return True
    if kind == "array":
        item = field_type.get("item")
        return isinstance(item, dict) and _rust_plan_type_is_plain(item)
    if kind == "map":
        value = field_type.get("value")
        return isinstance(value, dict) and _rust_plan_type_is_plain(value)
    return False


def _projection_field_is_json_passthrough_to_string(
    proj_field: ProjectionField,
    version: ProjectionVersion,
    mdl: MdlFile,
    *,
    domain_name: str | None = None,
    projection_name: str | None = None,
) -> bool:
    """True if this projection field maps a map<K, json> (or bare json) source
    field to a @wire(clickhouse: "string") String target — i.e. needs a
    generated serde_json::to_string conversion in the From impl, and a
    serde_json::Value-shaped header requirement even though the projection's
    own field type is plain String.
    """
    if not isinstance(proj_field.mapping, DirectMapping):
        return False
    field_shape = _resolve_projection_field_shape(proj_field, version, mdl)
    if field_shape is None:
        return False
    is_json_value = (field_shape.kind == "primitive" and field_shape.ref == "json") or (
        field_shape.kind == "map"
        and field_shape.value is not None
        and field_shape.value.kind == "primitive"
        and field_shape.value.ref == "json"
    )
    if not is_json_value:
        return False
    # Through the same fold point as the annotation and serde attributes, so a
    # mapping's `using clickhouse_string` reaches the generated `From` impl too
    # (C20). Without it the mapping produced `.into()` where the annotation
    # produced a `serde_json::to_string` conversion.
    resolved: Mapping[str, Any] = {}
    if domain_name is not None and projection_name is not None:
        try:
            resolved = explain_target_mapping(mdl, domain_name, projection_name, version.version, "rust").get(
                proj_field.name, ({}, {})
            )[0]
        except LookupError:
            resolved = {}
    wire = _effective_rust_wire(resolve_projection_field_wire(proj_field, version, mdl), resolved)
    ch_hint = wire.get("clickhouse")
    return ch_hint is not None and getattr(ch_hint, "encoding", None) == "string"


def _emit_from_impl(
    proj_type_name: str,
    proj_domain: str,
    version: ProjectionVersion,
    mdl: MdlFile,
    *,
    storage_gated: bool = False,
    clickhouse_row: bool = False,
    current_pkg: str | None = None,
    package_for_domain: dict[str, str] | None = None,
    projection_name: str | None = None,
) -> list[str]:
    """Emit impl From<SourceModel> for Projection.

    Only generated for single-source projections (no joins). In single-crate
    mode (package_for_domain is None) this is still restricted to a source
    model in the same domain as the projection, preserving prior behavior
    exactly. In package mode, a cross-domain source is allowed as long as both
    domains are assigned to a package, and the `use` path is computed via
    _import_prefix so it resolves whether the source lives in the same
    package (crate::domain::) or a different one (other_pkg::domain::).
    """
    if version.joins:
        return []

    try:
        src_domain_str, src_model_name = version.source.model.rsplit(".", 1)
    except ValueError:
        return []

    if package_for_domain is None:
        # Only generate when source and projection share the same domain (super:: path is valid)
        if src_domain_str != proj_domain:
            return []
    elif src_domain_str not in package_for_domain or proj_domain not in package_for_domain:
        return []

    try:
        resolved = resolve_model_ref(mdl, version.source.model, version.source.version)
    except LookupError:
        return []

    src_version = resolved.version
    src_type_name = _stable_type_name(src_domain_str, src_model_name, src_version.version)
    src_module = _snake_case(src_type_name)
    prefix = _import_prefix(src_domain_str, proj_domain, current_pkg, package_for_domain)

    lines: list[str] = [""]
    if storage_gated:
        lines.append('#[cfg(feature = "storage")]')
    lines.append(f"use {prefix}::{src_module}::{src_type_name};")
    if clickhouse_row:
        for proj_field in version.fields:
            if not isinstance(proj_field.mapping, DirectMapping):
                continue
            field_shape = _resolve_projection_field_shape(proj_field, version, mdl)
            if field_shape is not None and field_shape.kind == "enum":
                # Anonymous per-field enums are nested under the source model's
                # module; nominal enum-backed semantics are already imported
                # from their own module by the caller's named-type resolution.
                enum_type = _nested_type_name(src_type_name, [proj_field.mapping.source_field])
                if storage_gated:
                    lines.append('#[cfg(feature = "storage")]')
                lines.append(f"use {prefix}::{src_module}::{enum_type};")
    if storage_gated:
        lines.append('#[cfg(feature = "storage")]')
    # Direct-mapped fields always go through `.into()` below, which is a no-op
    # (and a clippy lint) when the source and projected field share a type.
    lines.append("#[allow(clippy::useless_conversion)]")
    lines.append(f"impl From<{src_type_name}> for {proj_type_name} {{")
    lines.append(f"    fn from(src: {src_type_name}) -> Self {{")
    lines.append("        Self {")

    for proj_field in version.fields:
        rust_name = _field_name(proj_field.name)
        if isinstance(proj_field.mapping, DirectMapping):
            src_rust_name = _field_name(proj_field.mapping.source_field)
            field_shape = _resolve_projection_field_shape(proj_field, version, mdl)
            nominal_enum = (
                _resolve_enum_backed_named(field_shape.ref, mdl, proj_domain)
                if field_shape is not None and field_shape.kind == "named" and field_shape.ref is not None
                else None
            )
            if clickhouse_row and field_shape is not None and field_shape.kind == "enum":
                # ClickHouse-bound enum fields are stored as String; generate explicit match.
                src_enum_type = _nested_type_name(src_type_name, [proj_field.mapping.source_field])
                lines.append(f"            {rust_name}: match src.{src_rust_name} {{")
                for raw_v in field_shape.enum_values:
                    member = _enum_member_name(raw_v)
                    lines.append(f'                {src_enum_type}::{member} => "{raw_v}".to_string(),')
                lines.append("            },")
            elif clickhouse_row and nominal_enum is not None:
                # Same ClickHouse string-forcing for a nominal enum-backed
                # semantic field; its type is already imported by name at the
                # top of this file (evolution plan E7).
                src_enum_type, members = nominal_enum
                lines.append(f"            {rust_name}: match src.{src_rust_name} {{")
                for raw_v in members:
                    member = _enum_member_name(raw_v)
                    lines.append(f'                {src_enum_type}::{member} => "{raw_v}".to_string(),')
                lines.append("            },")
            elif _projection_field_is_json_passthrough_to_string(
                proj_field, version, mdl, domain_name=proj_domain, projection_name=projection_name
            ):
                lines.append(
                    f"            {rust_name}: serde_json::to_string(&src.{src_rust_name}).unwrap_or_default(),"
                )
            elif field_shape is not None and _shape_involves_object(field_shape):
                lines.append(
                    f"            {rust_name}: {_direct_field_conversion_expr(proj_field.mapping.source_field, field_shape)},"
                )
            else:
                lines.append(f"            {rust_name}: src.{src_rust_name}.into(),")
        else:
            lines.append(f"            {rust_name}: Default::default(), // computed — provide manual impl")

    lines.append("        }")
    lines.append("    }")
    lines.append("}")
    return lines


def _serde_attrs_for_field(
    wire: dict[str, WireTargetHint],
    shape: TypeShape,
    *,
    clickhouse: bool = False,
    using: str | None = None,
) -> list[str]:
    """Return per-field #[serde(...)] attributes derived from @wire hints.

    A mapping's resolved ``using`` option (C06/C07, T11a) takes priority over
    the legacy ``@wire(json: ...)`` encoding hint, mirroring T07/T08/T10/T12.
    An explicit ``@wire(rust.type: ...)`` override still wins over both, since
    it selects the native type the codec has to agree with.
    """
    rust_hint = wire.get("rust")
    json_hint = wire.get("json")
    json_encoding = using if using is not None else (getattr(json_hint, "encoding", None) if json_hint else None)
    temporal = (
        shape.ref if shape.kind == "primitive" and shape.ref in {"date", "time", "timestamp", "duration"} else None
    )
    has_type_override = rust_hint is not None and getattr(rust_hint, "type", None) is not None
    suffix = "::option" if shape.optional or shape.nullable else ""
    if temporal == "duration" and not has_type_override:
        return [f'#[serde(with = "modelable_duration{suffix}")]']
    backend = current_backend()
    if canonical_wire() and not has_type_override:
        if temporal in CANONICAL_TEXT_KINDS:
            return [f'#[serde(with = "modelable_wire_{temporal}{suffix}")]']
        unsupported = _collection_temporal_kinds(shape)
        if unsupported:
            raise ValueError(
                f"Rust temporal_wire 'canonical' cannot serialize {'/'.join(sorted(unsupported))} values "
                'inside array/map fields; use temporal_wire = "crate" or annotate the field with '
                "@wire(rust.type: ...)"
            )
    if temporal in backend.serde_modules and not has_type_override and not canonical_wire():
        return [f'#[serde(with = "{backend.serde_modules[temporal]}{suffix}")]']
    if backend.serde_modules and not has_type_override and not canonical_wire():
        unsupported = _collection_temporal_kinds(shape) & backend.serde_modules.keys()
        if unsupported:
            raise ValueError(
                f"Rust temporal backend '{backend.name}' cannot serialize {'/'.join(sorted(unsupported))} values "
                "inside array/map fields in their ISO-8601 form; use the 'jiff' or 'chrono' backend, "
                "or annotate the field with @wire(rust.type: ...)"
            )
    # u64-as-string: rust.type is overridden to u64 and json serialization is string.
    if (
        rust_hint is not None
        and getattr(rust_hint, "type", None)
        and json_encoding == "string"
        and shape.kind == "primitive"
    ):
        return ['#[serde(with = "serde_with::rust::display_fromstr")]']
    # ClickHouse UUID encoding hint.
    if clickhouse:
        ch_hint = wire.get("clickhouse")
        if ch_hint is not None and getattr(ch_hint, "encoding", None) == "uuid":
            return ['#[serde(with = "clickhouse::serde::uuid")]']
    if (
        not clickhouse
        and not has_type_override
        and shape.kind == "primitive"
        and (
            (json_encoding != "number" and shape.ref in {"i64", "u64", "i128", "u128"})
            or (json_encoding == "string" and shape.ref == "int")
        )
    ):
        return [f'#[serde(with = "modelable_json_str{suffix}")]']
    return []


def _collection_temporal_kinds(shape: TypeShape) -> set[str]:
    """Temporal primitive kinds nested inside an array/map shape."""
    if shape.kind == "array" and shape.element is not None:
        return _temporal_kinds_in(shape.element)
    if shape.kind == "map" and shape.value is not None:
        return _temporal_kinds_in(shape.value)
    return set()


def _temporal_kinds_in(shape: TypeShape) -> set[str]:
    if shape.kind == "primitive" and shape.ref in {"timestamp", "date", "time", "duration"}:
        return {shape.ref}
    return _collection_temporal_kinds(shape)


def _merge_declaration_wire(
    declaration_wire: dict[str, WireTargetHint] | None,
    field_wire: dict[str, WireTargetHint],
) -> dict[str, WireTargetHint]:
    """Let a field's wire hint inherit declaration-level options it cannot restate.

    `field_case` is accepted only on a model or projection declaration, so a
    plain per-target overlay lets any field carrying its own hint for that
    target drop the declared casing and fall back to the MDL spelling.
    """
    declared_wire = declaration_wire or {}
    merged = {**declared_wire, **field_wire}
    for target, declared in declared_wire.items():
        hint = merged[target]
        if hint is not declared and hint.field_case is None and declared.field_case is not None:
            merged[target] = hint.model_copy(update={"field_case": declared.field_case})
    return merged


def _serde_json_name_attrs(
    field_name: str,
    wire: dict[str, WireTargetHint],
    *,
    mapped_name: str | None = None,
) -> list[str]:
    """Keep Rust's identifier spelling separate from the canonical JSON name.

    A mapping's explicit per-field ``as`` (C06, T11a) names the JSON field
    outright and so wins over a declaration-level ``@wire(json.fieldCase: ...)``
    convention, matching the resolution order every other target applies.
    """
    json_hint = wire.get("json")
    if mapped_name is not None and mapped_name != field_name:
        rust_name = _field_name(field_name)
        return [] if mapped_name == rust_name else [f'#[serde(rename = "{mapped_name}")]']
    field_case = getattr(json_hint, "field_case", None) if json_hint is not None else None
    if field_case == "snake_case":
        json_name = _snake_case(field_name)
    elif field_case == "camelCase":
        parts = _snake_case(field_name).split("_")
        json_name = parts[0] + "".join(part.capitalize() for part in parts[1:])
    elif field_case == "PascalCase":
        json_name = "".join(part.capitalize() for part in _snake_case(field_name).split("_"))
    elif field_case == "SCREAMING_SNAKE_CASE":
        json_name = _snake_case(field_name).upper()
    else:
        json_name = field_name
    rust_name = _field_name(field_name)
    return [] if json_name == rust_name else [f'#[serde(rename = "{json_name}")]']


def _any_needs_serde_with(field_specs: list[_FieldSpec]) -> bool:
    return any(any("serde_with" in attr for attr in spec.serde_attrs) for spec in field_specs)


def _any_needs_uuid(field_specs: list[_FieldSpec]) -> bool:
    return any("uuid::Uuid" in spec.annotation for spec in field_specs)


def _temporal_crates(field_specs: list[_FieldSpec], nested_definitions: dict[str, list[str]] | None = None) -> set[str]:
    """Temporal crates (chrono/jiff/time) the rendered fields reference."""
    crates: set[str] = set()
    for spec in field_specs:
        crates |= crates_in(spec.annotation)
        for attr in spec.serde_attrs:
            crates |= crates_in(attr)
            if "modelable_duration" in attr or "modelable_wire_" in attr:
                crates.add(current_backend().name)
    for lines in (nested_definitions or {}).values():
        for line in lines:
            crates |= crates_in(line)
    return crates


def _render_temporal_serde_helpers(
    field_specs: list[_FieldSpec],
    nested_definitions: dict[str, list[str]] | None = None,
) -> list[str]:
    """Render in-file serde helper modules the field attributes refer to."""
    parts = [attr for spec in field_specs for attr in spec.serde_attrs]
    for lines in (nested_definitions or {}).values():
        parts.extend(lines)
    return _render_temporal_serde_helpers_for(" ".join(parts))


def _render_json_str_serde_module() -> list[str]:
    return [
        "mod modelable_json_str {",
        "    use serde::{Deserialize, Deserializer, Serializer};",
        "    use std::fmt::Display;",
        "    use std::str::FromStr;",
        "",
        "    pub fn serialize<T: Display, S: Serializer>(value: &T, serializer: S) -> Result<S::Ok, S::Error> {",
        "        serializer.serialize_str(&value.to_string())",
        "    }",
        "",
        "    pub fn deserialize<'de, T, D>(deserializer: D) -> Result<T, D::Error>",
        "    where",
        "        T: FromStr,",
        "        T::Err: Display,",
        "        D: Deserializer<'de>,",
        "    {",
        "        let s = String::deserialize(deserializer)?;",
        "        T::from_str(&s).map_err(serde::de::Error::custom)",
        "    }",
        "",
        "    #[allow(dead_code)]",
        "    pub mod option {",
        "        use super::*;",
        "",
        "        pub fn serialize<T: Display, S: Serializer>(",
        "            value: &Option<T>,",
        "            serializer: S,",
        "        ) -> Result<S::Ok, S::Error> {",
        "            match value {",
        "                Some(v) => serializer.serialize_some(&v.to_string()),",
        "                None => serializer.serialize_none(),",
        "            }",
        "        }",
        "",
        "        pub fn deserialize<'de, T, D>(deserializer: D) -> Result<Option<T>, D::Error>",
        "        where",
        "            T: FromStr,",
        "            T::Err: Display,",
        "            D: Deserializer<'de>,",
        "        {",
        "            let opt = Option::<String>::deserialize(deserializer)?;",
        "            opt.map(|s| T::from_str(&s).map_err(serde::de::Error::custom)).transpose()",
        "        }",
        "    }",
        "}",
        "",
    ]


def _render_temporal_serde_helpers_for(attrs: str) -> list[str]:
    lines: list[str] = []
    if "modelable_json_str" in attrs:
        lines.extend(_render_json_str_serde_module())
    if "modelable_duration" in attrs:
        lines.extend(_render_duration_serde_module())
    for kind in CANONICAL_TEXT_KINDS:
        # Exact attribute value: "modelable_wire_time" must not match "modelable_wire_timestamp".
        if re.search(rf'"modelable_wire_{kind}(::option)?"', attrs):
            lines.extend(_render_canonical_text_module(kind))
    for name, source in current_backend().serde_helper_items.items():
        if f'"{name}' in attrs:
            lines.extend(["", *source])
    return lines


def _render_canonical_text_module(kind: str) -> list[str]:
    """Render ``modelable_wire_<kind>``: a serde adapter with one fixed text form for every crate."""
    backend = current_backend()
    text = backend.canonical[kind]
    rust_type = backend.types[kind]
    return [
        "",
        f"mod modelable_wire_{kind} {{",
        "    use serde::{Deserialize, Deserializer, Serializer};",
        *(f"    {line}" for line in text.items),
        "",
        f"    fn to_text(value: &{rust_type}) -> Result<String, String> {{",
        *(f"        {line}" for line in text.to_text),
        "    }",
        "",
        f"    fn from_text(s: &str) -> Result<{rust_type}, String> {{",
        *(f"        {line}" for line in text.from_text),
        "    }",
        "",
        f"    pub fn serialize<S>(value: &{rust_type}, serializer: S) -> Result<S::Ok, S::Error>",
        "    where",
        "        S: Serializer,",
        "    {",
        "        serializer.serialize_str(&to_text(value).map_err(serde::ser::Error::custom)?)",
        "    }",
        "",
        f"    pub fn deserialize<'de, D>(deserializer: D) -> Result<{rust_type}, D::Error>",
        "    where",
        "        D: Deserializer<'de>,",
        "    {",
        "        let text = String::deserialize(deserializer)?;",
        "        from_text(&text).map_err(serde::de::Error::custom)",
        "    }",
        "",
        "    #[allow(dead_code)]",
        "    pub mod option {",
        "        use super::*;",
        "",
        f"        pub fn serialize<S>(value: &Option<{rust_type}>, serializer: S) -> Result<S::Ok, S::Error>",
        "        where",
        "            S: Serializer,",
        "        {",
        "            match value {",
        "                Some(inner) => serializer.serialize_some(&to_text(inner).map_err(serde::ser::Error::custom)?),",
        "                None => serializer.serialize_none(),",
        "            }",
        "        }",
        "",
        f"        pub fn deserialize<'de, D>(deserializer: D) -> Result<Option<{rust_type}>, D::Error>",
        "        where",
        "            D: Deserializer<'de>,",
        "        {",
        "            Option::<String>::deserialize(deserializer)?",
        "                .map(|text| from_text(&text).map_err(serde::de::Error::custom))",
        "                .transpose()",
        "        }",
        "    }",
        "}",
    ]


_DURATION_ISO_FROM_NANOS = (
    '        let sign = if nanos < 0 { "-" } else { "" };',
    "        let nanos = nanos.unsigned_abs();",
    "        let (secs, frac) = (nanos / 1_000_000_000, nanos % 1_000_000_000);",
    "        if frac == 0 {",
    '            format!("{sign}PT{secs}S")',
    "        } else {",
    '            let frac = format!("{frac:09}");',
    "            format!(\"{sign}PT{secs}.{}S\", frac.trim_end_matches('0'))",
    "        }",
)


def _render_duration_serde_module() -> list[str]:
    """Render a dependency-light ISO-8601 serde adapter for the active backend's duration type."""
    backend = current_backend()
    iso_body = backend.duration_to_iso_body
    if iso_body is None and canonical_wire():
        # Every crate renders the same text, whatever its own ``Display`` does.
        iso_body = (
            f"        let nanos: i128 = {backend.duration_nanos_expr};",
            *_DURATION_ISO_FROM_NANOS,
        )
    to_iso_lines = (
        []
        if iso_body is None
        else [
            "    fn to_iso(value: &__DURATION__) -> String {",
            *iso_body,
            "    }",
            "",
        ]
    )
    custom_iso = iso_body is not None
    replacements = {
        "__DURATION__": backend.types["duration"],
        "__FROM_NANOS__": backend.duration_from_nanos,
        "__TO_ISO__": "to_iso(value)" if custom_iso else "value.to_string()",
        "__TO_ISO_FN__": "to_iso" if custom_iso else "ToString::to_string",
        "__PARSE_IMPORT__": "{parse, to_iso}" if custom_iso else "parse",
    }
    template = [
        "",
        "mod modelable_duration {",
        "    use serde::{Deserialize, Deserializer, Serializer};",
        "",
        "    pub fn serialize<S>(value: &__DURATION__, serializer: S) -> Result<S::Ok, S::Error>",
        "    where",
        "        S: Serializer,",
        "    {",
        "        serializer.serialize_str(&__TO_ISO__)",
        "    }",
        "",
        "    pub fn deserialize<'de, D>(deserializer: D) -> Result<__DURATION__, D::Error>",
        "    where",
        "        D: Deserializer<'de>,",
        "    {",
        "        let value = String::deserialize(deserializer)?;",
        "        parse(&value).map_err(serde::de::Error::custom)",
        "    }",
        "",
        "    pub mod option {",
        "        use super::__PARSE_IMPORT__;",
        "        use serde::{Deserialize, Deserializer, Serialize, Serializer};",
        "",
        "        pub fn serialize<S>(value: &Option<__DURATION__>, serializer: S) -> Result<S::Ok, S::Error>",
        "        where",
        "            S: Serializer,",
        "        {",
        "            value.as_ref().map(__TO_ISO_FN__).serialize(serializer)",
        "        }",
        "",
        "        pub fn deserialize<'de, D>(deserializer: D) -> Result<Option<__DURATION__>, D::Error>",
        "        where",
        "            D: Deserializer<'de>,",
        "        {",
        "            Option::<String>::deserialize(deserializer)?",
        "                .map(|value| parse(&value).map_err(serde::de::Error::custom))",
        "                .transpose()",
        "        }",
        "    }",
        "",
        *to_iso_lines,
        "    fn parse(value: &str) -> Result<__DURATION__, String> {",
        "        let (negative, body) = value.strip_prefix('-').map_or((false, value), |rest| (true, rest));",
        "        let body = body.strip_prefix('P').ok_or_else(|| \"duration must start with P\".to_string())?;",
        "        let mut total_nanos: i128 = 0;",
        "        let mut number = String::new();",
        "        let mut in_time = false;",
        "        for ch in body.chars() {",
        "            if ch.is_ascii_digit() || ch == '.' {",
        "                number.push(ch);",
        "                continue;",
        "            }",
        "            if ch == 'T' && number.is_empty() && !in_time {",
        "                in_time = true;",
        "                continue;",
        "            }",
        "            if number.is_empty() || (!in_time && ch != 'D') || (in_time && !matches!(ch, 'H' | 'M' | 'S')) {",
        '                return Err(format!("unsupported ISO-8601 duration component: {ch}"));',
        "            }",
        "            let unit_nanos: i128 = match ch { 'D' => 86_400_000_000_000, 'H' => 3_600_000_000_000, 'M' => 60_000_000_000, 'S' => 1_000_000_000, _ => unreachable!() };",
        "            let component = if ch == 'S' && number.contains('.') {",
        "                let (whole, fraction) = number.split_once('.').unwrap();",
        '                let nanos = format!("{fraction:0<9}").chars().take(9).collect::<String>().parse::<i128>().map_err(|_| "invalid duration fraction".to_string())?;',
        '                whole.parse::<i128>().map_err(|_| "invalid duration seconds".to_string())? * unit_nanos + nanos',
        "            } else {",
        '                number.parse::<i128>().map_err(|_| "invalid duration component".to_string())? * unit_nanos',
        "            };",
        '            total_nanos = total_nanos.checked_add(component).ok_or_else(|| "duration is out of range".to_string())?;',
        "            number.clear();",
        "        }",
        "        if !number.is_empty() || total_nanos == 0 && body.is_empty() {",
        '            return Err("duration has an incomplete component".to_string());',
        "        }",
        "        let total_nanos = if negative { -total_nanos } else { total_nanos };",
        '        let total_nanos = i64::try_from(total_nanos).map_err(|_| "duration is out of range".to_string())?;',
        "        Ok(__FROM_NANOS__)",
        "    }",
        "}",
    ]
    rendered: list[str] = []
    for line in template:
        for placeholder, value in replacements.items():
            line = line.replace(placeholder, value)
        rendered.append(line)
    return rendered


def _any_needs_serde_json(field_specs: list[_FieldSpec]) -> bool:
    return any("serde_json::Value" in spec.annotation for spec in field_specs)


def _any_needs_hashmap(field_specs: list[_FieldSpec], nested_definitions: dict[str, list[str]] | None = None) -> bool:
    if any("HashMap<" in spec.annotation for spec in field_specs):
        return True
    if nested_definitions:
        for lines in nested_definitions.values():
            if any("HashMap<" in line for line in lines):
                return True
    return False


def _shape_involves_object(shape: TypeShape) -> bool:
    """Return True if the shape contains an inline object type.

    Inline object fields generate distinct named types per-struct (e.g.
    CustomerV1Address vs CustomerViewV1Address). Those types don't implement
    From/Into for each other, so the generated From impl must fall back to
    Default::default() rather than emitting .into().
    """
    if shape.kind == "object":
        return True
    if shape.element is not None and _shape_involves_object(shape.element):
        return True
    return bool(shape.value is not None and _shape_involves_object(shape.value))


def _header_lines(
    *,
    serde_with: bool = False,
    sqlx: bool = False,
    clickhouse: bool = False,
    uuid: bool = False,
    serde_json: bool = False,
    hashmap: bool = False,
    temporal: set[str] | None = None,
    extra_uses: list[str] | None = None,
) -> list[str]:
    lines = ["// @generated by Modelable"]
    if hashmap:
        lines.append("use std::collections::HashMap;")
    lines.append("")
    if clickhouse:
        lines.insert(1, "// requires: clickhouse (https://docs.rs/clickhouse)")
    if sqlx:
        lines.insert(1, "// requires: sqlx (https://docs.rs/sqlx)")
    if serde_with:
        lines.insert(1, "// requires: serde_with (https://docs.rs/serde_with)")
    if uuid:
        lines.insert(1, "// requires: uuid (https://docs.rs/uuid)")
    if serde_json:
        lines.insert(1, "// requires: serde_json (https://docs.rs/serde_json)")
    for crate in sorted(temporal or (), reverse=True):
        lines.insert(1, requires_header(crate))
    if extra_uses:
        # Insert use statements just before the trailing empty string
        lines[-1:-1] = extra_uses
    return lines


def _render_union_definition(
    type_name: str,
    discriminator: str,
    variants: tuple[TypeShapeVariant, ...],
    *,
    owner_type: str,
    path: list[str],
    definitions: dict[str, list[str]],
    enum_info: dict[str, list[str]] | None = None,
    named_type_map: dict[str, str] | None = None,
) -> list[str]:
    """Render a ``union<discriminator> { tag: T, ... }`` field as a Rust
    ``enum`` with per-variant associated data, using serde's internally
    tagged representation (``#[serde(tag = "...")]``) so the wire shape
    matches the JSON Schema/OpenAPI ``oneOf``/``discriminator`` mapping
    already emitted for this construct elsewhere.
    """
    tags = [variant.tag for variant in variants]
    for identifier, members in find_identifier_collisions(tags, _enum_member_name).items():
        raise ValueError(
            f"{owner_type}: Rust union '{type_name}' variant collision: "
            + ", ".join(f"'{member}'" for member in members)
            + f" all generate identifier '{identifier}'"
        )

    derives = ["Debug", "Clone", "PartialEq", "serde::Serialize", "serde::Deserialize"]
    lines = [
        f"#[derive({', '.join(derives)})]",
        f'#[serde(tag = "{discriminator}")]',
        f"pub enum {type_name} {{",
    ]
    for variant in variants:
        member = _enum_member_name(variant.tag)
        if member != variant.tag:
            lines.append(f'    #[serde(rename = "{variant.tag}")]')
        variant_path = [*path, variant.tag]
        if variant.shape.kind == "object":
            field_specs = _field_specs_from_object_fields(
                variant.shape.fields,
                owner_type=owner_type,
                path=variant_path,
                definitions=definitions,
                enum_info=enum_info,
                named_type_map=named_type_map,
            )
            if not field_specs:
                lines.append(f"    {member} {{}},")
                continue
            lines.append(f"    {member} {{")
            for spec in sorted(field_specs, key=lambda s: (s.optional, s.index)):
                for attr in spec.serde_attrs:
                    lines.append(f"        {attr}")
                annotation = spec.annotation
                if spec.optional and not annotation.startswith("Option<"):
                    annotation = f"Option<{annotation}>"
                lines.append(f"        {_field_name(spec.name)}: {annotation},")
            lines.append("    },")
        else:
            inner_type = _shape_annotation(
                variant.shape,
                owner_type=owner_type,
                path=variant_path,
                definitions=definitions,
                enum_info=enum_info,
                named_type_map=named_type_map,
            )
            lines.append(f"    {member}({inner_type}),")
    lines.append("}")
    return lines


def _render_nested_definitions(definitions: dict[str, list[str]]) -> list[str]:
    lines: list[str] = []
    for definition in definitions.values():
        lines.append("")
        lines.extend(definition)
    return lines


def _module_path(domain: str, type_name: str) -> Path:
    return Path(*_package_name(domain).split(".")) / _module_filename(type_name)


def _package_name(domain: str) -> str:
    parts = [part.lower() for part in re.split(r"[^A-Za-z0-9]+", domain) if part]
    return ".".join(parts) or "modelable"


def _module_filename(type_name: str) -> str:
    return f"{_snake_case(type_name)}.rs"


def _render_struct_definition(
    type_name: str,
    field_specs: list[_FieldSpec],
    *,
    extra_derives: list[str] | None = None,
    storage_gated: bool = False,
) -> list[str]:
    derives = ["Debug", "Clone", "PartialEq", "serde::Serialize", "serde::Deserialize"]
    if extra_derives:
        derives.extend(extra_derives)
    lines = []
    if storage_gated:
        lines.append('#[cfg(feature = "storage")]')
    lines.append(f"#[derive({', '.join(derives)})]")
    lines.append(f"pub struct {type_name} {{")

    for spec in sorted(field_specs, key=lambda s: (s.optional, s.index)):
        for attr in spec.serde_attrs:
            lines.append(f"    {attr}")
        annotation = spec.annotation
        if spec.optional and not annotation.startswith("Option<"):
            annotation = f"Option<{annotation}>"
        lines.append(f"    pub {_field_name(spec.name)}: {annotation},")
    lines.append("}")
    if not field_specs:
        lines[-1] = f"pub struct {type_name} {{}}"
    return lines


_RUST_RAW_KEYWORDS = frozenset(
    {
        "abstract",
        "as",
        "async",
        "await",
        "become",
        "box",
        "break",
        "const",
        "continue",
        "do",
        "dyn",
        "else",
        "enum",
        "extern",
        "false",
        "final",
        "fn",
        "for",
        "gen",
        "if",
        "impl",
        "in",
        "let",
        "loop",
        "macro",
        "match",
        "mod",
        "move",
        "mut",
        "override",
        "priv",
        "pub",
        "ref",
        "return",
        "static",
        "struct",
        "trait",
        "true",
        "try",
        "type",
        "typeof",
        "unsafe",
        "unsized",
        "use",
        "virtual",
        "where",
        "while",
        "yield",
    }
)
_RUST_PATH_KEYWORDS = frozenset({"crate", "self", "super", "Self"})


def _field_name(value: str) -> str:
    text = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", value)
    text = re.sub(r"[^A-Za-z0-9]+", "_", text)
    text = text.strip("_").lower() or "field"
    if text in _RUST_PATH_KEYWORDS:
        return f"{text}_"
    if text in _RUST_RAW_KEYWORDS:
        return f"r#{text}"
    if text[0].isdigit():
        return f"_{text}"
    return text


def _enum_member_name(value: str) -> str:
    name = _pascalize(value)
    if name and name[0].isdigit():
        name = f"_{name}"
    return name or "Unknown"


def _render_enum_definition(
    type_name: str, values: list[str], *, discriminants: dict[str, int] | None = None
) -> list[str]:
    if discriminants is not None:
        return _render_enum_definition_with_wire_numbers(type_name, values, discriminants)
    derives = ["Debug", "Clone", "PartialEq", "serde::Serialize", "serde::Deserialize"]
    lines = [
        f"#[derive({', '.join(derives)})]",
        f"pub enum {type_name} {{",
    ]
    for v in values:
        member = _enum_member_name(v)
        if member != v:
            lines.append(f'    #[serde(rename = "{v}")]')
        lines.append(f"    {member},")
    lines.append("}")
    return lines


def _render_enum_definition_with_wire_numbers(
    type_name: str, values: list[str], discriminants: dict[str, int]
) -> list[str]:
    """Render a nominal enum-backed declaration with hand-written
    ``Serialize``/``Deserialize`` that tag each variant with its locked
    ``enum-numbers.lock`` number for non-self-describing encodings.

    serde derive ignores an explicit Rust ``= N`` discriminant entirely: it
    always calls ``serialize_unit_variant`` with the variant's *declaration-
    order* index, never its assigned discriminant value (confirmed
    empirically against real ``postcard``/``bincode`` output — reordering
    members while keeping ``= N`` unchanged still silently changed every
    encoded byte). Passing the locked number explicitly through
    ``serialize_unit_variant``/a matching custom ``Deserialize`` is the only
    way to give the Rust target the same reorder-safe wire stability the
    Protobuf target already has via this same ledger. Self-describing
    formats (JSON) are unaffected: they still round-trip on the variant name
    string, exactly as with the derive-based path.
    """
    members = [(value, _enum_member_name(value), discriminants[value]) for value in values]
    variants_literal = ", ".join(f'"{value}"' for value, _, _ in members)

    lines = ["#[derive(Debug, Clone, PartialEq)]", f"pub enum {type_name} {{"]
    for _, member, _number in members:
        lines.append(f"    {member},")
    lines.append("}")
    lines.append("")
    lines.append(f"impl {type_name} {{")
    lines.append(f"    const VARIANTS: &'static [&'static str] = &[{variants_literal}];")
    lines.append("")
    lines.append("    fn wire_index(&self) -> u32 {")
    lines.append("        match self {")
    for _, member, number in members:
        lines.append(f"            {type_name}::{member} => {number},")
    lines.append("        }")
    lines.append("    }")
    lines.append("")
    lines.append("    fn wire_name(&self) -> &'static str {")
    lines.append("        match self {")
    for value, member, _ in members:
        lines.append(f'            {type_name}::{member} => "{value}",')
    lines.append("        }")
    lines.append("    }")
    lines.append("}")
    lines.append("")
    lines.append(f"impl serde::Serialize for {type_name} {{")
    lines.append("    fn serialize<S>(&self, serializer: S) -> Result<S::Ok, S::Error>")
    lines.append("    where")
    lines.append("        S: serde::Serializer,")
    lines.append("    {")
    lines.append(f'        serializer.serialize_unit_variant("{type_name}", self.wire_index(), self.wire_name())')
    lines.append("    }")
    lines.append("}")
    lines.append("")
    lines.append(f"impl<'de> serde::Deserialize<'de> for {type_name} {{")
    lines.append("    fn deserialize<D>(deserializer: D) -> Result<Self, D::Error>")
    lines.append("    where")
    lines.append("        D: serde::Deserializer<'de>,")
    lines.append("    {")
    lines.append("        #[allow(non_camel_case_types, clippy::enum_variant_names)]")
    lines.append("        enum __Field {")
    for _, member, _ in members:
        lines.append(f"            {member},")
    lines.append("        }")
    lines.append("")
    lines.append("        impl<'de> serde::Deserialize<'de> for __Field {")
    lines.append("            fn deserialize<D>(deserializer: D) -> Result<Self, D::Error>")
    lines.append("            where")
    lines.append("                D: serde::Deserializer<'de>,")
    lines.append("            {")
    lines.append("                struct __FieldVisitor;")
    lines.append("")
    lines.append("                impl<'de> serde::de::Visitor<'de> for __FieldVisitor {")
    lines.append("                    type Value = __Field;")
    lines.append("")
    lines.append(
        "                    fn expecting(&self, formatter: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {"
    )
    lines.append(f'                        formatter.write_str("variant identifier for {type_name}")')
    lines.append("                    }")
    lines.append("")
    lines.append("                    fn visit_u64<E>(self, value: u64) -> Result<Self::Value, E>")
    lines.append("                    where")
    lines.append("                        E: serde::de::Error,")
    lines.append("                    {")
    lines.append("                        match value {")
    for _, member, number in members:
        lines.append(f"                            {number} => Ok(__Field::{member}),")
    lines.append("                            _ => Err(serde::de::Error::invalid_value(")
    lines.append("                                serde::de::Unexpected::Unsigned(value),")
    lines.append(f'                                &"a valid {type_name} wire number",')
    lines.append("                            )),")
    lines.append("                        }")
    lines.append("                    }")
    lines.append("")
    lines.append("                    fn visit_str<E>(self, value: &str) -> Result<Self::Value, E>")
    lines.append("                    where")
    lines.append("                        E: serde::de::Error,")
    lines.append("                    {")
    lines.append("                        match value {")
    for value, member, _ in members:
        lines.append(f'                            "{value}" => Ok(__Field::{member}),')
    lines.append(
        f"                            _ => Err(serde::de::Error::unknown_variant(value, {type_name}::VARIANTS)),"
    )
    lines.append("                        }")
    lines.append("                    }")
    lines.append("                }")
    lines.append("")
    lines.append("                deserializer.deserialize_identifier(__FieldVisitor)")
    lines.append("            }")
    lines.append("        }")
    lines.append("")
    lines.append("        struct __Visitor;")
    lines.append("")
    lines.append("        impl<'de> serde::de::Visitor<'de> for __Visitor {")
    lines.append(f"            type Value = {type_name};")
    lines.append("")
    lines.append("            fn expecting(&self, formatter: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {")
    lines.append(f'                formatter.write_str("enum {type_name}")')
    lines.append("            }")
    lines.append("")
    lines.append("            fn visit_enum<A>(self, data: A) -> Result<Self::Value, A::Error>")
    lines.append("            where")
    lines.append("                A: serde::de::EnumAccess<'de>,")
    lines.append("            {")
    lines.append("                use serde::de::VariantAccess;")
    lines.append("                let (field, variant) = serde::de::EnumAccess::variant(data)?;")
    lines.append("                variant.unit_variant()?;")
    lines.append("                Ok(match field {")
    for _, member, _ in members:
        lines.append(f"                    __Field::{member} => {type_name}::{member},")
    lines.append("                })")
    lines.append("            }")
    lines.append("        }")
    lines.append("")
    lines.append(f'        deserializer.deserialize_enum("{type_name}", {type_name}::VARIANTS, __Visitor)')
    lines.append("    }")
    lines.append("}")
    return lines


def _named_variant_is_object_shaped(ref: str, mdl: MdlFile | None, current_domain: str | None) -> bool:
    """Best-effort check that a "named" union variant serializes as a map.

    serde's internally tagged enum representation requires every variant's
    content to serialize as a map so it can be merged with the discriminator
    field. A model reference is always object-shaped; a semantic declaration
    is only safe when its underlying type is itself an ``object``. Returns
    True (assume safe) when the reference cannot be resolved, to avoid
    false-positive warnings rather than guessing.
    """
    if mdl is None or current_domain is None:
        return True
    if any(ref in domain.models for domain in mdl.domains):
        return True
    try:
        resolved = resolve_named_declaration(mdl, current_domain, ref, include_enum_projections=True)
        decl = cast(SemanticTypeDecl | EnumProjectionDecl, resolved.declaration)
    except (LookupError, AmbiguousSemanticTypeError):  # fmt: skip
        return True
    if isinstance(decl, EnumProjectionDecl):
        return False
    return isinstance(decl.underlying, ObjectType)


def _append_enum_collision_warnings(
    shape: TypeShape | None,
    *,
    owner: str,
    warnings: list[str],
    mdl: MdlFile | None = None,
    current_domain: str | None = None,
) -> None:
    """Report anonymous-enum members that collapse to one Rust identifier,
    and union variants whose content can't serialize as a map under serde's
    internally tagged representation.

    Rust's member policy (PascalCase plus leading-digit escaping) can map
    distinct canonical members — `foo bar` and `foo_bar` — onto the same
    variant name, which would render an invalid enum. The collision is a
    pre-emission EMIT006 diagnostic naming the owner and both members;
    canonical member identity is never rewritten to hide it.
    """
    if shape is None:
        return
    if shape.kind == "enum":
        for identifier, members in find_identifier_collisions(list(shape.enum_values), _enum_member_name).items():
            warnings.append(enum_member_collision("rust", owner, identifier, members))
        return
    if shape.kind == "array" and shape.element is not None:
        _append_enum_collision_warnings(
            shape.element, owner=f"{owner}[]", warnings=warnings, mdl=mdl, current_domain=current_domain
        )
    elif shape.kind == "map" and shape.value is not None:
        _append_enum_collision_warnings(
            shape.value, owner=f"{owner}{{}}", warnings=warnings, mdl=mdl, current_domain=current_domain
        )
    elif shape.kind == "object":
        for item in shape.fields:
            _append_enum_collision_warnings(
                item.shape, owner=f"{owner}.{item.name}", warnings=warnings, mdl=mdl, current_domain=current_domain
            )
    elif shape.kind == "union":
        for variant in shape.variants:
            variant_owner = f"{owner}.{variant.tag}"
            unsafe_ref = variant.shape.kind == "ref"
            unsafe_named = (
                variant.shape.kind == "named"
                and variant.shape.ref is not None
                and not _named_variant_is_object_shaped(variant.shape.ref, mdl, current_domain)
            )
            if unsafe_ref or unsafe_named:
                # A bare String (ref<T>) or a scalar-backed named type cannot serialize
                # as a map, but serde's internally tagged enum representation requires
                # every variant's content to merge with the discriminator field as one
                # object — this variant will fail to (de)serialize at runtime despite
                # compiling.
                kind_label = "ref<T>" if unsafe_ref else "named"
                warnings.append(type_loss(f"{variant_owner} ({kind_label} union variant)"))
            _append_enum_collision_warnings(
                variant.shape, owner=variant_owner, warnings=warnings, mdl=mdl, current_domain=current_domain
            )


def _field_specs_from_model_fields(
    fields: list[FieldDef],
    *,
    owner_type: str,
    path: list[str],
    definitions: dict[str, list[str]],
    enum_info: dict[str, list[str]] | None = None,
    named_type_map: dict[str, str] | None = None,
    declaration_wire: dict[str, WireTargetHint] | None = None,
    suppress_skip_serializing: bool = False,
    effective_options: Mapping[str, tuple[dict[str, Any], dict[str, str]]] | None = None,
    rust_options: Mapping[str, tuple[dict[str, Any], dict[str, str]]] | None = None,
) -> list[_FieldSpec]:
    specs: list[_FieldSpec] = []
    for index, field in enumerate(fields):
        resolved_options = (effective_options or {}).get(field.name, ({}, {}))[0]
        shape = TypeShape.from_field_type(
            field.type, optional=field.optional, nullable=getattr(field, "nullable", False)
        )
        wire = _effective_rust_wire(field.wire_targets(), (rust_options or {}).get(field.name, ({}, {}))[0])
        annotation = _shape_annotation(
            shape,
            owner_type=owner_type,
            path=[*path, field.name],
            definitions=definitions,
            rust_hint=wire.get("rust"),
            enum_info=enum_info,
            named_type_map=named_type_map,
        )
        is_optional = shape.optional or shape.nullable
        serde_attrs = _serde_attrs_for_field(
            wire, shape, clickhouse=suppress_skip_serializing, using=resolved_options.get("using")
        )
        serde_attrs = [
            *_serde_json_name_attrs(
                field.name,
                _merge_declaration_wire(declaration_wire, wire),
                mapped_name=resolved_options.get("name"),
            ),
            *serde_attrs,
        ]
        # Optional arrays use Vec<T> + #[serde(default)] — Option<Vec<T>> forces unwrap before iteration.
        if is_optional and shape.kind == "array":
            is_optional = False
            serde_attrs = ["#[serde(default)]", *serde_attrs]
            annotation = _shape_base_annotation(
                shape,
                owner_type=owner_type,
                path=[*path, field.name],
                definitions=definitions,
                rust_hint=wire.get("rust"),
                named_type_map=named_type_map,
            )
        elif is_optional:
            serde_attrs = ["#[serde(default)]", *serde_attrs]
        if shape.optional and shape.kind != "array" and not suppress_skip_serializing:
            # Omittable field: skip during serialization when None.
            # Nullable-only fields must always be serialized (as null), so no skip attr.
            # Suppressed for non-self-describing encodings (postcard and similar):
            # a positional decoder still expects the field, so skipping corrupts
            # the stream exactly when the option is None. See issue #430.
            serde_attrs = ['#[serde(skip_serializing_if = "Option::is_none")]', *serde_attrs]
        specs.append(
            _FieldSpec(
                index=index, name=field.name, annotation=annotation, optional=is_optional, serde_attrs=serde_attrs
            )
        )
    return specs


def _field_specs_from_object_fields(
    fields: tuple[TypeShapeField, ...],
    *,
    owner_type: str,
    path: list[str],
    definitions: dict[str, list[str]],
    enum_info: dict[str, list[str]] | None = None,
    named_type_map: dict[str, str] | None = None,
) -> list[_FieldSpec]:
    specs: list[_FieldSpec] = []
    for index, field in enumerate(fields):
        wire = field.wire_targets or {}
        annotation = _shape_annotation(
            field.shape,
            owner_type=owner_type,
            path=[*path, field.name],
            definitions=definitions,
            rust_hint=wire.get("rust"),
            enum_info=enum_info,
            named_type_map=named_type_map,
        )
        default_none = field.optional or field.shape.optional or field.shape.nullable
        serde_attrs = _serde_attrs_for_field(wire, field.shape)
        serde_attrs = [*_serde_json_name_attrs(field.name, wire), *serde_attrs]
        if default_none:
            serde_attrs = ["#[serde(default)]", *serde_attrs]
        specs.append(
            _FieldSpec(
                index=index, name=field.name, annotation=annotation, optional=default_none, serde_attrs=serde_attrs
            )
        )
    return specs


_CLICKHOUSE_CODECS: dict[str, str] = {"clickhouse_uuid": "uuid", "clickhouse_string": "string"}
"""A rust-target `using` codec value mapped to the encoding its consumer reads."""


def _effective_rust_wire(
    wire: dict[str, WireTargetHint],
    resolved_options: Mapping[str, Any],
) -> dict[str, WireTargetHint]:
    """Fold a mapping's resolved native `type` into the field's wire view (C18).

    Replacing the `rust` hint in one place makes the mapping win wherever the
    hint is consumed -- the struct field's annotation and the serde attributes
    that must agree with it -- instead of each consumer learning about mappings
    separately. Precedence mirrors T11a and C17: a mapping beats the legacy
    `@wire(rust.type: ...)`.
    """
    mapped = resolved_options.get("type")
    codec = resolved_options.get("using")
    if mapped is None and codec not in _CLICKHOUSE_CODECS:
        return wire
    out = dict(wire)
    if mapped is not None:
        existing = out.get("rust")
        out["rust"] = (
            WireTargetHint(type=str(mapped)) if existing is None else existing.model_copy(update={"type": str(mapped)})
        )
    if codec in _CLICKHOUSE_CODECS:
        # The clickhouse-rs codec is expressed as a `using` value on the rust
        # target (C19) and consumed through the same `clickhouse` hint the
        # retired annotation populated, so every reader follows the mapping
        # without learning about mappings separately.
        existing_ch = out.get("clickhouse")
        encoding = _CLICKHOUSE_CODECS[str(codec)]
        out["clickhouse"] = (
            WireTargetHint(encoding=encoding)
            if existing_ch is None
            else existing_ch.model_copy(update={"encoding": encoding})
        )
    return out


def _shape_annotation(
    shape: TypeShape,
    *,
    owner_type: str,
    path: list[str],
    definitions: dict[str, list[str]],
    rust_hint: WireTargetHint | None = None,
    clickhouse_hint: WireTargetHint | None = None,
    enum_info: dict[str, list[str]] | None = None,
    named_type_map: dict[str, str] | None = None,
) -> str:
    base = _shape_base_annotation(
        shape,
        owner_type=owner_type,
        path=path,
        definitions=definitions,
        rust_hint=rust_hint,
        clickhouse_hint=clickhouse_hint,
        enum_info=enum_info,
        named_type_map=named_type_map,
    )
    if shape.optional or shape.nullable:
        return f"Option<{base}>"
    return base


def _shape_base_annotation(
    shape: TypeShape,
    *,
    owner_type: str,
    path: list[str],
    definitions: dict[str, list[str]],
    rust_hint: WireTargetHint | None = None,
    clickhouse_hint: WireTargetHint | None = None,
    enum_info: dict[str, list[str]] | None = None,
    named_type_map: dict[str, str] | None = None,
) -> str:
    clickhouse_string = clickhouse_hint is not None and getattr(clickhouse_hint, "encoding", None) == "string"
    if shape.kind == "primitive":
        if rust_hint is not None:
            rust_type = rust_hint.type
            if isinstance(rust_type, str):
                from modelable.validation.semantic import is_safe_rust_wire_type

                if not is_safe_rust_wire_type(rust_type):
                    raise ValueError(f"unsafe rust.type wire override on {owner_type}.{'.'.join(path)}: {rust_type!r}")
                return rust_type
        if shape.ref == "json" and clickhouse_string:
            return "String"
        return _primitive_to_rust(shape.ref or "string")
    if shape.kind == "decimal":
        return "String"
    if shape.kind == "fixed_binary":
        return f"[u8; {shape.length}]"
    if shape.kind == "array":
        element = shape.element or TypeShape(kind="primitive", ref="object")
        element_type = _shape_annotation(
            element,
            owner_type=owner_type,
            path=[*path, "Item"],
            definitions=definitions,
            rust_hint=rust_hint,
            enum_info=enum_info,
            named_type_map=named_type_map,
        )
        return f"Vec<{element_type}>"
    if shape.kind == "map":
        value = shape.value or TypeShape(kind="primitive", ref="object")
        if value.kind == "primitive" and value.ref == "json" and clickhouse_string:
            return "String"
        value_type = _shape_annotation(
            value,
            owner_type=owner_type,
            path=[*path, "Value"],
            definitions=definitions,
            enum_info=enum_info,
            named_type_map=named_type_map,
        )
        return f"HashMap<String, {value_type}>"
    if shape.kind == "ref":
        return "String"
    if shape.kind == "enum":
        enum_type_name = _nested_type_name(owner_type, path)
        if enum_type_name not in definitions:
            definitions[enum_type_name] = _render_enum_definition(enum_type_name, list(shape.enum_values))
        if enum_info is not None and enum_type_name not in enum_info:
            enum_info[enum_type_name] = list(shape.enum_values)
        return enum_type_name
    if shape.kind == "named":
        if named_type_map is not None and shape.ref in named_type_map:
            return named_type_map[shape.ref]
        return _pascalize(shape.ref or "Named")
    if shape.kind == "object":
        type_name = _nested_type_name(owner_type, path)
        if type_name not in definitions:
            definitions[type_name] = _render_struct_definition(
                type_name,
                _field_specs_from_object_fields(
                    shape.fields,
                    owner_type=owner_type,
                    path=path,
                    definitions=definitions,
                    enum_info=enum_info,
                    named_type_map=named_type_map,
                ),
            )
        return type_name
    if shape.kind == "union":
        type_name = _nested_type_name(owner_type, path)
        if type_name not in definitions:
            definitions[type_name] = _render_union_definition(
                type_name,
                shape.discriminator or "type",
                shape.variants,
                owner_type=owner_type,
                path=path,
                definitions=definitions,
                enum_info=enum_info,
                named_type_map=named_type_map,
            )
        return type_name
    return "String"


def _primitive_to_rust(kind: str) -> str:
    mapping = {
        "string": "String",
        "bool": "bool",
        "int": "i64",
        "float": "f64",
        "uuid": "uuid::Uuid",
        "binary": "Vec<u8>",
        "json": "serde_json::Value",
        "u8": "u8",
        "u16": "u16",
        "u32": "u32",
        "u64": "u64",
        "u128": "u128",
        "i8": "i8",
        "i16": "i16",
        "i32": "i32",
        "i64": "i64",
        "i128": "i128",
    }
    temporal = temporal_rust_type(kind)
    if temporal is not None:
        return temporal
    return mapping.get(kind, "String")


def _nested_type_name(owner_type: str, path: list[str]) -> str:
    suffix = "".join(_pascalize(part) for part in path)
    return f"{owner_type}{suffix}" if suffix else owner_type


def _resolve_projection_field_shape(
    field: ProjectionField, projection: ProjectionVersion, mdl: MdlFile
) -> TypeShape | None:
    """Resolve a direct-mapped projection field's shape (T11, fixing a
    duplicate of the T02 bug: this previously only resolved through a
    model source, never a join alias or a chained projection source, and
    its sibling wire-merging function below caught only ValueError --
    `except ValueError, LookupError:` silently rebinds the name
    `LookupError` to the caught exception instead of catching it, so a
    real LookupError from resolve_model_ref propagated uncaught)."""
    if not isinstance(field.mapping, DirectMapping):
        return None
    field_type, optional = resolve_projection_field_type_and_optionality(field, projection, mdl)
    if field_type is None:
        return None
    return TypeShape.from_field_type(
        field_type,
        optional=bool(optional),
        nullable=_resolve_projection_field_nullable(field, projection, mdl),
    )


def _resolve_projection_field_nullable(
    field: ProjectionField,
    projection: ProjectionVersion,
    mdl: MdlFile,
    *,
    _visiting: frozenset[tuple[int, str]] = frozenset(),
) -> bool:
    if not isinstance(field.mapping, DirectMapping):
        return False
    key = (id(projection), field.name)
    if key in _visiting:
        return False
    resolved = resolve_projection_aliases(projection, mdl).get(field.mapping.source_alias)
    if resolved is None:
        return False
    version = resolved.version
    if isinstance(version, ModelVersion):
        source_field = next((item for item in version.fields if item.name == field.mapping.source_field), None)
        return bool(source_field.nullable) if source_field is not None else False
    nested_field = next((item for item in version.fields if item.name == field.mapping.source_field), None)
    if nested_field is None:
        return False
    return _resolve_projection_field_nullable(nested_field, version, mdl, _visiting=_visiting | {key})
