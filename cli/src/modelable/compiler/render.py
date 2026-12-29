from __future__ import annotations

import json
import re

from modelable.parser.ir import (
    AccessBlock,
    AddFieldOp,
    AnnClassification,
    AnnCustom,
    AnnDeprecated,
    AnnKey,
    AnnLatestBefore,
    AnnLatestOnly,
    Annotation,
    AnnOwner,
    AnnPii,
    AnnPitCutoff,
    AnnServer,
    AnnUnique,
    AnnWire,
    ApiDecl,
    ApiOperation,
    ApiResponse,
    ArrayType,
    AutoProjectionDecl,
    AutoProjectionTarget,
    BindingDef,
    ComputedMapping,
    DecimalType,
    DirectMapping,
    DomainDef,
    EnumProjectionDecl,
    EnumRefType,
    EnumType,
    EvolutionOperation,
    FieldDef,
    FieldType,
    FixedBinaryType,
    GenerateTarget,
    IndexDecl,
    MappingDecl,
    MapType,
    MdlFile,
    ModelEvolutionDecl,
    ModelVersion,
    NamedType,
    ObjectType,
    OwnershipDecl,
    PrimitiveType,
    ProjectionField,
    ProjectionPresetDecl,
    ProjectionVersion,
    ProtobufReservations,
    RefType,
    RemoveFieldOp,
    RenameFieldOp,
    ReplaceFieldOp,
    SelectionClause,
    SemanticTypeDecl,
    UnionType,
    UniqueConstraint,
    VersionExact,
    VersionMin,
    VersionPinned,
    VersionRange,
    VersionSpec,
    WorkspaceDef,
)
from modelable.parser.wire import render_wire_annotation


def render_mdl(mdl: MdlFile) -> str:
    lines: list[str] = []
    for domain in mdl.domains:
        lines.extend(_render_domain(domain))
        lines.append("")
    for binding in mdl.bindings:
        lines.extend(_render_binding(binding))
        lines.append("")
    if mdl.workspace is not None:
        lines.extend(_render_workspace(mdl.workspace))
        lines.append("")
    while lines and lines[-1] == "":
        lines.pop()
    return "\n".join(lines) + ("\n" if lines else "")


def render_model_version(
    domain_name: str, model_name: str, version: ModelVersion, owner: str | None = None, description: str | None = None
) -> str:
    return render_mdl(
        MdlFile(
            domains=[
                DomainDef(
                    name=domain_name,
                    owner=owner,
                    description=description,
                    models={model_name: [version]},
                )
            ]
        )
    )


def render_projection_version(
    domain_name: str,
    projection_name: str,
    version: ProjectionVersion,
    owner: str | None = None,
    description: str | None = None,
) -> str:
    return render_mdl(
        MdlFile(
            domains=[
                DomainDef(
                    name=domain_name,
                    owner=owner,
                    description=description,
                    projections={projection_name: [version]},
                )
            ]
        )
    )


def render_signature_model_version(domain_name: str, model_name: str, version: ModelVersion) -> str:
    """Render the historical normalized text used by canonical signatures."""
    lines = [f"domain {domain_name} {{"]
    lines.extend(_indent(_render_signature_model(model_name, version), 2))
    lines.append("}")
    return "\n".join(lines) + "\n"


def render_signature_projection_version(
    domain_name: str,
    projection_name: str,
    version: ProjectionVersion,
) -> str:
    """Render the historical normalized text used by canonical signatures."""
    lines = [f"domain {domain_name} {{"]
    lines.extend(_indent(_render_signature_projection(projection_name, version), 2))
    lines.append("}")
    return "\n".join(lines) + "\n"


def render_signature_semantic_type(domain_name: str, declaration: SemanticTypeDecl) -> str:
    """Render the normalized text used by semantic-type canonical signatures.

    Enum member order is authored content and is preserved as written: wire
    meaning may attach to member order in later slices, so signature text must
    not erase it (evolution plan E4).
    """
    header = (
        f"semantic {domain_name}.{declaration.name} @ {declaration.version} "
        f"({declaration.change_kind}): {_render_type(_canonical_json_spelling(declaration.underlying))}"
    )
    # Wire annotations are part of the schema identity, as they are for fields and
    # models. Declarations without one keep their existing signature text.
    if declaration.annotations:
        header = f"{' '.join(_render_annotations(declaration.annotations))} {header}"
    if declaration.registry:
        header += " { registry: true }"
    return header + "\n"


def render_signature_enum_projection(domain_name: str, projection: EnumProjectionDecl) -> str:
    """Render the normalized text used by enum-projection canonical signatures.

    Normalized members are ordered-independent identities, so they are sorted;
    the authored pick/omit form is deliberately excluded from signature text.
    """
    members = ", ".join(sorted(projection.members or projection.selected))
    return (
        f"enum projection {domain_name}.{projection.name} @ {projection.version} "
        f"({projection.change_kind}) from {projection.source_name} @ {projection.source_version} "
        f"{projection.selection_kind}({members})\n"
    )


def _render_domain(domain: DomainDef) -> list[str]:
    lines = [f"domain {domain.name} {{"]
    has_body = False
    if domain.owner:
        lines.append(f'  owner: "{domain.owner}"')
        has_body = True
    if domain.contact:
        lines.append(f'  contact: "{domain.contact}"')
        has_body = True
    if domain.description:
        lines.append(f'  description: "{domain.description}"')
        has_body = True
    for semantic_decl in domain.semantic_types:
        lines.extend(_indent(_render_semantic_type(semantic_decl), 2))
        has_body = True
    for enum_projection in domain.enum_projections:
        lines.extend(_indent(_render_enum_projection(enum_projection), 2))
        has_body = True
    if domain.models or domain.model_evolutions:
        if has_body:
            lines.append("")
        # A model's version history can span both domain.models (full-form
        # versions) and domain.model_evolutions (evolves @ N versions) --
        # merge and sort by version per model name so the rendered output
        # reads in natural version order regardless of which form each
        # version was authored in (evolution plan D8).
        all_model_names = sorted(set(domain.models) | {evolution.name for evolution in domain.model_evolutions})
        for model_name in all_model_names:
            entries: list[tuple[int, list[str]]] = [
                (mv.version, _render_model(model_name, mv)) for mv in domain.models.get(model_name, [])
            ]
            entries.extend(
                (evolution.version, _render_model_evolution(model_name, evolution))
                for evolution in domain.model_evolutions
                if evolution.name == model_name
            )
            for _version, rendered in sorted(entries, key=lambda entry: entry[0]):
                lines.extend(_indent(rendered, 2))
        has_body = True
    visible_projections = [
        (name, pv) for name, pvs in domain.projections.items() for pv in pvs if not pv.auto_generated
    ]
    if visible_projections:
        if has_body:
            lines.append("")
        for projection_name, pv in visible_projections:
            lines.extend(_indent(_render_projection(projection_name, pv), 2))
        has_body = True
    if domain.index_decls:
        if has_body:
            lines.append("")
        for index_decl in domain.index_decls:
            lines.extend(_indent(_render_index(index_decl), 2))
        has_body = True
    if domain.auto_projections:
        if has_body:
            lines.append("")
        for decl in domain.auto_projections:
            lines.extend(_indent(_render_auto_projection(decl), 2))
        has_body = True
    if domain.projection_presets:
        if has_body:
            lines.append("")
        for preset in domain.projection_presets:
            lines.extend(_indent(_render_projection_preset(preset), 2))
        has_body = True
    if domain.apis:
        if has_body:
            lines.append("")
        for api in domain.apis:
            lines.extend(_indent(_render_api(api), 2))
        has_body = True
    if domain.generate_targets:
        if has_body:
            lines.append("")
        lines.extend(_indent(_render_generate_block(domain.generate_targets), 2))
        has_body = True
    if domain.mappings:
        if has_body:
            lines.append("")
        for mapping in domain.mappings:
            lines.extend(_indent(_render_mapping(mapping), 2))
        has_body = True
    if domain.ownership_decls:
        if has_body:
            lines.append("")
        for ownership in domain.ownership_decls:
            lines.extend(_indent(_render_ownership(ownership), 2))
    lines.append("}")
    return lines


def _render_unique_constraint(constraint: UniqueConstraint) -> str:
    return f"@unique(fields: [{', '.join(constraint.fields)}])"


def _render_model(model_name: str, version: ModelVersion) -> list[str]:
    prefix = " ".join(_render_annotations(version.annotations))
    header = f"{version.model_kind.value} {model_name}"
    if version.has_version_header:
        header += f" @ {version.version}"
    if version.has_change_kind:
        header += f" ({version.change_kind.value})"
    lines = [_with_prefix(prefix, f"{header} {{")]
    lines.extend(_indent([_render_unique_constraint(c) for c in version.unique_constraints], 2))
    if version.protobuf_reservations is not None:
        lines.extend(_indent(_render_protobuf_reservations(version.protobuf_reservations), 2))
    if version.access is not None:
        lines.extend(_indent(_render_access(version.access), 2))
    for field in version.fields:
        lines.append(_render_field(field, 2))
    lines.append("}")
    return lines


def _render_model_evolution(model_name: str, decl: ModelEvolutionDecl) -> list[str]:
    prefix = " ".join(_render_annotations(decl.annotations))
    header = f"{decl.model_kind.value} {model_name} @ {decl.version}"
    if decl.has_change_kind:
        header += f" ({decl.change_kind.value})"
    header += f" evolves @ {decl.base_version}"
    lines = [_with_prefix(prefix, f"{header} {{")]
    lines.extend(_indent([_render_unique_constraint(c) for c in decl.unique_constraints], 2))
    if decl.protobuf_reservations is not None:
        lines.extend(_indent(_render_protobuf_reservations(decl.protobuf_reservations), 2))
    if decl.access is not None:
        lines.extend(_indent(_render_access(decl.access), 2))
    for operation in decl.operations:
        lines.append(_render_evolution_operation(operation, 2))
    lines.append("}")
    return lines


def _render_evolution_operation(operation: EvolutionOperation, indent: int = 0) -> str:
    pad = " " * indent
    if isinstance(operation, AddFieldOp):
        return f"{pad}add {_render_field(operation.field)}"
    if isinstance(operation, RemoveFieldOp):
        return f"{pad}remove {operation.field_name}"
    if isinstance(operation, RenameFieldOp):
        return f"{pad}rename {operation.old_name} -> {operation.new_name}"
    if isinstance(operation, ReplaceFieldOp):
        return f"{pad}replace {_render_field(operation.field)}"
    raise TypeError(f"unsupported evolution operation: {operation!r}")


def _render_field(field: FieldDef, indent: int = 0) -> str:
    prefix = " ".join(_render_annotations(field.annotations))
    suffix = f"{field.name}{'?' if field.optional else ''}: {_render_type(field.type)}{'?' if field.nullable else ''}"
    suffix += _render_constraints(field)
    if field.default is not None:
        suffix += f" = {field.default}"
    return _with_prefix(prefix, suffix, indent)


def _render_signature_model(model_name: str, version: ModelVersion) -> list[str]:
    lines = [f"{version.model_kind.value} {model_name} @ {version.version} ({version.change_kind.value}) {{"]
    for field in version.fields:
        lines.append(_render_signature_field(field, 2))
    lines.append("}")
    return lines


def _render_signature_field(field: FieldDef, indent: int = 0) -> str:
    prefix = " ".join(_render_annotations(field.annotations))
    suffix = f"{field.name}{'?' if field.optional else ''}: {_render_signature_type(field.type)}{'?' if field.nullable else ''}"
    suffix += _render_constraints(field)
    return _with_prefix(prefix, suffix, indent)


def _render_constraints(field: FieldDef) -> str:
    if not field.constraints:
        return ""
    values = ", ".join(
        f"{constraint.kind}: {_render_constraint_value(constraint.value)}" for constraint in field.constraints
    )
    return f" constraint {{ {values} }}"


def _render_constraint_value(value: bool | float | int | str) -> str:
    if isinstance(value, str):
        return json.dumps(value)
    return str(value).lower()


def _render_projection(projection_name: str, version: ProjectionVersion) -> list[str]:
    prefix = " ".join(_render_annotations(version.annotations))
    lines = [_with_prefix(prefix, f"projection {projection_name} @ {version.version}")]
    lines.append(
        f"  from {version.source.model} @ {_render_version_spec(version.source.version)} as {version.source.alias}"
    )
    for join in version.joins:
        join_prefix = "left join" if join.join_kind == "left" else "join"
        join_line = f"  {join_prefix} {join.model} @ {_render_version_spec(join.version)} as {join.alias} on {join.on}"
        lines.append(join_line)
        if join.cardinality:
            lines.append(f"    cardinality: {join.cardinality}")
        for annotation in _render_annotations(join.annotations):
            lines.append(f"    {annotation}")
    if version.where:
        lines.append(f"  where {version.where}")
    if version.group_by:
        lines.append(f"  group by {', '.join(version.group_by)}")
    if version.selection is not None:
        lines.append(f"  {_render_selection_clause(version.selection)}")
    lines.append("{")
    if version.protobuf_reservations is not None:
        lines.extend(_indent(_render_protobuf_reservations(version.protobuf_reservations), 2))
    if version.access is not None:
        lines.extend(_indent(_render_access(version.access), 2))
    for field in version.fields:
        lines.append(_render_projection_field(field, 2))
    lines.append("}")
    return lines


def _render_selection_clause(selection: SelectionClause) -> str:
    parts = list(selection.field_names)
    parts.extend(f"{alias}.{field_name}" for alias, field_name in selection.qualified_fields)
    parts.extend(_render_annotations(selection.annotations))
    return f"{selection.mode}({', '.join(parts)})"


def _render_signature_projection(projection_name: str, version: ProjectionVersion) -> list[str]:
    lines = [f"projection {projection_name} @ {version.version}"]
    lines.append(
        f"  from {version.source.model} @ "
        f"{_render_signature_version_spec(version.source.version)} as {version.source.alias}"
    )
    for join in version.joins:
        lines.append(
            f"  join {join.model} @ {_render_signature_version_spec(join.version)} as {join.alias} on {join.on}"
        )
    if version.group_by:
        lines.append(f"  group by {', '.join(version.group_by)}")
    lines.append("{")
    for field in version.fields:
        lines.append(_render_projection_field(field, 2))
    lines.append("}")
    return lines


def _render_projection_field(field: ProjectionField, indent: int = 0) -> str:
    prefix = " ".join(_render_annotations(field.annotations))
    if isinstance(field.mapping, DirectMapping):
        body = f"{field.name} <- {field.mapping.source_alias}.{field.mapping.source_field}"
    elif isinstance(field.mapping, ComputedMapping):
        body = f"{field.name} = {field.mapping.expression}"
    else:
        body = field.name
    return _with_prefix(prefix, body, indent)


def _render_auto_projection(decl: AutoProjectionDecl) -> list[str]:
    lines = [f"auto projections {decl.model} @ {decl.version} {{"]
    for target in decl.targets:
        lines.append(_render_auto_target(target, 2))
    lines.append("}")
    return lines


def _render_projection_preset(decl: ProjectionPresetDecl) -> list[str]:
    lines = [f"projections for {decl.model} @ {decl.version} {{"]
    for target in decl.targets:
        lines.append(_render_auto_target(target, 2))
    lines.append("}")
    return lines


def _render_auto_target(target: AutoProjectionTarget, indent: int = 0) -> str:
    parts: list[str] = [target.kind]
    if target.excluded_fields or target.excluded_annotations:
        exclusions = [
            *target.excluded_fields,
            *(_render_annotation_literal(ann) for ann in target.excluded_annotations),
        ]
        parts.append(f"exclude [{', '.join(exclusions)}]")
    if target.operations:
        parts.append(f"on [{', '.join(target.operations)}]")
    return _join_tokens(parts, indent)


def _render_semantic_type(declaration: SemanticTypeDecl) -> list[str]:
    version = ""
    if declaration.has_version_header:
        version = f" @ {declaration.version}"
        if declaration.has_change_kind:
            version += f" ({declaration.change_kind})"
    prefix = " ".join(_render_annotations(declaration.annotations))
    header = _with_prefix(prefix, f"semantic {declaration.name}{version}: {_render_type(declaration.underlying)}")
    if not declaration.registry:
        return [header]
    return [f"{header} {{", "  registry: true", "}"]


def _render_enum_projection(declaration: EnumProjectionDecl) -> list[str]:
    version = ""
    if declaration.has_version_header:
        version = f" @ {declaration.version}"
        if declaration.has_change_kind:
            version += f" ({declaration.change_kind})"
    header = (
        f"enum projection {declaration.name}{version} from {declaration.source_name} @ {declaration.source_version}"
    )
    members = ", ".join(declaration.selected)
    return [f"{header} {declaration.selection_kind}({members})"]


def _render_mapping(declaration: MappingDecl) -> list[str]:
    header = f"mapping {declaration.name}"
    if declaration.version is not None:
        header += f" @ {declaration.version}"
    if declaration.for_declaration is not None and declaration.for_version is not None:
        header += f" for {declaration.for_declaration} @ {_render_version_spec(declaration.for_version)}"
    lines = [f"{header} {{"]
    for target in declaration.targets:
        lines.append(f"  {target.target} {{")
        if target.naming is not None:
            lines.append(f"    naming {target.naming}")
        if target.as_name is not None:
            lines.append(f'    as "{target.as_name}"')
        if target.using is not None:
            lines.append(f"    using {target.using}")
        if target.physical_type is not None:
            lines.append(f'    type "{target.physical_type}"')
        for field in target.fields:
            suffix = field.field_path
            if field.as_name is not None:
                suffix += f' as "{field.as_name}"'
            if field.using is not None:
                suffix += f" using {field.using}"
            if field.physical_type is not None:
                suffix += f' type "{field.physical_type}"'
            lines.append(f"    {suffix}")
        lines.append("  }")
    lines.append("}")
    return lines


def _render_ownership(declaration: OwnershipDecl) -> list[str]:
    header = f"ownership {declaration.model}"
    if declaration.version is not None:
        header += f" @ {declaration.version}"
    lines = [f"{header} {{"]
    if declaration.owner is not None:
        lines.append(f'  owner: "{declaration.owner}"')
    if declaration.contact is not None:
        lines.append(f'  contact: "{declaration.contact}"')
    lines.append("}")
    return lines


def _render_index(declaration: IndexDecl) -> list[str]:
    lines = [f"index {declaration.model} @ {declaration.version} {{"]
    if declaration.primary:
        lines.append(f"  primary {', '.join(declaration.primary)}")
    for secondary in declaration.secondary:
        lines.append(f"  secondary {secondary.name} {{")
        lines.append(f"    key: [{', '.join(secondary.key)}]")
        if secondary.sort:
            rendered_sort = ", ".join(f"{item.field} {item.direction}" for item in secondary.sort)
            lines.append(f"    sort: [{rendered_sort}]")
        lines.append(f"    unique: {'true' if secondary.unique else 'false'}")
        lines.append("  }")
    lines.append("}")
    return lines


def _render_protobuf_reservations(reservations: ProtobufReservations) -> list[str]:
    lines = ["reserved protobuf {"]
    if reservations.numbers:
        lines.append(f"  numbers: [{', '.join(str(number) for number in reservations.numbers)}]")
    if reservations.names:
        names = ", ".join(json.dumps(name) for name in reservations.names)
        lines.append(f"  names: [{names}]")
    lines.append("}")
    return lines


def _render_access(access: AccessBlock) -> list[str]:
    lines = ["access {"]
    for grant in access.entity:
        lines.append(f"  entity {grant.principal} [{', '.join(grant.permissions)}]")
    for field_name, grants in access.properties.items():
        for grant in grants:
            lines.append(f"  property {field_name} {grant.principal} [{', '.join(grant.permissions)}]")
    lines.append("}")
    return lines


def _render_generate_block(targets: list[GenerateTarget]) -> list[str]:
    lines = ["generate {"]
    lines.extend(f"  {_render_generate_target(target)}" for target in targets)
    lines.append("}")
    return lines


def _render_api(api: ApiDecl) -> list[str]:
    lines = [f"api {api.model} @ {api.version} {{"]
    for operation in api.operations:
        lines.extend(_indent(_render_api_operation(operation), 2))
    lines.append("}")
    return lines


def _render_api_operation(operation: ApiOperation) -> list[str]:
    lines = [f"operation {json.dumps(operation.name)} {{"]
    lines.append(f"  method: {operation.method}")
    lines.append(f"  path: {json.dumps(operation.path)}")
    if operation.request is not None:
        projection, version = operation.request
        lines.append(f"  request: {projection} @ {version}")
    if operation.mapping_selection is not None:
        lines.append(f"  mapping: {json.dumps(operation.mapping_selection)}")
    lines.append("  responses {")
    for response in operation.responses:
        lines.append(_render_api_response(response))
    lines.append("  }")
    lines.append("}")
    return lines


def _render_api_response(response: ApiResponse) -> str:
    return f"    {response.status_code}: {response.projection} @ {response.version}"


def _render_generate_target(target: GenerateTarget) -> str:
    name = f"{target.name}({target.dialect})" if target.dialect else target.name
    if target.output_path:
        return f'{name} -> "{target.output_path}"'
    return name


def _render_binding(binding: BindingDef) -> list[str]:
    lines = [f"binding {binding.name} {{"]
    lines.append(f"  model: {binding.model} @ {binding.model_version}")
    lines.append(f"  adapter: {binding.adapter}")
    if binding.table:
        lines.append(f'  table: "{binding.table}"')
    for mapping in binding.field_mappings:
        lines.append(f"  {mapping.source} -> {mapping.target}")
    lines.append("}")
    return lines


def _render_workspace(workspace: WorkspaceDef) -> list[str]:
    label = f" {_render_workspace_label(workspace.label)}" if workspace.label is not None else ""
    lines = [f"workspace{label} {{"]
    if workspace.name:
        lines.append(f"  name: {json.dumps(workspace.name)}")
    if workspace.description:
        lines.append(f"  description: {json.dumps(workspace.description)}")
    if workspace.generate_targets:
        lines.extend(_indent(_render_generate_block(workspace.generate_targets), 2))
    lines.append("}")
    return lines


def _render_workspace_label(label: str) -> str:
    if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_-]*", label):
        return label
    return json.dumps(label)


def _canonical_json_spelling(field_type: FieldType) -> FieldType:
    """Collapse the ``document``/``json`` keyword choice (D3) to one spelling.

    Applied before signature text is rendered so respelling a 2.x ``json`` type
    as 3.0's ``document`` never changes a declaration's canonical signature.
    """
    if isinstance(field_type, PrimitiveType):
        return field_type.spelled("json") if field_type.kind == "json" else field_type
    if isinstance(field_type, ArrayType):
        return field_type.model_copy(update={"item": _canonical_json_spelling(field_type.item)})
    if isinstance(field_type, MapType):
        return field_type.model_copy(
            update={
                "key": _canonical_json_spelling(field_type.key),
                "value": _canonical_json_spelling(field_type.value),
            }
        )
    if isinstance(field_type, ObjectType):
        return field_type.model_copy(
            update={
                "fields": [
                    field.model_copy(update={"type": _canonical_json_spelling(field.type)})
                    for field in field_type.fields
                ]
            }
        )
    if isinstance(field_type, UnionType):
        return field_type.model_copy(
            update={
                "variants": [
                    variant.model_copy(update={"type": _canonical_json_spelling(variant.type)})
                    for variant in field_type.variants
                ]
            }
        )
    return field_type


def _render_type(field_type: FieldType) -> str:
    if isinstance(field_type, PrimitiveType):
        if field_type.kind == "uuid" and field_type.version != 4:
            return f"uuid({field_type.version})"
        if field_type.kind == "json":
            return field_type.spelling
        return field_type.kind
    if isinstance(field_type, DecimalType):
        return f"decimal({field_type.precision}, {field_type.scale})"
    if isinstance(field_type, FixedBinaryType):
        return f"binary({field_type.length})"
    if isinstance(field_type, ArrayType):
        return f"array<{_render_type(field_type.item)}>"
    if isinstance(field_type, MapType):
        return f"map<{_render_type(field_type.key)}, {_render_type(field_type.value)}>"
    if isinstance(field_type, RefType):
        if field_type.version is not None:
            return f"ref<{field_type.target} @ {_render_version_spec(field_type.version)}>"
        return f"ref<{field_type.target}>"
    if isinstance(field_type, EnumType):
        return f"enum({', '.join(field_type.values)})"
    if isinstance(field_type, ObjectType):
        inner = " ".join(_render_field(field, 0) for field in field_type.fields)
        return f"object {{ {inner} }}"
    if isinstance(field_type, NamedType):
        return field_type.name
    if isinstance(field_type, EnumRefType):
        return f"{field_type.name} @ {field_type.version}"
    if isinstance(field_type, UnionType):
        variants = ", ".join(f"{variant.tag}: {_render_type(variant.type)}" for variant in field_type.variants)
        return f"union<{field_type.discriminator}> {{ {variants} }}"
    return "string"


def _render_signature_type(field_type: FieldType) -> str:
    if isinstance(field_type, PrimitiveType):
        return field_type.kind
    if isinstance(field_type, DecimalType):
        return f"decimal({field_type.precision}, {field_type.scale})"
    if isinstance(field_type, FixedBinaryType):
        return f"binary({field_type.length})"
    if isinstance(field_type, ArrayType):
        return f"array<{_render_signature_type(field_type.item)}>"
    if isinstance(field_type, MapType):
        return f"map<{_render_signature_type(field_type.key)}, {_render_signature_type(field_type.value)}>"
    if isinstance(field_type, RefType):
        return f"ref<{field_type.target}>"
    if isinstance(field_type, EnumType):
        return f"enum({', '.join(field_type.values)})"
    if isinstance(field_type, ObjectType):
        inner = " ".join(_render_signature_field(field, 0) for field in field_type.fields)
        return f"object {{ {inner} }}"
    if isinstance(field_type, NamedType):
        return field_type.name
    if isinstance(field_type, EnumRefType):
        return f"{field_type.name}@{field_type.version}"
    if isinstance(field_type, UnionType):
        variants = ", ".join(
            f"{variant.tag}: {_render_signature_type(variant.type)}" for variant in field_type.variants
        )
        return f"union<{field_type.discriminator}> {{ {variants} }}"
    return "string"


def _render_annotations(annotations: list[Annotation]) -> list[str]:
    parts: list[str] = []
    for ann in annotations:
        parts.append(_render_annotation_literal(ann))
    return parts


def _render_annotation_literal(annotation: Annotation) -> str:
    if isinstance(annotation, AnnKey):
        return "@key"
    if isinstance(annotation, AnnPii):
        return "@pii"
    if isinstance(annotation, AnnUnique):
        return "@unique"
    if isinstance(annotation, AnnClassification):
        return f'@classification("{annotation.level}")'
    if isinstance(annotation, AnnDeprecated):
        return f'@deprecated(replacedBy: "{annotation.replaced_by}")'
    if isinstance(annotation, AnnOwner):
        return f'@owner("{annotation.team}")'
    if isinstance(annotation, AnnServer):
        return "@server"
    if isinstance(annotation, AnnPitCutoff):
        return f"@pitCutoff({annotation.expression})"
    if isinstance(annotation, AnnLatestBefore):
        return f"@latestBefore({annotation.expression})"
    if isinstance(annotation, AnnLatestOnly):
        return "@latestOnly"
    if isinstance(annotation, AnnCustom):
        suffix = f", {annotation.expression}" if annotation.expression is not None else ""
        return f'@custom("{annotation.name}"{suffix})'
    if isinstance(annotation, AnnWire):
        return render_wire_annotation(annotation)
    return "@unknown"


def _render_version_spec(version_spec: VersionSpec) -> str:
    if isinstance(version_spec, VersionExact):
        return str(version_spec.version)
    if isinstance(version_spec, VersionRange):
        return f">={version_spec.min_inclusive}<{version_spec.max_exclusive}"
    if isinstance(version_spec, VersionMin):
        return f">={version_spec.min_inclusive}"
    if isinstance(version_spec, VersionPinned):
        return f"{version_spec.version}#{version_spec.content_hash}"
    return "0"


def _render_signature_version_spec(version_spec: VersionSpec) -> str:
    if isinstance(version_spec, VersionExact):
        return str(version_spec.version)
    if isinstance(version_spec, VersionRange):
        return f">={version_spec.min_inclusive}<{version_spec.max_exclusive}"
    if isinstance(version_spec, VersionMin):
        return f">={version_spec.min_inclusive}"
    return "0"


def _join_tokens(parts: list[str], indent: int = 0) -> str:
    text = " ".join(part for part in parts if part)
    return f"{' ' * indent}{text}"


def _with_prefix(prefix: str, body: str, indent: int = 0) -> str:
    if prefix:
        return f"{' ' * indent}{prefix} {body}"
    return f"{' ' * indent}{body}"


def _indent(lines: list[str], spaces: int) -> list[str]:
    pad = " " * spaces
    return [f"{pad}{line}" if line else line for line in lines]
