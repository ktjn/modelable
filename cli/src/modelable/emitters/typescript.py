from __future__ import annotations

from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from typing import Any

from modelable.compat.projection_fields import resolve_projection_field_wire
from modelable.compiler.workspace import Workspace
from modelable.emitters.base import EmittedArtifact, compute_content_hash
from modelable.emitters.diagnostics import missing_metadata
from modelable.emitters.naming import apply_case_style
from modelable.emitters.naming import pascalize_plain as pascalize
from modelable.emitters.typescript_plan import emit_typescript_projection_plan
from modelable.parser.ir import (
    ArrayType,
    ComputedMapping,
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
    PrimitiveType,
    ProjectionField,
    ProjectionVersion,
    RefType,
    SemanticTypeDecl,
    UnionType,
    VersionExact,
    VersionMin,
    VersionPinned,
    VersionRange,
    VersionSpec,
)
from modelable.planner.plans import build_plan_documents
from modelable.planner.protocol import PLAN_V1_SCHEMA, PlanDocument
from modelable.registry.mapping_resolver import explain_target_mapping
from modelable.registry.resolver import (
    ResolvedDeclaration,
    latest_semantic_type_declarations,
    resolve_model_ref,
    resolve_named_declaration,
    resolve_ref_type,
)

_LEGACY_NUMERIC_JSON: ContextVar[bool] = ContextVar("modelable_ts_legacy_numeric_json", default=False)


@contextmanager
def use_legacy_numeric_json(enabled: bool | None = None) -> Iterator[None]:
    """Select whether TypeScript emits legacy numeric types for 64/128-bit integers."""
    if enabled is None:
        yield
        return
    token = _LEGACY_NUMERIC_JSON.set(bool(enabled))
    try:
        yield
    finally:
        _LEGACY_NUMERIC_JSON.reset(token)


def emit_typescript(
    workspace: Workspace,
    out_dir: Path,
    *,
    legacy_numeric_json: bool | None = None,
) -> list[EmittedArtifact]:
    with use_legacy_numeric_json(legacy_numeric_json):
        artifacts: list[EmittedArtifact] = []
        plans = {
            (plan["domain"], plan["projection"], plan["version"]): plan
            for plan in build_plan_documents(workspace, schema=PLAN_V1_SCHEMA)
        }
        for domain in workspace.mdl.domains:
            for decl in latest_semantic_type_declarations(domain):
                if isinstance(decl.underlying, EnumType):
                    artifacts.append(_emit_enum_type(domain, decl, out_dir))
            for projection in domain.enum_projections:
                artifacts.append(_emit_enum_projection(domain, projection, out_dir))
            for model_name, versions in domain.models.items():
                for version in versions:
                    artifacts.append(_emit_model(domain, model_name, version, out_dir, workspace.mdl))
            for projection_name, projection_versions in domain.projections.items():
                for projection_version in projection_versions:
                    artifacts.append(
                        _emit_projection(
                            domain,
                            projection_name,
                            projection_version,
                            out_dir,
                            workspace.mdl,
                            plans[(domain.name, projection_name, projection_version.version)],
                        )
                    )
        return artifacts


def _enum_member_name(value: str) -> str:
    name = pascalize(value)
    if name and name[0].isdigit():
        name = f"_{name}"
    return name or "Unknown"


def _emit_enum_type(domain: DomainDef, decl: SemanticTypeDecl, out_dir: Path) -> EmittedArtifact:
    """Emit one reusable TypeScript ``enum`` for an enum-backed semantic
    declaration (evolution plan E8), imported by name everywhere it's
    referenced instead of being re-inlined as a fresh union type per field.
    """
    assert isinstance(decl.underlying, EnumType)
    artifact_id = f"{domain.name}.{decl.name}"
    lines = [f"export enum {decl.name} {{"]
    for value in decl.underlying.values:
        member = _enum_member_name(value)
        lines.append(f"  {member} = {value!r},")
    lines.append("}")
    content = "\n".join(lines) + "\n"
    return EmittedArtifact(
        target="typescript",
        ref=artifact_id,
        artifact_id=artifact_id,
        path=out_dir / f"{artifact_id}.ts",
        content=content,
        content_hash=compute_content_hash(content),
        warnings=[],
    )


def _artifact_id(domain: str, name: str, version: int) -> str:
    return f"{domain}.{name}.v{version}"


def _stable_interface_name(domain: str, name: str, version: int) -> str:
    return f"{pascalize(domain, fallback='')}{pascalize(name, fallback='')}V{version}"


def _ref_cache_key(field_type: RefType) -> tuple[object, ...]:
    version = field_type.version
    if version is None:
        return (field_type.target, None)
    if isinstance(version, VersionExact):
        return (field_type.target, "exact", version.version)
    if isinstance(version, VersionRange):
        return (field_type.target, "range", version.min_inclusive, version.max_exclusive)
    if isinstance(version, VersionMin):
        return (field_type.target, "min", version.min_inclusive)
    if isinstance(version, VersionPinned):
        return (field_type.target, "pinned", version.version, version.content_hash)
    return (field_type.target, None)


def _collect_ref_imports(
    field_type: FieldType,
    mdl: MdlFile,
    resolved_refs: dict[tuple[object, ...], str],
    resolved_ref_artifacts: dict[str, str] | None = None,
) -> None:
    """Recursively collect resolved RefType targets into resolved_refs, keyed by (target, version)."""
    if isinstance(field_type, RefType):
        key = _ref_cache_key(field_type)
        if key not in resolved_refs:
            try:
                resolved: ResolvedDeclaration = resolve_ref_type(field_type, mdl)
                iface = _stable_interface_name(resolved.domain_name, resolved.model_name, resolved.version.version)
                resolved_refs[key] = iface
                if resolved_ref_artifacts is not None:
                    resolved_ref_artifacts[iface] = _artifact_id(
                        resolved.domain_name, resolved.model_name, resolved.version.version
                    )
            except (LookupError, ValueError):  # fmt: skip
                pass
    elif isinstance(field_type, ArrayType):
        _collect_ref_imports(field_type.item, mdl, resolved_refs, resolved_ref_artifacts)
    elif isinstance(field_type, MapType):
        _collect_ref_imports(field_type.value, mdl, resolved_refs, resolved_ref_artifacts)
    elif isinstance(field_type, ObjectType):
        for f in field_type.fields:
            _collect_ref_imports(f.type, mdl, resolved_refs, resolved_ref_artifacts)
    elif isinstance(field_type, UnionType):
        for variant in field_type.variants:
            _collect_ref_imports(variant.type, mdl, resolved_refs, resolved_ref_artifacts)


def _collect_named_imports(
    field_type: FieldType,
    mdl: MdlFile,
    named_imports: dict[str, tuple[str, str]],
    named_types: dict[str, FieldType] | None = None,
    current_domain: str = "",
    named_enum_imports: dict[tuple[str, int | None], tuple[str, str]] | None = None,
) -> None:
    """Collect model imports, inline semantic-type definitions, and nominal
    enum-backed semantic imports."""
    if isinstance(field_type, EnumRefType):
        name = field_type.name
        key = (name, field_type.version)
        if named_enum_imports is not None and key not in named_enum_imports and mdl is not None:
            try:
                resolved = resolve_named_declaration(
                    mdl,
                    current_domain,
                    name,
                    exact_version=field_type.version,
                    include_enum_projections=True,
                )
            except LookupError:
                return
            decl_domain, decl = resolved.domain_name, resolved.declaration
            if not isinstance(decl, (SemanticTypeDecl, EnumProjectionDecl)):
                raise TypeError("shared named-declaration service returned an invalid enum declaration")
            artifact_id = (
                f"{decl_domain}.{decl.name}.v{decl.version}"
                if isinstance(decl, EnumProjectionDecl)
                else f"{decl_domain}.{decl.name}"
            )
            named_enum_imports[key] = (decl.name, artifact_id)
        return
    if isinstance(field_type, NamedType):
        name = field_type.name
        if name not in named_imports and mdl is not None:
            for domain in mdl.domains:
                if name in domain.models:
                    versions = domain.models[name]
                    if versions:
                        latest = max(versions, key=lambda v: v.version)
                        aid = _artifact_id(domain.name, name, latest.version)
                        named_imports[name] = (name, aid)
                        return
            if named_types is not None:
                try:
                    resolved = resolve_named_declaration(
                        mdl,
                        current_domain,
                        name,
                        include_enum_projections=True,
                    )
                except LookupError:
                    pass
                else:
                    _domain_name, decl = resolved.domain_name, resolved.declaration
                    if isinstance(decl, EnumProjectionDecl):
                        if named_enum_imports is not None:
                            named_enum_imports[(name, None)] = (
                                decl.name,
                                f"{_domain_name}.{decl.name}.v{decl.version}",
                            )
                    elif isinstance(decl, SemanticTypeDecl):
                        named_types[name] = decl.underlying
                        _collect_named_imports(
                            decl.underlying,
                            mdl,
                            named_imports,
                            named_types,
                            current_domain,
                            named_enum_imports,
                        )
                    else:
                        raise TypeError("shared named-declaration service returned an invalid enum declaration")
    elif isinstance(field_type, ArrayType):
        _collect_named_imports(field_type.item, mdl, named_imports, named_types, current_domain, named_enum_imports)
    elif isinstance(field_type, MapType):
        _collect_named_imports(field_type.value, mdl, named_imports, named_types, current_domain, named_enum_imports)
    elif isinstance(field_type, ObjectType):
        for f in field_type.fields:
            _collect_named_imports(f.type, mdl, named_imports, named_types, current_domain, named_enum_imports)


def _emit_model(
    domain: DomainDef,
    model_name: str,
    version: ModelVersion,
    out_dir: Path,
    mdl: MdlFile | None = None,
) -> EmittedArtifact:
    artifact_id = _artifact_id(domain.name, model_name, version.version)
    interface_name = _stable_interface_name(domain.name, model_name, version.version)

    # Resolve ref<X> fields to stable interface names; collect imports.
    resolved_refs: dict[tuple[object, ...], str] = {}  # (target, version-key) → stable interface name
    resolved_ref_artifacts: dict[str, str] = {}
    named_imports: dict[str, tuple[str, str]] = {}  # bare name → (stable iface name, artifact_id)
    named_types: dict[str, FieldType] = {}
    named_enum_imports: dict[tuple[str, int | None], tuple[str, str]] = {}
    if mdl is not None:
        for field in version.fields:
            _collect_ref_imports(field.type, mdl, resolved_refs, resolved_ref_artifacts)
            _collect_named_imports(field.type, mdl, named_imports, named_types, domain.name, named_enum_imports)

    declaration_json_wire = version.wire_targets().get("json")
    field_case = declaration_json_wire.field_case if declaration_json_wire is not None else None

    import_lines: list[str] = []
    for iface in sorted(set(resolved_refs.values())):
        iface_id = resolved_ref_artifacts[iface]
        import_lines.append(f'import type {{ {iface} }} from "./{iface_id}";')
    for name in sorted(named_imports):
        iface, aid = named_imports[name]
        import_lines.append(f'import type {{ {iface} }} from "./{aid}";')
    for key in sorted(named_enum_imports):
        enum_name, aid = named_enum_imports[key]
        local_name = _enum_import_local_name(enum_name, aid, named_enum_imports)
        alias = f" as {local_name}" if local_name != enum_name else ""
        import_lines.append(f'import {{ {enum_name}{alias} }} from "./{aid}";')

    meta_lines = _metadata_lines(
        _domain_metadata_entries(
            domain,
            model_name,
            version.version,
            version.model_kind.value,
            version.change_kind.value,
        )
    )
    # A mapping's `using` option (C06/C07, T07) takes priority over the
    # legacy `@wire(json: ...)` encoding hint and the global legacy-numeric
    # flag for a wide integer or decimal field's string-vs-number choice, and
    # its explicit per-field `as` (T07a) names the property outright, winning
    # over a declaration-level `@wire(json.fieldCase: ...)` convention.
    effective_options = (
        explain_target_mapping(mdl, domain.name, model_name, version.version, "json") if mdl is not None else {}
    )
    mapped_names = {
        name: options["name"]
        for name, (options, origin) in effective_options.items()
        if options.get("name") is not None and origin.get("name") != "built-in"
    }

    body_lines: list[str] = []
    body_lines.append(f"export interface {interface_name} {{")
    warnings: list[str] = []
    for field in version.fields:
        if (
            isinstance(field.type, NamedType)
            and field.type.name not in named_imports
            and field.type.name not in named_types
        ):
            warnings.append(missing_metadata(f"{domain.name}.{model_name}.{field.name}"))
        field_name = mapped_names.get(field.name, _apply_case(field.name, field_case) if field_case else field.name)
        using = effective_options.get(field.name, ({}, {}))[0].get("using")
        field_ts = _type_to_ts(
            field.type,
            wire_targets=field.wire_targets(),
            using=using,
            resolved_refs=resolved_refs,
            named_imports=named_imports,
            named_types=named_types,
            named_enum_imports=named_enum_imports,
        )
        if getattr(field, "nullable", False):
            field_ts = f"{field_ts} | null"
        body_lines.append(f"  {field_name}{'?' if field.optional else ''}: {field_ts};")
    body_lines.append("}")
    body_lines.append(f"export type {model_name} = {interface_name};")

    all_lines = meta_lines + ([*import_lines, ""] if import_lines else []) + body_lines
    content = "\n".join(all_lines) + "\n"
    return EmittedArtifact(
        target="typescript",
        ref=f"{domain.name}.{model_name}@{version.version}",
        artifact_id=artifact_id,
        path=out_dir / f"{artifact_id}.ts",
        content=content,
        content_hash=compute_content_hash(content),
        warnings=warnings,
    )


def _emit_projection(
    domain: DomainDef,
    projection_name: str,
    version: ProjectionVersion,
    out_dir: Path,
    mdl: MdlFile,
    plan: dict[str, object],
) -> EmittedArtifact:
    meta_lines = _metadata_lines(
        _domain_metadata_entries(
            domain,
            projection_name,
            version.version,
            "projection",
            source=f"{version.source.model}@{_version_label(version.source.version)}",
            where=version.where,
            group_by=", ".join(version.group_by) if version.group_by else None,
        )
    )
    declaration_json_wire = version.wire_targets().get("json")
    field_case = declaration_json_wire.field_case if declaration_json_wire is not None else None
    resolved_refs: dict[tuple[object, ...], str] = {}
    resolved_ref_artifacts: dict[str, str] = {}
    named_imports: dict[str, tuple[str, str]] = {}
    named_types: dict[str, FieldType] = {}
    named_enum_imports: dict[tuple[str, int | None], tuple[str, str]] = {}
    for field in version.fields:
        field_type = _resolve_projection_field_type(field, version, mdl)
        if field_type is not None:
            _collect_ref_imports(field_type, mdl, resolved_refs, resolved_ref_artifacts)
            _collect_named_imports(field_type, mdl, named_imports, named_types, domain.name, named_enum_imports)
    import_lines = [
        f'import type {{ {iface} }} from "./{aid}";'
        for iface, aid in [(_iface, resolved_ref_artifacts[_iface]) for _iface in sorted(set(resolved_refs.values()))]
    ] + [
        f'import type {{ {iface} }} from "./{aid}";'
        for iface, aid in (named_imports[name] for name in sorted(named_imports))
    ]
    for key in sorted(named_enum_imports):
        enum_name, aid = named_enum_imports[key]
        local_name = _enum_import_local_name(enum_name, aid, named_enum_imports)
        alias = f" as {local_name}" if local_name != enum_name else ""
        import_lines.append(f'import {{ {enum_name}{alias} }} from "./{aid}";')
    ref_names = {_typescript_plan_ref_key(key): value for key, value in resolved_refs.items()}
    named_import_names = {name: value[0] for name, value in named_imports.items()}
    named_enum_import_names = {
        f"{name}|{version_number}": _enum_import_local_name(enum_name, aid, named_enum_imports)
        for (name, version_number), (enum_name, aid) in named_enum_imports.items()
    }
    return emit_typescript_projection_plan(
        plan,
        out_dir,
        metadata_lines=meta_lines,
        import_lines=import_lines,
        field_case=field_case,
        ref_names=ref_names,
        named_imports=named_import_names,
        named_enum_imports=named_enum_import_names,
        wire_by_field={
            field.name: resolve_projection_field_wire(field, version, mdl).get("json") for field in version.fields
        },
        legacy_numeric_json=_LEGACY_NUMERIC_JSON.get(),
        using_by_field=_plan_using_by_field(plan),
        # A mapping's resolved per-field `as`, which this path never consulted:
        # the model path has passed it since T07a, so a projection honoured the
        # declaration's `@wire(json.fieldCase: ...)` but ignored the equivalent
        # mapping (C28).
        mapped_names=_mapped_property_names(mdl, domain, projection_name, version.version),
    )


def _mapped_property_names(
    mdl: MdlFile,
    domain: DomainDef,
    declaration: str,
    version: int,
) -> dict[str, str]:
    """A declaration's explicitly mapped property names for the `json` target.

    The built-in default name every resolution carries is excluded, so a
    declaration without a mapping renames nothing.
    """
    resolved = explain_target_mapping(mdl, domain.name, declaration, version, "json")
    return {
        name: options["name"]
        for name, (options, origin) in resolved.items()
        if options.get("name") is not None and origin.get("name") != "built-in"
    }


def _plan_using_by_field(plan: PlanDocument) -> dict[str, str]:
    """Read this target's resolved per-field `using` from the plan (C23).

    The plan is shared by every target, so the representation lives in the
    per-target `target_representations` sidecar rather than the generic field
    entries; `json` is the mapping target block covering JSON-shaped languages.
    """
    entries = plan.get("target_representations")
    if not isinstance(entries, list):
        return {}
    entry = next(
        (item for item in entries if isinstance(item, dict) and item.get("target") == "json"),
        None,
    )
    fields = entry.get("fields") if entry is not None else None
    if not isinstance(fields, list):
        return {}
    return {
        str(field["field"]): str(field["using"])
        for field in fields
        if isinstance(field, dict) and isinstance(field.get("using"), str)
    }


def _typescript_plan_ref_key(key: tuple[object, ...]) -> str:
    if len(key) == 2:
        return f"{key[0]}|?"
    if key[1] == "exact":
        return f"{key[0]}|{key[2]}"
    if key[1] == "range":
        return f"{key[0]}|>={key[2]}<{key[3]}"
    if key[1] == "min":
        return f"{key[0]}|>={key[2]}"
    if key[1] == "pinned":
        return f"{key[0]}|{key[2]}"
    return f"{key[0]}|?"


def _sanitize_jsdoc_entry(text: str) -> str:
    return text.replace("\r\n", " ").replace("\r", " ").replace("\n", " ").replace("*/", "*\\/")


def _metadata_lines(entries: list[str]) -> list[str]:
    lines = ["/**"]
    lines.extend(f" * {_sanitize_jsdoc_entry(entry)}" for entry in entries)
    lines.append(" */")
    return lines


def _domain_metadata_entries(
    domain: DomainDef,
    name: str,
    version: int,
    kind: str,
    change_kind: str | None = None,
    source: str | None = None,
    where: str | None = None,
    group_by: str | None = None,
) -> list[str]:
    entries = [f"@modelable domain: {domain.name}", f"@modelable name: {name}"]
    if domain.owner is not None:
        entries.append(f"@modelable owner: {domain.owner}")
    if domain.contact is not None:
        entries.append(f"@modelable contact: {domain.contact}")
    if domain.description is not None:
        entries.append(f"@modelable description: {domain.description}")
    if change_kind is not None:
        entries.append(f"@modelable kind: {kind}")
        entries.append(f"@modelable version: {version}")
        entries.append(f"@modelable changeKind: {change_kind}")
    else:
        entries.append(f"@modelable kind: {kind}")
        entries.append(f"@modelable version: {version}")
    if source is not None:
        entries.append(f"@modelable source: {source}")
    if where is not None:
        entries.append(f"@modelable where: {where}")
    if group_by is not None:
        entries.append(f"@modelable groupBy: {group_by}")
    return entries


def _resolve_projection_field_type(
    field: ProjectionField,
    projection: ProjectionVersion,
    mdl: MdlFile,
) -> FieldType | None:
    if not isinstance(field.mapping, DirectMapping):
        return None
    try:
        source_domain, source_model = projection.source.model.rsplit(".", 1)
    except ValueError:
        return None
    try:
        resolved = resolve_model_ref(mdl, f"{source_domain}.{source_model}", projection.source.version)
    except LookupError:
        return None
    source_mv = resolved.version
    for src_field in source_mv.fields:
        if isinstance(src_field, FieldDef) and src_field.name == field.mapping.source_field:
            return src_field.type
    return None


def _resolve_projection_field_optional(field: ProjectionField, projection: ProjectionVersion, mdl: MdlFile) -> bool:
    if not isinstance(field.mapping, DirectMapping):
        return False
    try:
        source_domain, source_model = projection.source.model.rsplit(".", 1)
        resolved = resolve_model_ref(mdl, f"{source_domain}.{source_model}", projection.source.version)
    except (LookupError, ValueError):  # fmt: skip
        return False
    return any(
        isinstance(src_field, FieldDef) and src_field.name == field.mapping.source_field and src_field.optional
        for src_field in resolved.version.fields
    )


def _version_label(version_spec: VersionSpec) -> str:
    if isinstance(version_spec, VersionExact):
        return str(version_spec.version)
    if isinstance(version_spec, VersionRange):
        return f">={version_spec.min_inclusive}<{version_spec.max_exclusive}"
    if isinstance(version_spec, VersionMin):
        return f">={version_spec.min_inclusive}"
    if isinstance(version_spec, VersionPinned):
        return f"{version_spec.version}#{version_spec.content_hash}"
    return "?"


def _apply_case(value: str, case: str) -> str:
    """Convert an enum value string to the specified wire case convention."""
    return apply_case_style(value, case)


def _type_to_ts(
    field_type: FieldType,
    *,
    wire_targets: Mapping[str, Any] | None = None,
    using: str | None = None,
    resolved_refs: dict[tuple[object, ...], str] | None = None,
    named_imports: dict[str, tuple[str, str]] | None = None,
    named_types: dict[str, FieldType] | None = None,
    named_enum_imports: dict[tuple[str, int | None], tuple[str, str]] | None = None,
) -> str:
    json_wire = None
    if wire_targets is not None:
        json_wire = wire_targets.get("json")
    json_encoding = getattr(json_wire, "encoding", None) if json_wire is not None else None
    legacy_numeric = _LEGACY_NUMERIC_JSON.get()
    if isinstance(field_type, PrimitiveType):
        if using is not None and field_type.kind in {"int", "u64", "u128", "i64", "i128"}:
            # Plain `int` included (C22): the annotation accepts it and renders
            # `string`, so a mapping has to be able to say the same thing.
            return "number" if using == "number" else "string"
        if json_encoding == "string" and field_type.kind in {"int", "float"}:
            return "string"
        if field_type.kind in {"u64", "u128", "i64", "i128"}:
            return "number" if (legacy_numeric or json_encoding == "number") else "string"
        mapping = {
            "string": "string",
            "int": "number",
            "float": "number",
            "bool": "boolean",
            "date": "string",
            "time": "string",
            "timestamp": "string",
            "uuid": "string",
            "duration": "string",
            "binary": "string",
            "json": "unknown",
            "u8": "number",
            "u16": "number",
            "u32": "number",
            "i8": "number",
            "i16": "number",
            "i32": "number",
        }
        return mapping.get(field_type.kind, "unknown")
    if isinstance(field_type, DecimalType):
        return "number" if (legacy_numeric or json_encoding == "number") else "string"
    if isinstance(field_type, FixedBinaryType):
        return "string"
    if isinstance(field_type, ArrayType):
        item_ts = _type_to_ts(
            field_type.item,
            resolved_refs=resolved_refs,
            named_imports=named_imports,
            named_types=named_types,
            named_enum_imports=named_enum_imports,
        )
        if isinstance(field_type.item, EnumType):
            return f"({item_ts})[]"
        return f"{item_ts}[]"
    if isinstance(field_type, MapType):
        value_ts = _type_to_ts(
            field_type.value,
            resolved_refs=resolved_refs,
            named_imports=named_imports,
            named_types=named_types,
            named_enum_imports=named_enum_imports,
        )
        return f"Record<string, {value_ts}>"
    if isinstance(field_type, EnumRefType):
        if named_enum_imports:
            key = (field_type.name, field_type.version)
            if key in named_enum_imports:
                enum_name, aid = named_enum_imports[key]
                return _enum_import_local_name(enum_name, aid, named_enum_imports)
        return "string"
    if isinstance(field_type, RefType):
        if resolved_refs is not None:
            ref_key: tuple[object, ...] = _ref_cache_key(field_type)
            if ref_key in resolved_refs:
                return resolved_refs[ref_key]
        return "string"
    if isinstance(field_type, EnumType):
        case = getattr(json_wire, "case", None) if json_wire is not None else None
        overrides = getattr(json_wire, "overrides", {}) if json_wire is not None else {}
        wire_values = []
        for v in field_type.values:
            if v in overrides:
                wire_values.append(overrides[v])
            elif case:
                wire_values.append(_apply_case(v, case))
            else:
                wire_values.append(v)
        values = " | ".join(repr(v) for v in wire_values)
        return values or "string"
    if isinstance(field_type, ObjectType):
        inner = "; ".join(
            f"{field.name}{'?' if field.optional else ''}: "
            f"{
                _type_to_ts(
                    field.type,
                    wire_targets=field.wire_targets(),
                    resolved_refs=resolved_refs,
                    named_imports=named_imports,
                    named_types=named_types,
                    named_enum_imports=named_enum_imports,
                )
            }"
            f"{' | null' if field.nullable else ''}"
            for field in field_type.fields
        )
        return f"{{ {inner} }}"
    if isinstance(field_type, NamedType):
        if named_imports and field_type.name in named_imports:
            return named_imports[field_type.name][0]
        if named_enum_imports:
            named_key: tuple[str, int | None] = (field_type.name, None)
            if named_key in named_enum_imports:
                enum_name, aid = named_enum_imports[named_key]
                return _enum_import_local_name(enum_name, aid, named_enum_imports)
        if named_types and field_type.name in named_types:
            return _type_to_ts(
                named_types[field_type.name],
                wire_targets=wire_targets,
                using=using,
                resolved_refs=resolved_refs,
                named_imports=named_imports,
                named_types=named_types,
                named_enum_imports=named_enum_imports,
            )
        return field_type.name
    if field_type is None:
        return "unknown"
    if isinstance(field_type, ComputedMapping):
        return "unknown"
    return "unknown"


def _enum_import_local_name(
    enum_name: str,
    artifact_id: str,
    imports: dict[tuple[str, int | None], tuple[str, str]],
) -> str:
    versioned_artifacts = {aid for imported_name, aid in imports.values() if imported_name == enum_name and ".v" in aid}
    if artifact_id not in versioned_artifacts or len(versioned_artifacts) < 2:
        return enum_name
    domains = {
        imported_aid.rsplit(".v", 1)[0].rsplit(".", 1)[0]
        for imported_name, imported_aid in imports.values()
        if imported_name == enum_name and ".v" in imported_aid
    }
    domain = artifact_id.rsplit(".v", 1)[0].rsplit(".", 1)[0]
    domain_prefix = pascalize(domain) if len(domains) > 1 else ""
    return f"{domain_prefix}{enum_name}V{artifact_id.rsplit('.v', 1)[1]}"


def _emit_enum_projection(domain: DomainDef, projection: EnumProjectionDecl, out_dir: Path) -> EmittedArtifact:
    """Emit a reusable TypeScript enum for a projection-typed field."""
    artifact_id = f"{domain.name}.{projection.name}.v{projection.version}"
    lines = [f"export enum {projection.name} {{"]
    for value in projection.members:
        lines.append(f"  {_enum_member_name(value)} = {value!r},")
    lines.append("}")
    content = "\n".join(lines) + "\n"
    return EmittedArtifact(
        target="typescript",
        ref=f"{domain.name}.{projection.name}@{projection.version}",
        artifact_id=artifact_id,
        path=out_dir / f"{artifact_id}.ts",
        content=content,
        content_hash=compute_content_hash(content),
        warnings=[],
    )
